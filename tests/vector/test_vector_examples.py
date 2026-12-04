"""The committed vectors of the 15 example sessions in tests/_fixtures/examples/vectors/ (ticket 06)."""

import json
import shutil
import tempfile
import unittest
from pathlib import Path

import harness
import make_example_vectors as examples

harness.use_tantivy()
harness.use_fastembed()

import numpy  # noqa: E402

COMMITTED = examples.OUT
SMALL = "a0000001-0000-4000-8000-000000000000"


def committed():
    return numpy.load(str(COMMITTED / "chunks-000.npy")), numpy.load(str(COMMITTED / "chunks-000.ids.npy"))


class CommittedVectorsTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="session-recall-examples-"))
        self.addCleanup(shutil.rmtree, str(self.root), ignore_errors=True)
        self.sids = examples.index_examples(self.root)
        self.addCleanup(self.restore_env)

    def restore_env(self):
        import os

        for key in ("SESSION_RECALL_DATA", "CLAUDE_CONFIG_DIR", "SESSION_RECALL_TEST_NO_BIRTHTIME"):
            os.environ.pop(key, None)

    def test_the_files_are_in_the_plugin_storage_format_and_their_session_map_names_the_examples(self):
        rows, ids = committed()
        sessions = json.loads((COMMITTED / "sessions.json").read_text())
        self.assertEqual(
            (rows.dtype, rows.shape[1], len(rows), ids.shape), (numpy.float32, 768, len(ids), (len(rows), 4))
        )
        self.assertEqual(sorted(sessions.values()), sorted(self.sids))
        self.assertTrue(set(ids[:, 0].tolist()) <= {int(i) for i in sessions})

    def test_recomputing_a_session_with_the_real_chunker_and_embedder_gives_the_committed_vectors(self):
        sessions = json.loads((COMMITTED / "sessions.json").read_text())
        idx = next(int(i) for i, sid in sessions.items() if sid == SMALL)
        ids, texts = examples.session_rows(SMALL)
        fresh = examples.embed(texts)
        rows, held = committed()
        mine = held[:, 0] == idx
        self.assertEqual(held[mine].tolist(), [list(map(int, row)) for row in ids])
        self.assertTrue(numpy.allclose(rows[mine], fresh, atol=1e-5))

    def test_indexing_a_session_whose_committed_rows_were_copied_in_sets_its_vectors_flag(self):
        from session_recall.index import indexer
        from session_recall.core.paths import data_dir

        shutil.copytree(str(COMMITTED), str(data_dir() / "vectors"), ignore=shutil.ignore_patterns("sessions.json"))
        shutil.copy(str(COMMITTED / "sessions.json"), str(data_dir() / "sessions.json"))
        indexer.index_session(SMALL, force=True)
        meta = json.loads((data_dir() / "sessions" / SMALL / "meta.json").read_text())
        self.assertTrue(meta["vectors"])


if __name__ == "__main__":
    unittest.main()
