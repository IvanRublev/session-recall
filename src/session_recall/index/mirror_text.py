"""Mirror text: the kept nodes written as markdown with their tree, and a node's messages read back from it."""

import re
from datetime import datetime, timezone

from .pageindex_tree import build_tree

_HEADING = re.compile(r"^( {0,3})#", re.M)
_MARK = re.compile(r"<!-- (?:node \d+ · jsonl L(\d+)-\d+|claude · jsonl L(\d+)) · (.*?) -->")
_ESCAPED = re.compile(r"^( {0,3})\\#", re.M)


def parse_time(timestamp):
    """Aware datetime of a record timestamp such as 2026-09-25T18:12:01.425Z; the epoch when unreadable."""
    try:
        moment = _parse_time(timestamp)
    except (TypeError, ValueError):
        return datetime.fromtimestamp(0, timezone.utc)
    return moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)


def _parse_time(timestamp):
    fixed = re.sub(r"\.(\d+)", lambda m: "." + m.group(1)[:6].ljust(6, "0"), timestamp)
    return datetime.fromisoformat(fixed.replace("Z", "+00:00"))


def _local(timestamp):
    return parse_time(timestamp).astimezone().strftime("%Y-%m-%d %H:%M%z")


def _escape(text):
    """Headings inside prompts and replies must not look like nodes."""
    return _HEADING.sub(r"\1\\#", text)


def render(nodes):
    """(mirror text, tree) for the kept nodes. The tree is built in the same pass."""
    lines, headings = [], []
    for n, node in enumerate(nodes, 1):
        title, _, body = _escape(node["text"]).partition("\n")
        headings.append(
            {
                "node_id": node["uuid"],
                "title": title,
                "level": 1,
                "line_num": len(lines) + 1,
                "jsonl_lines": [node["line"], node["end"]],
                "message_uuids": {str(n): u for n, u in node.get("uuids", {}).items()},
            }
        )
        lines += [
            "# " + title,
            "<!-- node %d · jsonl L%d-%d · %s -->" % (n, node["line"], node["end"], _local(node["time"])),
        ]
        if body.strip():
            lines += body.split("\n") + [""]
        for number, time, text in node["replies"]:
            lines += ["<!-- claude · jsonl L%d · %s -->" % (number, _local(time))] + _escape(text).split("\n") + [""]
        if node["files"]:
            lines += ["Files: " + ", ".join(node["files"]), ""]
    tree = build_tree(headings, len(lines))
    for t in tree:
        t["mirror_lines"] = [t.pop("line_num"), t.pop("end_line_num")]
        del t["level"]
    return "".join(line + "\n" for line in lines), tree


def message_count(text):
    """The typed prompts and Claude text messages in the mirror `text`."""
    return sum(line.startswith(("<!-- node ", "<!-- claude · ")) for line in text.split("\n"))


def node_messages(lines):
    """[(JSONL line, local time, text)] of one node's mirror lines (the slice `render` wrote for it): its prompt, then
    Claude's text messages in order. The inverse of `render` for one node."""
    found = []
    for raw in lines:
        mark = _MARK.fullmatch(raw)
        if mark:
            found.append((int(mark.group(1) or mark.group(2)), mark.group(3), [lines[0][2:]] if mark.group(1) else []))
        elif found:
            found[-1][2].append(raw)
    if found:
        body = found[-1][2]
        while body and not body[-1].strip():
            body.pop()
        if body and body[-1].startswith("Files: "):
            body.pop()
    return [(line, time, _ESCAPED.sub(r"\1#", "\n".join(body).strip())) for line, time, body in found]
