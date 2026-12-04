"""JSONL session -> typed-prompt nodes -> mirror text. Pure: no file writes, no LLM."""

import json
import re
from datetime import datetime, timezone

from .pageindex_tree import build_tree

_IDE_BLOCK = re.compile(r"<(ide_opened_file|ide_selection)>.*?</\1>", re.S)
_COMMAND = re.compile(r"<command-name>(.*?)</command-name>(?:.*?<command-args>(.*?)</command-args>)?", re.S)
_WRAPPERS = (
    "<task-notification>",
    "<local-command-stdout>",
    "<local-command-caveat>",
    "<bash-input>",
    "<bash-stdout>",
    "<bash-stderr>",
    "<agent-message>",
    "[Request interrupted by user",
    "Stop hook feedback:",
    "Another Claude session sent a message:",
)
_HEADING = re.compile(r"^( {0,3})#", re.M)
_MARK = re.compile(r"<!-- (?:node \d+ · jsonl L(\d+)-\d+|claude · jsonl L(\d+)) · (.*?) -->")
_ESCAPED = re.compile(r"^( {0,3})\\#", re.M)
_BASH_PATH = re.compile(r"(?<![\w.-])(?:/[\w.+@%=,~-]+){2,}")


def _blocks(record):
    """Content blocks of a record's message as dicts; a plain string is one text block."""
    message = record.get("message")
    content = message.get("content") if isinstance(message, dict) else None
    if isinstance(content, str):
        content = [{"type": "text", "text": content}]
    return [b for b in content if isinstance(b, dict)] if isinstance(content, list) else []


def _text(block):
    return block.get("text") if isinstance(block.get("text"), str) else ""


def typed_prompt_text(record):
    """The text of a typed prompt record, or None when the record is not one."""
    if record.get("type") != "user" or any(record.get(k) for k in ("isMeta", "isCompactSummary", "isSidechain")):
        return None
    content = _blocks(record)
    if not content or any(b.get("type") == "tool_result" for b in content):
        return None
    parts = [_IDE_BLOCK.sub("", _text(b)).strip() for b in content if b.get("type") == "text"]
    text = "\n".join(p for p in parts if p)
    command = _COMMAND.search(text)
    if command:
        text = " ".join(filter(None, [command.group(1).strip(), (command.group(2) or "").strip()]))
        if not command.group(2) or not command.group(2).strip():
            return None
    if not text or text.startswith(_WRAPPERS):
        return None
    return text


def reply_text(record):
    """Claude's text blocks of an assistant record, or None."""
    if record.get("type") != "assistant" or record.get("isSidechain"):
        return None
    parts = [_text(b) for b in _blocks(record) if b.get("type") == "text"]
    text = "\n\n".join(p.strip() for p in parts if p.strip())
    return text or None


def file_paths(record):
    """Paths named by the tool calls of an assistant record, in order."""
    found = []
    for block in _blocks(record):
        if block.get("type") != "tool_use":
            continue
        name, args = block.get("name"), block.get("input")
        args = args if isinstance(args, dict) else {}
        if name in ("Read", "Edit", "Write"):
            found.append(args.get("file_path"))
        elif name == "Grep":
            found.append(args.get("path"))
        elif name == "Bash":
            command = args.get("command")
            found += [
                p for p in _BASH_PATH.findall(command if isinstance(command, str) else "") if not p.startswith("/dev/")
            ]
    return [p for p in found if isinstance(p, str) and p]


def parse(lines):
    """Records with their 1-based JSONL line numbers; unreadable lines are skipped."""
    records = []
    for number, raw in enumerate(lines, 1):
        try:
            record = json.loads(raw)
        except ValueError:
            continue
        if isinstance(record, dict):
            records.append((number, record))
    return records


def is_headless(records):
    return any(str(r.get("entrypoint", "")).startswith("sdk-") for _, r in records)


def first_timestamp(records):
    return next((r["timestamp"] for _, r in records if r.get("timestamp")), "")


def nodes_of(records, line_count, sid=""):
    """One node per typed prompt: its lines, text, replies and files."""
    nodes = []
    for number, record in records:
        text = typed_prompt_text(record)
        if text is not None:
            nodes.append(
                {
                    "uuid": record.get("uuid") or "%s:l%d" % (sid, number),
                    "line": number,
                    "time": record.get("timestamp"),
                    "text": text,
                    "replies": [],
                    "files": [],
                    "uuids": {number: record["uuid"]} if record.get("uuid") else {},
                }
            )
        elif nodes:
            reply = reply_text(record)
            if reply:
                nodes[-1]["replies"].append((number, record.get("timestamp"), reply))
                if record.get("uuid"):
                    nodes[-1]["uuids"][number] = record["uuid"]
            for path in [] if record.get("isSidechain") else file_paths(record):
                if path not in nodes[-1]["files"]:
                    nodes[-1]["files"].append(path)
    for i, node in enumerate(nodes):
        node["end"] = nodes[i + 1]["line"] - 1 if i + 1 < len(nodes) else line_count
    return nodes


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
