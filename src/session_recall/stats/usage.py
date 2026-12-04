"""The `stats` report, read from the usage ledger `usage.jsonl` (design section 8.1)."""

import calendar
import re
from datetime import datetime

from ..core import ledger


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
    used = sum(r.get(k, 0) for r in calls for k in ledger.TOKENS if k != "output_tokens")
    out, price = sum(r.get("output_tokens", 0) for r in calls), sum(r.get("total_cost_usd", 0) for r in calls)
    return "%d calls · %s in · %s out · $%.2f" % (len(calls), short(used), short(out), price), price


def report(period=None):
    """The text of `stats` for `YYYY-MM`, `all` or (None) the current calendar month; None for any other `period`."""
    if period and period != "all" and not re.fullmatch(r"20\d\d-(0[1-9]|1[0-2])", period):
        return None
    title, start, end = _bounds(period)
    found = [r for r in ledger.read() if start <= r["time"] < end]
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
