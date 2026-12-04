"""Read and write the JSON state files of the data folder: sessions.json, skipped.json, wanted.json and any other."""

import json
import os


def read_json(path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_bytes(text.encode("utf-8"))  # bytes: text mode would turn each \n into \r\n on Windows
    os.replace(str(tmp), str(path))


def write_json(path, value):
    write(path, json.dumps(value, indent=2, ensure_ascii=False) + "\n")


def session_index(root, sid):
    """The session's number in sessions.json, added on first sight."""
    path = root / "sessions.json"
    sessions = read_json(path, {})
    if sid not in sessions.values():
        sessions[str(max(map(int, sessions), default=-1) + 1)] = sid
        write_json(path, sessions)
    return next(int(i) for i, s in sessions.items() if s == sid)


def read_skipped(root):
    """{session id: [mtime_ns, size, status line]} of the sessions indexing skipped as noninformative (a headless run, fewer than
    2 typed prompts) and that have no `meta.json`; the JSONL with that mtime and size is not parsed again. A record from before the
    stamp existed (a list of ids) has None for its value and is parsed once more."""
    found = read_json(root / "skipped.json", {})
    if isinstance(found, list):
        return {sid: None for sid in found}
    return found if isinstance(found, dict) else {}


def read_wanted(root):
    """The wanted map: {session id: {"vectors": bool, "summaries": bool}}, the work a recall asked for and is not done."""
    found = read_json(root / "wanted.json", {})
    return found if isinstance(found, dict) else {}


def clear_wanted(root, sid, work=None):
    """Clears `work` (`vectors` or `summaries`; both when None) of the session's entry; the session leaves the map when both are clear.
    The caller holds the daemon's writing lock."""
    wanted = read_wanted(root)
    if sid not in wanted:
        return
    entry = dict(wanted[sid], **{k: False for k in ([work] if work else ["vectors", "summaries"])})
    if any(entry.values()):
        wanted[sid] = entry
    else:
        del wanted[sid]
    write_json(root / "wanted.json", wanted)
