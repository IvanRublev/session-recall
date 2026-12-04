"""Ticket 25: each vector segment keeps `chunks-NNN.owners.json`, so the startup prune loads ids only for stale segments."""

import json
import os
import subprocess
import sys
from unittest import mock

import harness

harness.use_tantivy()
harness.use_fastembed()

import numpy  # noqa: E402

from session_recall.vector import vectors  # noqa: E402
from store_fixtures import StoreCase, unit  # noqa: E402


class Case(StoreCase):
    def folder(self):
        return self.data / "vectors"

    def owners(self, number):
        return json.loads((self.folder() / ("chunks-%03d.owners.json" % number)).read_text())

    def listed(self):
        return {p.name: p.read_bytes() for p in self.folder().iterdir()}

    def segment(self, *sessions):
        vectors.append(
            self.data,
            numpy.array([[s, 1, i + 1, 0] for i, s in enumerate(sessions)]),
            numpy.array([unit(i) for i in range(len(sessions))]),
        )

    def sixty_six(self):
        for idx in range(66):
            self.segment(idx)

    def no_load(self):
        return mock.patch.object(vectors, "_load_ids", side_effect=AssertionError("loaded an ids file"))

    def loads(self):
        """Patches the ids loader of `prune` and `_keep_rows` to count; `named(mocked)` lists the files it loaded."""
        return mock.patch.object(vectors, "_load_ids", wraps=vectors._load_ids)

    @staticmethod
    def named(mocked):
        return sorted(call.args[0].name for call in mocked.call_args_list)

    def crash(self, point, code):
        """Runs `code` in a process that exits with 9 at the crash seam `point`."""
        paths = [str(harness.REPO / "src"), str(harness._fastembed_dir())]
        killed = subprocess.run(
            [sys.executable, "-c", "import numpy\nfrom session_recall.vector import vectors\n" + code],
            env=dict(os.environ, PYTHONPATH=os.pathsep.join(paths), SESSION_RECALL_TEST_CRASH=point),
        )
        self.assertEqual(killed.returncode, 9)

    def rows(self):
        """Every id row of every segment, sorted."""
        stacked = [numpy.load(str(i)) for _, i in vectors._segments(self.data)]
        return sorted(map(tuple, numpy.concatenate(stacked).tolist())) if stacked else []
