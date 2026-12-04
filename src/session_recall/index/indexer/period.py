"""Select sessions by the period their JSONL was last written in, such as `2026-03` or `2w`."""

import calendar
import re
import time
from datetime import datetime

from ...core.paths import projects_dir

_PERIOD = re.compile(r"(\d{4})-(0[1-9]|1[0-2])|(\d+)([dwm])")


def period_bounds(period):
    """(start, end) epoch seconds of a `YYYY-MM` or `Nd`/`Nw`/`Nm` period, local time; None for anything else."""
    found = _PERIOD.fullmatch(period)
    if not found:
        return None
    try:
        return _bounds_of(found)
    except (ValueError, OverflowError):
        return None


def _bounds_of(found):
    now = datetime.now()
    if found.group(1):
        year, month = int(found.group(1)), int(found.group(2))
        end = datetime(year + month // 12, month % 12 + 1, 1)
        return datetime(year, month, 1).timestamp(), end.timestamp()
    n, unit = int(found.group(3)), found.group(4)
    if unit != "m":
        return time.time() - n * (1 if unit == "d" else 7) * 86400, float("inf")
    year, month = divmod(now.year * 12 + now.month - 1 - n, 12)
    day = min(now.day, calendar.monthrange(year, month + 1)[1])
    return now.replace(year=year, month=month + 1, day=day).timestamp(), float("inf")


def history(period=None):
    """[(JSONL modification time, session id)] of the sessions last written in `period`, or of every session, newest first."""
    return [(mtime, path.stem) for mtime, path in scan(period)]


def scan(period=None):
    """[(JSONL modification time, path)] of the sessions last written in `period`, or of every session, newest first.

    shortcut: a period selects by JSONL modification time, so a resumed old session counts as recent.
    """
    bounds = period_bounds(period) if period else (0, float("inf"))
    found = []
    for path in projects_dir().glob("*/*.jsonl"):
        try:
            mtime = path.stat().st_mtime
        except OSError:
            continue
        if bounds[0] <= mtime < bounds[1]:
            found.append((mtime, path))
    return sorted(found, reverse=True)
