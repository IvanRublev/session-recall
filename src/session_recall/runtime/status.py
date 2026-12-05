"""The text of the `status` request: counts of the indexed sessions and the state of indexing and interactive recall."""

import math
import time

from ..core import haiku, ledger
from ..core.paths import data_dir, interactive_marker
from ..index import indexer

RATE_WINDOW_MINUTES = 30  # the span of `index` events that gives a stage's rate


def queue_line(daemon):
    """The index queue: sessions waiting per stage and, when every waiting stage has a recent rate, the minutes left."""
    waiting = {"embedding": daemon.pool.queued_sessions(), "summary": len(daemon.stopped)}
    if not any(waiting.values()):
        return "index queue: empty"
    since = time.time() - RATE_WINDOW_MINUTES * 60
    done = {"embedding": 0, "summary": 0}
    stage = {"vectors": "embedding", "summarized": "summary"}
    for r in ledger.read():
        if r.get("type") == "index" and r["time"] >= since and r.get("status") in stage:
            done[stage[r["status"]]] += 1
    line = "index queue: %d sessions waiting (embedding %d, summary %d)" % (
        sum(waiting.values()),
        waiting["embedding"],
        waiting["summary"],
    )
    if any(waiting[s] and not done[s] for s in waiting):
        return line
    minutes = max(waiting[s] * RATE_WINDOW_MINUTES / done[s] for s in waiting if waiting[s])
    return line + ", about %d min left" % math.ceil(minutes)


def report(daemon):
    metas = [indexer._read_json(f / "meta.json", None) for f in sorted((data_dir() / "sessions").glob("*"))]
    metas = [m for m in metas if m]
    skipped = len(indexer.read_skipped(data_dir()))
    lines = [
        "sessions indexed: %d%s, with vectors: %d, summarized: %d"
        % (
            len(metas),
            " (%s noninformative skipped)" % format(skipped, ",") if skipped else "",
            sum(bool(m.get("vectors")) for m in metas),
            sum(bool(m.get("summarized")) for m in metas),
        )
    ]
    failed = sum(bool(m.get("summary_failed")) for m in metas)
    if failed:
        lines[0] += ", summary failed: %d" % failed
    lines.append(queue_line(daemon))
    if haiku.describe():
        lines.append(haiku.describe())
    lines.append("indexing: on")
    lines.append("interactive recall: " + ("off" if interactive_marker().exists() else "on"))
    return "\n".join(lines)
