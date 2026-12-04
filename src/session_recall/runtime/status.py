"""The text of the `status` request: counts of the indexed sessions and the state of indexing and interactive recall."""

from ..core import haiku
from ..core.paths import data_dir, interactive_marker
from ..index import indexer


def report():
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
    if haiku.describe():
        lines.append(haiku.describe())
    lines.append("indexing: on")
    lines.append("interactive recall: " + ("off" if interactive_marker().exists() else "on"))
    return "\n".join(lines)
