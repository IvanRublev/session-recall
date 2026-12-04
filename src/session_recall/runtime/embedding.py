"""Embedding work: queuing the vectors a session still lacks, saving a finished job, and embedding a query."""

import logging

from ..core import ledger
from ..core.paths import data_dir
from ..index import indexer, mirror
from ..vector import chunker, embedder, model, vectors


class EmbeddingMixin:
    def queue(self, sid, front, path=None):
        """`schedule`, except that a failure (no model yet, unreadable session) is logged and never fails the request."""
        try:
            self.schedule(sid, front, path=path)
        except indexer.SessionNotFound:
            raise
        except Exception:
            logging.exception("queuing the embedding of session %s failed", sid)

    def schedule(self, sid, front, wanted=False, path=None):
        """Queues the embedding of every message of the session that has no vector yet, once it has a typed prompt after
        setup or is in the wanted map. A wanted session's jobs go ahead of the rest, and its `vectors` entry clears
        here when nothing is left to embed. `path` is the session's JSONL when the caller already found it.
        The caller holds the writing lock."""
        root = data_dir()
        finished = indexer._read_json(root / "setup.json", {}).get("finished")
        if not wanted:
            try:
                mtime = (path or indexer.find_jsonl(sid)).stat().st_mtime
            except FileNotFoundError:  # deleted since the caller listed it
                raise indexer.SessionNotFound(sid) from None
            if not finished or mtime <= mirror.parse_time(finished).timestamp():
                return  # a typed prompt after setup needs a JSONL written after setup: the history indexing pass skips the parse
        after, messages = indexer.messages_of(sid, path)
        if not after and not wanted:
            return
        idx = indexer.session_index(root, sid)
        queued = self.pool.queued_lines(sid)
        done = vectors.lines_of(root, idx) | queued
        ids, texts = [], []
        for node_line, line, text in messages:
            if line not in done:
                for start, chunk in chunker.chunks(text):
                    ids.append((idx, node_line, line, start))
                    texts.append(chunk)
        if wanted:
            self.pool.promote(sid)
            if not texts and not queued:
                indexer.clear_wanted(root, sid, "vectors")
        self.pool.add(embedder.Job(sid, idx, ids, texts), front, wanted)

    def want(self, sids):
        """Records the sessions a recall result points into in the wanted map, with the work each still lacks, and queues
        that work ahead of the rest."""
        root = data_dir()
        with self.writing:
            known = set(indexer._read_json(root / "sessions.json", {}).values())
            wanted = indexer.read_wanted(root)
            for sid in sorted(set(sids) & known):
                meta = indexer._read_json(root / "sessions" / sid / "meta.json", None)
                if not meta:
                    continue
                entry = wanted.get(sid, {})
                lacks = {
                    "vectors": entry.get("vectors") or not meta.get("vectors"),
                    "summaries": entry.get("summaries") or not (meta.get("summarized") or meta.get("summary_failed")),
                }
                if any(lacks.values()):
                    wanted[sid] = lacks
            indexer._write_json(root / "wanted.json", wanted)
            for sid in sorted(set(sids) & set(wanted)):
                self.queue_wanted(sid, wanted[sid])

    def queue_wanted(self, sid, entry, path=None):
        """Queues the embedding of a wanted session, `entry` its wanted-map entry; a failure is logged. `path` is the
        session's JSONL when the caller already found it. The caller holds the writing lock."""
        if entry.get("vectors"):
            try:
                self.schedule(sid, False, wanted=True, path=path)
            except indexer.SessionNotFound:
                pass  # the sweep removes the session and its entry
            except Exception:
                logging.exception("queuing the embedding of wanted session %s failed", sid)

    def requeue_wanted(self):
        with self.writing:
            wanted = indexer.read_wanted(data_dir())
            paths = indexer.by_stem(indexer.list_jsonl())
            for sid in sorted(wanted):
                if sid in paths:  # a session with no JSONL is the sweep's to remove
                    self.queue_wanted(sid, wanted[sid], paths[sid])

    def store(self, job, matrix):
        """Saves what the child returned as a new segment and sets the session's `vectors` flag; the daemon is the only writer."""
        import numpy

        root = data_dir()
        with self.writing:
            if indexer._read_json(root / "sessions.json", {}).get(str(job.idx)) != job.sid:
                return  # the session was deleted meanwhile
            vectors.append(root, numpy.array(job.ids), matrix)
            meta = indexer._read_json(root / "sessions" / job.sid / "meta.json", None)
            if meta is not None and not meta.get("vectors"):
                indexer._write_json(root / "sessions" / job.sid / "meta.json", dict(meta, vectors=True))
                ledger.index(job.sid, "vectors", indexer.message_count(job.sid))
            if not self.pool.others(job):
                indexer.clear_wanted(root, job.sid, "vectors")

    def embed_query(self, text):
        """The query's vector from the model the daemon keeps loaded; None when no session has vectors or the model does not load."""
        if not vectors.exists(data_dir()):
            return None
        try:
            with self.loading:
                if self.query_model is None:
                    self.query_model = model.load()
            return embedder.query(self.query_model, text)
        except Exception:
            logging.exception("embedding the query failed")
            return None
