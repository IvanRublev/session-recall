"""The periodic sweep: indexing the sessions whose Stop hook never ran and removing those whose JSONL is gone."""

import json
import logging

from ..core import config
from ..core.paths import data_dir
from ..index import indexer, mirror
from ..vector import vectors
from . import workers


class SweepMixin:
    def sweep_pass(self):
        """One sweep (design section 4, Sweep); the caller counts it as pending work."""
        root = data_dir()
        with self.writing:
            paths = indexer.by_stem(indexer.list_jsonl())
            gone = self.remove_gone(paths)
            skipped = indexer.read_skipped(root)
            if skipped and set(skipped) - set(paths):
                indexer._write(
                    root / "skipped.json", json.dumps({s: v for s, v in skipped.items() if s in paths}, sort_keys=True)
                )
        self.reindex_missed(paths)
        with self.writing:
            if gone or vectors.exists(root):
                vectors.compact(root, config.get("max_segments"))
        self.collect_stopped()

    def remove_gone(self, paths):
        """Removes the sessions with an index but no JSONL in `paths`; True when any went. The caller holds the writing lock."""
        gone = False
        for folder in sorted((data_dir() / "sessions").glob("*")):
            if folder.name not in paths and (folder / "meta.json").exists():
                self.pool.drop(folder.name)
                self.stopped.pop(folder.name, None)
                indexer.remove_session(folder.name)
                gone = True
        return gone

    def reindex_missed(self, paths):
        """Indexes the sessions of `paths` that have no index yet or changed after setup, at low priority and with one commit
        per session so that a Stop hook is not held up."""
        root = data_dir()
        finished = indexer._read_json(root / "setup.json", {}).get("finished")
        cutoff = mirror.parse_time(finished).timestamp() if finished else None
        with workers.Pool(1, low=True) as pool:
            duty = pool.duty()
            for sid, path in paths.items():
                try:
                    if not (root / "sessions" / sid / "meta.json").exists() and (
                        cutoff is None or path.stat().st_mtime <= cutoff
                    ):
                        continue
                    self.index_low(sid, pool, duty, front=False, path=path)
                except (OSError, indexer.SessionNotFound):
                    pass

    def sweeper(self):
        while not self.stop.wait(float(config.get("sweep_minutes")) * 60):
            try:
                self.sweep()
            except Exception:
                logging.exception("sweeping failed")
