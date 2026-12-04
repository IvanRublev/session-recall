import tempfile
import unittest
from pathlib import Path

import test_mirror_index as base
from daemon_fixtures import DaemonCase, wait_for

try:
    import numpy
except ImportError:
    numpy = None


class RecoveryTest(DaemonCase):
    def two_prompts(self, sid):
        self.write(
            sid, [base.user(sid + "-1", "alpha prompt", base.at(0)), base.user(sid + "-2", "beta prompt", base.at(1))]
        )

    def restart(self):
        self.ask("exit")
        wait_for(lambda: self.ask() is None)
        self.start()

    def test_folder_without_meta_is_gone_after_restart_and_the_session_is_indexed_again(self):
        self.two_prompts("s1")
        crashed = self.env.run_skill("index", "s1", SESSION_RECALL_TEST_CRASH="before-meta", **base.TZ)
        self.assertEqual(crashed.returncode, 1)
        folder = self.env.data / "sessions" / "s1"
        self.assertTrue((folder / "mirror.md").exists() and not (folder / "meta.json").exists())
        entry = (self.env.data / "sessions.json").read_text()
        self.start()
        self.assertFalse(folder.exists())
        self.assertIn("indexed", self.index("s1"))
        self.assertEqual((self.env.data / "sessions.json").read_text(), entry)
        self.assertTrue((folder / "meta.json").exists())

    def test_kill_after_the_keyword_commit_leaves_one_document_per_message(self):
        self.two_prompts("s1")
        self.env.run_skill("index", "s1", SESSION_RECALL_TEST_CRASH="before-meta", **base.TZ)
        self.start()
        self.index("s1")
        self.assertEqual(
            self.run_py("from session_recall.index import keyword; print(keyword.doc_count())").stdout.strip(), "2"
        )

    def test_keyword_documents_of_sessions_missing_from_sessions_json_are_deleted(self):
        self.two_prompts("s1")
        self.index("s1")
        self.ask("exit")
        wait_for(lambda: self.ask() is None)
        (self.env.data / "sessions.json").write_text("{}")
        self.start()
        self.assertEqual(
            self.run_py("from session_recall.index import keyword; print(keyword.doc_count())").stdout.strip(), "0"
        )

    def test_missing_sessions_json_does_not_wipe_the_keyword_index(self):
        self.two_prompts("s1")
        self.index("s1")
        self.ask("exit")
        wait_for(lambda: self.ask() is None)
        (self.env.data / "sessions.json").unlink()
        self.start()
        self.assertEqual(
            self.run_py("from session_recall.index import keyword; print(keyword.doc_count())").stdout.strip(), "2"
        )

    def test_running_markers_are_deleted_and_results_stay(self):
        pending = self.env.data / "pending"
        pending.mkdir(parents=True)
        (pending / "a.running").write_text("")
        (pending / "a.json").write_text("{}")
        self.start()
        self.assertEqual(sorted(p.name for p in pending.iterdir()), ["a.json"])

    @unittest.skipIf(numpy is None, "numpy is not installed here")
    def test_vector_rows_of_sessions_missing_from_sessions_json_are_dropped(self):
        from session_recall.vector import vectors

        root = Path(tempfile.mkdtemp(prefix="sr-vec-"))
        self.addCleanup(
            lambda: [p.unlink() for p in (root / "vectors").iterdir()] or (root / "vectors").rmdir() or root.rmdir()
        )
        (root / "vectors").mkdir()
        numpy.save(str(root / "vectors" / "chunks-000.npy"), numpy.arange(12, dtype="float32").reshape(4, 3))
        numpy.save(str(root / "vectors" / "chunks-000.ids.npy"), numpy.array([[0, 1], [1, 2], [0, 3], [2, 4]]))
        vectors.prune(root, {0, 2})
        self.assertEqual(numpy.load(str(root / "vectors" / "chunks-000.ids.npy")).tolist(), [[0, 1], [0, 3], [2, 4]])
        self.assertEqual(
            numpy.load(str(root / "vectors" / "chunks-000.npy")).tolist(), [[0, 1, 2], [6, 7, 8], [9, 10, 11]]
        )


if __name__ == "__main__":
    unittest.main()
