import json
import os
import shutil
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

import harness

harness.use_tantivy()
harness.use_fastembed()

import numpy  # noqa: E402

from session_recall.index import indexer  # noqa: E402
from session_recall.vector import vectors  # noqa: E402
from test_mirror_index import user  # noqa: E402


def now_ts(minutes=0):
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:") + "%02d.000Z" % minutes


def unit(i):
    row = numpy.zeros(768, dtype="float32")
    row[i] = 1
    return row


class StoreCase(unittest.TestCase):
    def setUp(self):
        root = Path(tempfile.mkdtemp(prefix="session-recall-vectors-"))
        self.addCleanup(shutil.rmtree, str(root), ignore_errors=True)
        for key, value in {
            "SESSION_RECALL_DATA": root / "data",
            "CLAUDE_CONFIG_DIR": root / "claude",
            "SESSION_RECALL_TEST_NO_BIRTHTIME": "1",
        }.items():
            os.environ[key] = str(value)
            self.addCleanup(os.environ.pop, key)
        self.data = root / "data"
        self.projects = root / "claude" / "projects"
        indexer._held.clear()

    def make(self, sid, prompts, project="-proj"):
        """Writes and indexes a session of typed prompts; returns its index number."""
        (self.projects / project).mkdir(parents=True, exist_ok=True)
        records = [user("%s-u%d" % (sid, i), text, now_ts(i)) for i, text in enumerate(prompts)]
        (self.projects / project / (sid + ".jsonl")).write_text("".join(json.dumps(r) + "\n" for r in records))
        indexer.index_session(sid)
        return next(int(i) for i, s in json.loads((self.data / "sessions.json").read_text()).items() if s == sid)

    def meta(self, sid):
        return json.loads((self.data / "sessions" / sid / "meta.json").read_text())

    def give_vectors(self, idx, rows, line=1):
        vectors.append(self.data, numpy.array([[idx, line, line, 0]] * len(rows)), numpy.array(rows))


class MemoryMappedCase(StoreCase):
    """Ticket 21: a search reads one memory-mapped segment at a time; `segment_rows` sizes the segments."""

    def setUp(self):
        super().setUp()
        self.rng = numpy.random.default_rng(7)

    def configure(self, **values):
        self.data.mkdir(parents=True, exist_ok=True)
        (self.data / "config.json").write_text(json.dumps(values))

    def segment(self, sessions, lines=None):
        """Appends one segment whose rows belong to `sessions` (one random unit row each); returns its rows and ids."""
        rows = self.rng.normal(size=(len(sessions), 768)).astype("float32")
        rows /= numpy.linalg.norm(rows, axis=1, keepdims=True)
        lines = lines or list(range(1, len(sessions) + 1))
        ids = numpy.array([[s, line, line, 7 * line] for s, line in zip(sessions, lines)])
        vectors.append(self.data, ids, rows)
        return rows, ids

    def five_segments(self):
        for sessions in ([0, 1, 1], [1], [2, 0, 0, 3, 1], [3, 3], [0, 2, 2, 2]):
            self.segment(sessions, lines=[1, 2, 3, 4, 5][: len(sessions)])
        return self.rng.normal(size=768).astype("float32")
