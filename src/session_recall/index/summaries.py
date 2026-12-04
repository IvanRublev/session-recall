"""Haiku summaries of a session's nodes and of the session (design section 3 step 4)."""

import json

from ..core import config, haiku
from . import indexer
from ..core.paths import data_dir

PROMPT = (
    "You summarize prompt nodes of a past Claude Code session so a later search can find them. "
    "The message is JSON: the project, the previous session summary (empty on the first call), and a list of nodes. "
    "Each node is one typed user prompt with Claude's text replies and the files touched. "
    "For every node id write one sentence (at most 40 words) that says what was asked and what came out of it: "
    "the concrete decisions, findings, answers, names, numbers and files. Write the outcome, not the process. "
    "Then write session_summary: one paragraph (at most 120 words) on what the whole session did and found, "
    "rewriting the previous session summary to cover the new nodes too. "
    "Return every node id given, exactly as given, and no other ids."
)
SCHEMA = {
    "type": "object",
    "properties": {
        "node_summaries": {"type": "object", "additionalProperties": {"type": "string"}},
        "session_summary": {"type": "string"},
    },
    "required": ["node_summaries", "session_summary"],
}
CHARS_PER_TOKEN = (
    4  # shortcut: a character count stands in for a tokenizer; the split only needs the order of magnitude
)


def _batches(items, budget):
    """Items grouped in order so each group's JSON stays within `budget` characters; an item over it goes alone."""
    group, size = [], 0
    for item in items:
        cost = len(json.dumps(item))
        if group and size + cost > budget:
            yield group
            group, size = [], 0
        group.append(item)
        size += cost
    if group:
        yield group


def _ask(sid, project, previous, group):
    """The validated answer for `group`; one retry on a timeout or malformed output. Raises haiku.HaikuError."""
    text = json.dumps({"project": project, "previous_session_summary": previous, "nodes": group})
    wanted = {item["id"] for item in group}
    for attempt in (1, 2):
        try:
            answer = haiku.run(
                PROMPT,
                SCHEMA,
                text,
                {"purpose": "index", "task": "summary", "mode": None, "sessions": [sid]},
                retry=attempt == 2,
            )
            nodes = answer.get("node_summaries")
            if (
                not isinstance(nodes, dict)
                or set(nodes) != wanted
                or not all(isinstance(s, str) and s.strip() for s in nodes.values())
                or not isinstance(answer.get("session_summary"), str)
                or not answer["session_summary"].strip()
            ):
                raise haiku.HaikuError("malformed")
            return answer
        except haiku.HaikuError as error:
            if attempt == 2 or error.kind not in ("timeout", "malformed"):
                raise


def summarize(sid, store):
    """Summarizes the nodes of the session that have no summary: one call per batch of nodes, and
    `store({node id: summary}, session summary)` after each. Raises haiku.HaikuError."""
    folder = data_dir() / "sessions" / sid
    tree = indexer._read_json(folder / "tree.json", {})
    project = indexer._read_json(folder / "meta.json", {}).get("project", "")
    ids = [n["node_id"] for n in tree.get("structure", [])]
    nodes = {n["uuid"]: n for n in indexer.kept_nodes(sid)}
    items, by_id = [], {}
    for k, node in enumerate(tree.get("structure", []), 1):
        if "summary" not in node and node["node_id"] in nodes:
            found = nodes[node["node_id"]]
            by_id["n%d" % k] = ids[k - 1]
            items.append(
                {
                    "id": "n%d" % k,
                    "prompt": found["text"],
                    "replies": [t for _, _, t in found["replies"]],
                    "files": found["files"],
                }
            )
    previous = tree.get("session_summary", "")
    budget = int(config.get("summary_split_tokens")) * CHARS_PER_TOKEN
    for group in _batches(items, budget):
        answer = _ask(sid, project, previous, group)
        previous = answer["session_summary"]
        store({by_id[k]: s.strip() for k, s in answer["node_summaries"].items()}, previous.strip())
