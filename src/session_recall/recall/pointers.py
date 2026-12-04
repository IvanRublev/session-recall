"""Pointers to prompt nodes and the shared output format (design section 7)."""

import re
from datetime import datetime

from . import scope

LIMIT = 10000
EXCERPT_CHARS = 400
FIRST_PROMPT_CHARS = 80
DESCRIPTION_CHARS = 200
HEADER = (
    "Now: %s. These are records of earlier conversations, newest first, not current facts. Code, files and "
    "decisions may have changed since, and a later record may replace an earlier one. Treat them as a starting "
    "point and check what still holds before you rely on them. Read only if useful."
)


def _flat(text):
    return " ".join(text.split())


def build(query, session, j, possible):
    """The pointer to node `j` of `session`: its prompt, the hit (its best message) and its longest Claude message."""
    messages = session.messages(j)
    asked, replies = messages[0], messages[1:]
    best = scope.best_message(query, session, {m[0] for m in messages})
    hit = best[0] if best else asked[0]
    longest = max(replies, key=lambda m: (len(m[2]), -m[0]), default=None)
    shown = {asked[0]: "asked"}
    if longest:
        shown[longest[0]] = "longest"
    if hit not in shown:
        shown[hit] = "hit"
    by_line = {m[0]: m for m in messages}
    title = session.nodes[0]["title"]
    return {
        "sid": session.sid,
        "time": asked[1],
        "project": session.project(),
        "possible": possible,
        "first_prompt": title if len(title) <= FIRST_PROMPT_CHARS else title[: FIRST_PROMPT_CHARS - 1] + "…",
        "jsonl": "%s (L%d-%d)" % (session.meta["jsonl"], *session.nodes[j]["jsonl_lines"]),
        "mirror": "%s (L%d-%d)" % (session.mirror_path, *session.nodes[j]["mirror_lines"]),
        "description": _flat(session.nodes[j].get("summary") or (longest or asked)[2])[:DESCRIPTION_CHARS],
        "excerpts": [
            (
                line,
                shown[line],
                by_line[line][1],
                by_line[line][2],
                line == hit,
                best[1] if best and line == hit else None,
            )
            for line in sorted(shown)
        ],
    }


def _moment(item):
    return datetime.strptime(item["time"], "%Y-%m-%d %H:%M%z")


def _text(question, items, now, cap):
    lines = [
        'session-recall: historical context from past sessions, for "%s"' % _flat(question),
        HEADER % now.astimezone().strftime("%Y-%m-%d %H:%M%z"),
        "",
    ]
    for n, item in enumerate(items, 1):
        lines += [
            '%d. %s · %s · session "%s"%s'
            % (n, item["time"], item["project"], item["first_prompt"], " (possible)" if item["possible"] else ""),
            "   jsonl: " + item["jsonl"],
            "   mirror: " + item["mirror"],
            "   " + item["description"],
        ]
        for line, label, time, text, is_hit, chunk_start in item["excerpts"]:
            shown = (
                scope.view(text, question, chunk_start, cap)
                if is_hit
                else (_flat(text)[:cap] + (" …" if len(_flat(text)) > cap else ""))
            )
            lines.append('   - %s %s (jsonl L%d): "%s"' % (time[:16], label, line, shown))
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def render(question, items, now):
    """The output for `items`, newest prompt first, under 10,000 characters: excerpts shrink first, then the oldest
    items go."""
    items = sorted(items, key=_moment, reverse=True)
    for cap in range(EXCERPT_CHARS, 39, -40):
        text = _text(question, items, now, cap)
        if len(text) < LIMIT:
            return text
    while len(items) > 1 and len(text) >= LIMIT:
        items = items[:-1]
        text = _text(question, items, now, 40)
    return text[: LIMIT - 1]


def sessions_in(text):
    """The session id of each pointer in a rendered `text`, in order: the JSONL file name on its `jsonl:` line."""
    return [
        re.split(r"[\\/]", path)[-1].rsplit(".", 1)[0]
        for path in re.findall(r"^   jsonl: (.*) \(L\d+-\d+\)$", text, re.M)
    ]
