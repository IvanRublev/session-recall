"""The usage ledger `usage.jsonl`: the one place that appends a record (design section 8.1); stats/usage.py reports it."""

import json
import threading
import time
import traceback

from .paths import data_dir

TOKENS = ("input_tokens", "output_tokens", "cache_creation_input_tokens", "cache_read_input_tokens")
_writing = threading.Lock()


def append(**record):
    """One ledger line; a ledger that cannot be written never fails the work it records."""
    line = json.dumps(dict(record, time=time.time())) + "\n"
    try:
        with _writing:
            data_dir().mkdir(parents=True, exist_ok=True)
            with open(str(data_dir() / "usage.jsonl"), "a", encoding="utf-8") as handle:
                handle.write(line)
    except OSError:
        traceback.print_exc()


def call(info, answer, failed, retry):
    """A Haiku call record. `info`: purpose, task, mode, sessions. `answer`: the dict that carried `usage` and
    `total_cost_usd` (the envelope or a `result` event), or None when the call reported nothing."""
    answer = answer if isinstance(answer, dict) else {}
    used = answer.get("usage") if isinstance(answer.get("usage"), dict) else {}
    cost = answer.get("total_cost_usd")
    append(
        type="haiku",
        failed=failed,
        retry=retry,
        **info,
        **{k: used[k] if isinstance(used.get(k), (int, float)) else 0 for k in TOKENS},
        total_cost_usd=cost if isinstance(cost, (int, float)) else 0,
    )


_logged = {}  # data folder -> {(session id, status)} already in its ledger


def index(sid, status, messages):
    """An index record, once per session and status."""
    root = str(data_dir())
    if root not in _logged:
        _logged[root] = {(r.get("session"), r.get("status")) for r in read() if r.get("type") == "index"}
    if (sid, status) not in _logged[root]:
        _logged[root].add((sid, status))
        append(type="index", session=sid, status=status, messages=messages)


def read():
    try:
        lines = (data_dir() / "usage.jsonl").read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    found = []
    for line in lines:
        try:
            record = json.loads(line)
        except ValueError:
            continue  # a line cut by a crash
        if isinstance(record, dict) and isinstance(record.get("time"), (int, float)):
            found.append(record)
    return found
