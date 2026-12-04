"""The explicit search's Haiku stage: the top candidates judged as sessions, then as prompt nodes (design sections 6.2, 6.3)."""

import json
import threading
import time
from datetime import datetime

from ..core import config, haiku
from ..index import mirror
from . import pointers, scope

SEARCH_PROMPT = (
    "You filter past Claude Code sessions for a question. Each message gives the question and a list of items "
    "(sessions or prompt nodes), each with an id. First set needs_past: true if the question asks about, or "
    "depends on, earlier work, decisions, findings or people from past sessions, explicitly or implicitly "
    "(why, who, what, how, or a statement that points at them); false for a request about the current task "
    "only. Then return only the items that likely contain the answer, with verdict yes or maybe. Prefer yes "
    "for the best matches."
)
PICKS_SCHEMA = {
    "type": "object",
    "properties": {
        "needs_past": {"type": "boolean"},
        "picks": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {"id": {"type": "string"}, "verdict": {"type": "string", "enum": ["yes", "maybe"]}},
                "required": ["id", "verdict"],
            },
        },
    },
    "required": ["needs_past", "picks"],
}
CHARS_PER_TOKEN = 4  # shortcut: a character count stands in for a tokenizer; the cut only needs the order of magnitude
ONE_LEVEL = 3  # this many candidates or fewer go in one message of prompt nodes
SESSIONS, PER_SESSION = 5, 3
STAND_IN_CHARS, STAND_IN_PROMPTS, STAND_IN_PROMPT_CHARS, STAND_IN_MESSAGE_CHARS = 600, 3, 90, 300
NODE_PROMPT_CHARS, NODE_REPLY_CHARS = 200, 300
FAILURES = {
    "login": "claude login expired: run claude /login",
    "missing": "claude CLI not found",
    "timeout": "claude timed out",
    "malformed": "claude returned malformed output",
}


def _flat(text):
    return " ".join(text.split())


def _stand_in(query, session):
    """At most 600 characters for a session with no summary: its first 3 prompts, then about 300 characters of its best message."""
    prompts = " | ".join(_flat(n["title"])[:STAND_IN_PROMPT_CHARS] for n in session.nodes[:STAND_IN_PROMPTS])
    messages = {m[0]: m[2] for m in session.all_messages()}
    best = scope.best_message(query, session, set(messages))
    if not best:
        return prompts
    return (prompts + " — " + scope.view(messages[best[0]], query.text, best[1], STAND_IN_MESSAGE_CHARS))[
        :STAND_IN_CHARS
    ]


def _session_item(query, n, session):
    return {
        "id": "s%d" % n,
        "project": session.meta["project"],
        "date": mirror.parse_time(session.meta["first_ts"]).astimezone().strftime("%Y-%m-%d"),
        "prompts": len(session.nodes),
        "summary": session.tree.get("session_summary") or _stand_in(query, session),
    }


def _node_items(n, session):
    items = []
    for j, node in enumerate(session.nodes):
        prompt, replies = session.messages(j)[0], session.messages(j)[1:]
        tail = (
            node.get("summary")
            or _flat(max(replies, key=lambda m: (len(m[2]), -m[0]), default=(0, 0, ""))[2])[:NODE_REPLY_CHARS]
        )
        text = _flat(prompt[2])[:NODE_PROMPT_CHARS]
        items.append({"id": "s%dn%d" % (n, j), "text": text + " -> " + tail if tail else text})
    return items


def _picks(answer):
    """[(id, verdict)] of a reply, in order, first of each id; `needs_past` is ignored in explicit mode."""
    found = answer.get("picks")
    if not isinstance(found, list) or not all(
        isinstance(p, dict) and isinstance(p.get("id"), str) and p.get("verdict") in ("yes", "maybe") for p in found
    ):
        raise haiku.HaikuError("malformed")
    seen = {}
    for pick in found:
        seen.setdefault(pick["id"], pick["verdict"])
    return list(seen.items())


class _Ask:
    """Messages to one Haiku process; a limit waits for its reset, up to the search's own timeout. Setting `cancel`
    ends a wait and the next `ask` with HaikuError("cancelled"). With `gated`, a reply with `needs_past: false` is
    final and sets `needs_past` false (interactive mode)."""

    def __init__(self, question, send, cancel=None, gated=False):
        self.question, self.send, self.gated = question, send, gated
        self.cancel, self.needs_past = cancel or threading.Event(), True
        self.stream = haiku.Stream(SEARCH_PROMPT, PICKS_SCHEMA)
        self.call = {"purpose": "recall", "task": "search", "mode": "interactive" if gated else "explicit"}
        self.deadline = time.monotonic() + float(config.get("explicit_timeout_s"))

    def body(self, items):
        return json.dumps({"question": self.question, "items": items}, ensure_ascii=False)

    def ask(self, items, known, sessions):
        """[(id, verdict)] of the picks with a known id. A reply with none, a timeout and a malformed reply are retried once.
        `sessions`, the ids of the sessions the items come from, go into the usage ledger."""
        body, retried = self.body(items), False
        while True:
            if self.cancel.is_set():
                raise haiku.HaikuError("cancelled")
            try:
                answer = self.stream.ask(body, dict(self.call, sessions=sessions), retried)
                picks = [p for p in _picks(answer) if p[0] in known]
            except haiku.HaikuError as error:
                if error.kind == "limit":
                    self.wait(error.until)
                elif error.kind in ("timeout", "malformed") and not retried:
                    retried = True
                else:
                    raise
                continue
            self.needs_past = answer.get("needs_past") is not False
            if picks or retried or (self.gated and not self.needs_past):
                return picks
            retried = True

    def wait(self, until):
        pause = max(until + 1 - time.time(), 2)
        if time.monotonic() + pause > self.deadline:
            raise haiku.HaikuError("limit", until)
        self.send(
            {
                "progress": "session-recall: Haiku usage limit reached; waiting for the reset at %s"
                % time.strftime("%H:%M", time.localtime(time.time() + pause))
            }
        )
        self.cancel.wait(pause)


def _failure(error):
    if error.kind == "limit":
        return "session-recall: Haiku usage limit reached, it resets at %s. Search again then." % time.strftime(
            "%H:%M", time.localtime(error.until)
        )
    return "session-recall: " + FAILURES.get(error.kind, error.kind)


def _fit(question, kept):
    """`kept`, [(n, session, verdict)] best first, without the sessions that push message 2 over the token limit:
    `maybe` sessions go first, then the lowest score, down to one session."""
    limit = int(config.get("explicit_max_tokens")) * CHARS_PER_TOKEN
    kept = list(kept)
    while (
        len(kept) > 1
        and len(
            json.dumps(
                {"question": question, "items": [i for n, s, _ in kept for i in _node_items(n, s)]}, ensure_ascii=False
            )
        )
        > limit
    ):
        maybe = [k for k in kept if k[2] == "maybe"]
        kept.remove((maybe or kept)[-1])
    return kept


def load(rows):
    """The `scope.Session` of each candidate row (score, sid, meta) still on disk."""
    sessions = []
    for _, sid, meta in rows:
        try:
            session = scope.Session(sid, meta)
            session.messages(len(session.nodes) - 1)
            sessions.append(session)
        except (OSError, IndexError):
            pass  # deleted meanwhile
    return sessions


def choose(query, kept, picks, sessions, per_session):
    """The pointers of the `yes` picks, or of the first `maybe` pick of each session when there is no `yes`, at most
    `per_session` per session and `sessions` sessions, in the order of `kept`, [(n, session, verdict)]."""
    yes = [p[0] for p in picks if p[1] == "yes"]
    ids, possible = (yes, False) if yes else ([], True)
    if possible:
        seen = set()
        for pick in picks:
            if pick[0].split("n")[0] not in seen:
                seen.add(pick[0].split("n")[0])
                ids.append(pick[0])
    chosen = []
    for n, session, _ in kept:
        mine = [int(i.split("n")[1]) for i in ids if i.split("n")[0] == "s%d" % n]
        if mine and len({p["sid"] for p in chosen}) < sessions:
            chosen += [pointers.build(query, session, j, possible) for j in mine[:per_session]]
    return chosen


def run(query, rows, send, want=None):
    """The text after the top 10: pointers to the nodes Haiku picked from the candidates in `rows`, or why there are none.
    `want(session ids)` is told the sessions the pointers lie in."""
    sessions = load(rows)
    nothing = 'session-recall: no sessions point to an answer for "%s".' % _flat(query.text)
    asking = _Ask(query.text, send)
    try:
        if len(sessions) <= ONE_LEVEL:
            kept = [(n, s, "yes") for n, s in enumerate(sessions)]
        else:
            send({"progress": "session-recall: asking Haiku about %d sessions" % len(sessions)})
            verdicts = dict(
                asking.ask(
                    [_session_item(query, n, s) for n, s in enumerate(sessions)],
                    {"s%d" % n for n in range(len(sessions))},
                    [s.sid for s in sessions],
                )
            )
            kept = [(n, s, verdicts["s%d" % n]) for n, s in enumerate(sessions) if "s%d" % n in verdicts]
        if not kept:
            return nothing
        kept = _fit(query.text, kept)
        send({"progress": "session-recall: asking Haiku about the prompts of %d sessions" % len(kept)})
        items = [i for n, s, _ in kept for i in _node_items(n, s)]
        picks = asking.ask(items, {i["id"] for i in items}, [s.sid for _, s, _ in kept])
        asking.stream.finish()
    except haiku.HaikuError as error:
        return _failure(error)
    finally:
        asking.stream.close()
    chosen = choose(query, kept, picks, SESSIONS, PER_SESSION)
    if chosen and want:
        want({p["sid"] for p in chosen})
    return pointers.render(query.text, chosen, datetime.now()) if chosen else nothing
