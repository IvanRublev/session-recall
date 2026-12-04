"""Messages to one Haiku process that picks, from items, the ones that likely hold the answer (design section 6.2)."""

import json
import threading
import time

from ..core import config, haiku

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


class Ask:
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
