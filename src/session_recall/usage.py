"""The usage ledger `usage.jsonl` (written by the daemon) and the `stats` report that reads it (design section 8.1)."""

import calendar
import json
import re
import threading
import time
import traceback
from datetime import datetime

from .paths import data_dir

TOKENS = ("input_tokens", "output_tokens", "cache_creation_input_tokens", "cache_read_input_tokens")
_writing = threading.Lock()
_logged = {}  # data folder -> {(session id, status)} already in its ledger


def _append(**record):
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
    _append(
        type="haiku",
        failed=failed,
        retry=retry,
        **info,
        **{k: used[k] if isinstance(used.get(k), (int, float)) else 0 for k in TOKENS},
        total_cost_usd=cost if isinstance(cost, (int, float)) else 0,
    )


def index(sid, status, messages):
    """An index record, once per session and status."""
    root = str(data_dir())
    if root not in _logged:
        _logged[root] = {(r.get("session"), r.get("status")) for r in _read() if r.get("type") == "index"}
    if (sid, status) not in _logged[root]:
        _logged[root].add((sid, status))
        _append(type="index", session=sid, status=status, messages=messages)


def estimate_tokens(text):
    """Tokens of `text` by the embedder's tokenizer; characters over four when the model is not on disk.

    shortcut: the fallback is an order of magnitude, not a count; the figure is shown with `~` either way.
    """
    try:
        from . import chunker

        return len(chunker._offsets(text))
    except Exception:
        return len(text) // 4


def recall(mode, delivery, text):
    """A recall record for a result the agent received; nothing when `text` holds no pointer."""
    from . import pointers

    sessions = pointers.sessions_in(text)
    if sessions:
        _append(
            type="recall",
            mode=mode,
            delivery=delivery,
            sessions=sorted(set(sessions)),
            items=len(sessions),
            characters=len(text),
            tokens=estimate_tokens(text),
        )


SETTLE = 2  # seconds a claimed file is left alone: the hook that claimed it reads it right after the rename
STOP_SETTLE = 600  # a Stop delivery injects only the file's path, which Claude reads in its next step


def log_delivered():
    """Records and deletes each claimed result in `delivered/` that the hook has had time to read."""
    try:
        files = sorted((data_dir() / "delivered").glob("*.json"))
    except OSError:
        return
    for path in files:
        found = re.fullmatch(r"(.+)-(\d+)\.\d+(?:\.(\w+))?\.json", path.name)
        if (
            not found
            or time.time_ns() - int(found.group(2)) < (STOP_SETTLE if found.group(3) == "stop" else SETTLE) * 1e9
        ):
            continue
        try:
            text = json.loads(path.read_text(encoding="utf-8"))["text"]
            path.unlink()
        except (OSError, ValueError, KeyError, TypeError):
            continue
        if isinstance(text, str):
            recall("interactive", found.group(3) or "unknown", text)


def _read():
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


def short(n):
    """999, 1K, 6.7K, 3M: numbers below 1,000 exact, larger ones with K or M and one decimal, a trailing `.0` dropped."""
    if n < 1000:
        return str(int(n))
    unit, size = ("K", 1e3) if round(n / 1e3, 1) < 1000 else ("M", 1e6)
    return ("%.1f" % (n / size)).rstrip("0").rstrip(".") + unit


def _bounds(period):
    """(title, start, end epoch) of `YYYY-MM`, of the current month when None, or of everything for `all`."""
    if period == "all":
        return "all time", 0, float("inf")
    now = datetime.now()
    year, month = (int(period[:4]), int(period[5:])) if period else (now.year, now.month)
    last = calendar.monthrange(year, month)[1]
    return (
        "%s %d (1–%d %s)" % (calendar.month_name[month], year, last, calendar.month_abbr[month]),
        datetime(year, month, 1).timestamp(),
        datetime(year + month // 12, month % 12 + 1, 1).timestamp(),
    )


def _haiku(calls):
    """(the `N calls · in · out · price` line, price) of Haiku call records."""
    used = sum(r.get(k, 0) for r in calls for k in TOKENS if k != "output_tokens")
    out, price = sum(r.get("output_tokens", 0) for r in calls), sum(r.get("total_cost_usd", 0) for r in calls)
    return "%d calls · %s in · %s out · $%.2f" % (len(calls), short(used), short(out), price), price


def report(period=None):
    """The text of `stats` for `YYYY-MM`, `all` or (None) the current calendar month; None for any other `period`."""
    if period and period != "all" and not re.fullmatch(r"20\d\d-(0[1-9]|1[0-2])", period):
        return None
    title, start, end = _bounds(period)
    found = [r for r in _read() if start <= r["time"] < end]
    recalls = [r for r in found if r.get("type") == "recall"]
    messages = {}  # session id -> the message count of its latest index record
    for r in sorted((r for r in found if r.get("type") == "index"), key=lambda r: r["time"]):
        messages[r.get("session")] = r.get("messages", 0)
    calls = [r for r in found if r.get("type") == "haiku"]
    indexing = [r for r in calls if r.get("purpose") == "index"]
    recall_line, recall_price = _haiku([r for r in calls if r.get("purpose") == "recall"])
    index_line, index_price = _haiku(indexing)
    return (
        "\n".join(
            [
                "session-recall stats · " + title,
                "",
                "Recall",
                "  items recalled  %d from %d sessions (~%s tokens)"
                % (
                    sum(r.get("items", 0) for r in recalls),
                    len({s for r in recalls for s in r.get("sessions", [])}),
                    short(sum(r.get("tokens", 0) for r in recalls)),
                ),
                "  Haiku           " + recall_line,
                "",
                "Indexing",
                "  sessions        %d (%s messages)" % (len(messages), short(sum(messages.values()))),
                "  Haiku           " + index_line,
                "  failed/retried  %d / %d"
                % (sum(bool(r.get("failed")) for r in indexing), sum(bool(r.get("retry")) for r in indexing)),
                "",
                "Total Haiku $%.2f at API prices; on a subscription it counts against your plan quota."
                % (recall_price + index_price),
            ]
        )
        + "\n"
    )
