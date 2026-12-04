"""Indexing requests: one session at the 30% cap, a Stop hook's session, and the commit of a group of parsed sessions."""

import json
import logging
import time
from collections import Counter

from ..core.paths import data_dir
from ..index import indexer
from . import workers


def outcome(result):
    """(status, error) of one session's `index_group` result: a status line, or the exception it raised."""
    if isinstance(result, (OSError, indexer.SessionNotFound)):
        return "skipped", None
    if isinstance(result, Exception):
        logging.error("indexing a session failed", exc_info=result)
        return "failed", str(result)
    return result.split(":")[0], None


class GroupCommit:
    """The sessions of a pass over many, collected in `group` and committed with one keyword commit each.
    `found` is [(mtime, session id)] of the whole pass; `send` gets one part per session; `duty` (None at full speed)
    holds the committing thread to the cap."""

    def __init__(self, daemon, found, send, duty):
        self.daemon, self.found, self.send, self.duty = daemon, found, send, duty
        self.group, self.counts, self.number = [], Counter(), 0

    def commit(self):
        with self.daemon.writing:
            results = indexer.index_group(self.group)
            self.daemon.record_skips(results)
        for sid, result in results:
            self.number += 1
            status, error = outcome(result)
            self.counts[status] += 1
            if self.send:
                self.send(
                    {
                        "done": self.number,
                        "total": len(self.found),
                        "mtime": self.found[self.number - 1][0],
                        "sid": sid,
                        "status": status,
                        "error": error,
                    }
                )
        self.group.clear()
        if self.duty:
            self.duty.pause()

    def summary(self):
        counts = self.counts
        line = "indexed %d, unchanged %d, skipped %d" % (counts["indexed"], counts["unchanged"], counts["skipped"])
        return line + (", failed %d" % counts["failed"] if counts["failed"] else "")


class IndexingMixin:
    def index(self, target, mode=None, send=None):
        """`mode` is "full" (one worker per logical CPU) or, when None, the 30% cap. A single session always runs capped.
        `send` gets one part per session finished (progress of setup and of `index`)."""
        with self.busy():
            if target is None or indexer.period_bounds(target):
                return {"output": self.index_range(target, mode == "full", send), "code": 0}
            try:
                with workers.Pool(1, low=True) as pool:
                    status = self.index_low(target, pool, pool.duty(), front=False)
                return {"output": "%s %s" % (target, status), "code": 0}
            except indexer.SessionNotFound:
                return {"output": "session-recall: no session %s under the projects folder." % target, "code": 1}

    def index_low(self, sid, pool, duty, front, path=None):
        """Indexes one session at the 30% cap: a low-priority worker parses it, the commit takes the writing lock and queues
        the embedding, then `duty` sleeps as long as the cap needs. Returns the status line. `path` is the session's JSONL
        when the caller already found it."""
        prepared = "unchanged" if indexer.unchanged(sid, path) else pool.prepare(sid, path=path)
        with self.writing:
            line = indexer.index_session(sid, prepared=prepared)
            self.queue(sid, front=front, path=path)
            self.record_skips([(sid, line)])
        duty.pause()
        return line

    def record_skips(self, results):
        """Updates the skip file with `results`, [(sid, status line or exception)], after their `meta.json` writes: a session
        skipped as noninformative that has no `meta.json` is recorded; a session with any other status line leaves the record.
        An exception (a JSONL deleted during the pass) changes nothing. The caller holds the writing lock."""
        root = data_dir()
        skipped = indexer.read_skipped(root)
        found = dict(skipped)
        for sid, status in results:
            if not isinstance(status, str):
                continue
            if status in indexer.NONINFORMATIVE and not (root / "sessions" / sid / "meta.json").exists():
                stamp = getattr(status, "stamp", None)
                found[sid] = [*stamp, str(status)] if stamp else found.get(sid)
            else:
                found.pop(sid, None)
        if found != skipped:
            indexer._write(root / "skipped.json", json.dumps(found, sort_keys=True))

    def stop_hook(self, sid):
        """The Stop hook's request: index the session's new messages, then queue their embedding ahead of the rest."""
        with self.busy():
            try:
                with workers.Pool(1, low=True) as pool:
                    self.index_low(sid, pool, pool.duty(), front=True)
                self.stopped[sid] = time.time()
            except indexer.SessionNotFound:
                return {"ok": False}
        return {"ok": True}
