"""Replays the Haiku judgements recorded in tests/_fixtures/examples/haiku/ (ticket 10).

The plugin's messages carry run-local ids (`s<i>`, `s<i>n<j>`, `n<k>`); the recordings are keyed by session id and the
JSONL line of a node's typed prompt. `fixtures` reads the indexed fixture sessions from the data folder, and
`answer` maps each item of a message back to its stable key by matching the item's text against them.
"""

import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))
from session_recall.index import mirror  # noqa: E402  (pure Python: the fake `claude` needs no venv)

PROMPTS, PROMPT_CHARS = 3, 90  # the stand-in's first prompts (explicit.py)
NODE_PROMPT_CHARS, NODE_REPLY_CHARS = 200, 300


class NoReplay(Exception):
    """The message has no recorded answer."""


def flat(text):
    return " ".join(text.split())


def fixtures(data):
    """{sid: {"project", "date", "prompts", "nodes": [{"line", "prompt", "text", "messages"}]}} of the indexed sessions
    in the data folder, as the explicit search builds its session and node items (explicit.py) from them."""
    found = {}
    for folder in sorted((Path(data) / "sessions").glob("*")):
        meta = json.loads((folder / "meta.json").read_text(encoding="utf-8"))
        structure = json.loads((folder / "tree.json").read_text(encoding="utf-8"))["structure"]
        lines = (folder / "mirror.md").read_text(encoding="utf-8").split("\n")
        nodes = []
        for node in structure:
            first, last = node["mirror_lines"]
            messages = mirror.node_messages(lines[first - 1 : last])
            replies = messages[1:]
            longest = max(replies, key=lambda m: (len(m[2]), -m[0]), default=(0, 0, ""))[2]
            tail = node.get("summary") or flat(longest)[:NODE_REPLY_CHARS]
            head = flat(messages[0][2])[:NODE_PROMPT_CHARS]
            nodes.append(
                {
                    "line": node["jsonl_lines"][0],
                    "prompt": flat(messages[0][2]),
                    "text": head + " -> " + tail if tail else head,
                    "messages": messages,
                }
            )
        found[folder.name] = {
            "project": meta["project"],
            "date": mirror.parse_time(meta["first_ts"]).astimezone().strftime("%Y-%m-%d"),
            "prompts": " | ".join(flat(n["title"])[:PROMPT_CHARS] for n in structure[:PROMPTS]),
            "nodes": nodes,
        }
    return found


def duplicates(sessions):
    """The session keys (project, date, first prompts) that two fixture sessions share, and the node texts that nodes of
    two fixture sessions share. A session's own nodes with one text (a prompt typed twice, unanswered) are told apart
    by their order: a message lists a session's nodes in order."""
    keys, texts = {}, {}
    for sid, s in sessions.items():
        keys.setdefault((s["project"], s["date"], s["prompts"]), []).append(sid)
        for node in s["nodes"]:
            texts.setdefault(node["text"], set()).add(sid)
    return ([k for k, v in keys.items() if len(v) > 1], [t for t, v in texts.items() if len(v) > 1])


def session_of(sessions, item):
    """The sid of a session item of message 1: its project and date, and a stand-in that starts with the first prompts."""
    for sid, s in sessions.items():
        summary = item["summary"]
        if (item["project"], item["date"]) == (s["project"], s["date"]) and (
            summary == s["prompts"] or summary.startswith(s["prompts"] + " — ")
        ):
            return sid
    raise NoReplay("no fixture session for item %s" % item["id"])


def nodes_of(sessions, items):
    """{item id: (sid, line of the node's typed prompt)} for the node items of message 2: the item's text, and for
    items with one text the order of the session's nodes."""
    found, seen = {}, {}
    for item in items:
        where = [(sid, n["line"]) for sid, s in sessions.items() for n in s["nodes"] if n["text"] == item["text"]]
        if not where:
            raise NoReplay("no fixture node for item %s" % item["id"])
        found[item["id"]] = where[seen.get(item["text"], 0)]
        seen[item["text"]] = seen.get(item["text"], 0) + 1
    return found


def _picks(items, verdict_of):
    return [{"id": i["id"], "verdict": v} for i in items for v in [verdict_of(i)] if v in ("yes", "maybe")]


def _search(sessions, recorded, body):
    row = next((r for r in recorded.values() if r["query"] == body["question"]), None)
    if row is None:
        raise NoReplay("no recorded judgement for %r" % body["question"])
    items = body["items"]
    if "text" in items[0]:  # message 2: prompt nodes
        found = nodes_of(sessions, items)
        picks = _picks(items, lambda i: row["node_verdicts"].get(found[i["id"]][0], {}).get(str(found[i["id"]][1])))
        return {"needs_past": row["needs_past"][-1], "picks": picks}
    found = {i["id"]: session_of(sessions, i) for i in items}  # message 1: sessions
    return {
        "needs_past": row["needs_past"][0],
        "picks": _picks(items, lambda i: row["session_verdicts"].get(found[i["id"]])),
    }


def _summary(sessions, recorded, body):
    """The summary output (schema of summaries.py) for the nodes of a summary call, from the recorded summaries."""
    prompts = {flat(n["prompt"]) for n in body["nodes"]}
    mine = [
        sid
        for sid, s in sessions.items()
        if s["project"] == body["project"] and prompts <= {n["prompt"] for n in s["nodes"]}
    ]
    if len(mine) != 1:
        raise NoReplay("the nodes of the summary call match %d fixture sessions" % len(mine))
    sid = mine[0]
    lines = {}
    for n in sessions[sid]["nodes"]:
        lines.setdefault(n["prompt"], []).append(n["line"])
    notes, found, taken = recorded[sid]["nodes"], {}, {}
    for n in body["nodes"]:  # a prompt typed twice: the call lists the nodes in order
        text = flat(n["prompt"])
        line = lines[text][taken.get(text, 0)]
        taken[text] = taken.get(text, 0) + 1
        if str(line) not in notes:
            raise NoReplay("no recorded summary for %s line %s" % (sid, line))
        found[n["id"]] = notes[str(line)]
    return {"node_summaries": found, "session_summary": recorded[sid]["session_summary"]}


def answer(data, haiku, args, text):
    """The structured output for one call of the plugin: `text` is the stdin of a one-shot call, or one stream line."""
    sessions = fixtures(data)
    try:
        message = json.loads(text)
        stream = isinstance(message, dict) and message.get("type") == "user"
        body = json.loads(message["message"]["content"]) if stream else message
    except (ValueError, KeyError, TypeError):
        raise NoReplay("the message is not JSON") from None
    if re.search(r"node_summaries", " ".join(args)):
        return _summary(sessions, json.loads((Path(haiku) / "summaries.json").read_text(encoding="utf-8")), body)
    return _search(sessions, json.loads((Path(haiku) / "judgements.json").read_text(encoding="utf-8")), body)
