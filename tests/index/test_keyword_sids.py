"""Ticket 23: the keyword index keeps `keyword-sids.json`, so the startup prune reads sessions, not messages."""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import harness

harness.use_tantivy()

from session_recall.index import keyword  # noqa: E402


class Case(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="session-recall-sids-"))
        self.addCleanup(shutil.rmtree, str(self.root), ignore_errors=True)
        patch = mock.patch.dict(os.environ, {"SESSION_RECALL_DATA": str(self.root)})
        patch.start()
        self.addCleanup(patch.stop)
        self.file = self.root / "keyword-sids.json"

    def listed(self):
        return sorted(json.loads(self.file.read_text()))

    def held(self):
        """The session ids the index holds, by the full scan."""
        return sorted(keyword._scan(keyword._index()))

    def add(self, *sids):
        keyword.replace_sessions([(sid, [(1, "word of %s" % sid)]) for sid in sids])

    def crash(self, point, code):
        """Runs `code` in a process that exits with 9 at the crash seam `point`."""
        paths = [str(harness.REPO / "src"), str(harness._tantivy_dir())]
        killed = subprocess.run(
            [sys.executable, "-c", "from session_recall.index import keyword\n" + code],
            env=dict(os.environ, PYTHONPATH=os.pathsep.join(paths), SESSION_RECALL_TEST_CRASH=point),
        )
        self.assertEqual(killed.returncode, 9)

    def no_scan(self):
        return mock.patch.object(keyword, "_scan", side_effect=AssertionError("scanned every document"))


class ListTest(Case):
    def test_the_file_lists_a_replaced_session_and_drops_a_deleted_one(self):
        keyword.replace_session("s1", [(1, "alpha")])
        keyword.replace_session("s2", [(1, "beta")])
        self.assertEqual(self.listed(), ["s1", "s2"])
        keyword.delete_session("s1")
        self.assertEqual(self.listed(), ["s2"])

    def test_a_write_that_changes_nothing_does_not_write_the_file(self):
        self.add("s1")
        with mock.patch.object(keyword, "_write_sids") as write:
            keyword.replace_session("s1", [(1, "alpha again"), (2, "more")])
            keyword.delete_session("never-indexed")
        write.assert_not_called()

    def test_a_missing_file_stays_missing_while_the_index_holds_documents(self):
        self.add("old")
        self.file.unlink()
        keyword.replace_session("new", [(1, "gamma")])
        self.assertFalse(self.file.exists())
        keyword.keep_only({"old", "new"})
        self.assertEqual(self.listed(), ["new", "old"])

    def test_a_garbage_file_stays_garbage_while_the_index_holds_documents(self):
        self.add("old")
        self.file.write_text("[1, 2")
        keyword.replace_session("new", [(1, "gamma")])
        self.assertEqual(self.file.read_text(), "[1, 2")


class KeepOnlyTest(Case):
    def test_a_start_with_no_stale_session_scans_no_document(self):
        keyword.replace_sessions([("s%d" % i, [(1, "word %d" % i)]) for i in range(1000)])
        with self.no_scan():
            keyword.keep_only({"s%d" % i for i in range(1000)})
        self.assertEqual(keyword.doc_count(), 1000)

    def test_a_removed_session_loses_its_documents_and_its_entry(self):
        self.add("s1", "s2")
        with self.no_scan():
            keyword.keep_only({"s2"})
        self.assertEqual(self.held(), ["s2"])
        self.assertEqual(self.listed(), ["s2"])

    def test_a_wanted_session_not_indexed_yet_opens_no_writer_and_commits_nothing(self):
        self.add("s1")
        with (
            mock.patch.object(keyword, "_write_sids") as write,
            mock.patch.object(keyword.tantivy.Index, "writer", side_effect=AssertionError("opened a writer")),
        ):
            keyword.keep_only({"s1", "not-yet"})
        write.assert_not_called()

    def test_a_missing_file_costs_one_scan_and_is_rebuilt(self):
        self.add("s1", "s2")
        self.file.unlink()
        with mock.patch.object(keyword, "_scan", wraps=keyword._scan) as scan:
            keyword.keep_only({"s2"})
            self.assertEqual(scan.call_count, 1)
            keyword.keep_only({"s2"})
            self.assertEqual(scan.call_count, 1)
        self.assertEqual(self.held(), ["s2"])
        self.assertEqual(self.listed(), ["s2"])

    def test_a_garbage_file_gives_the_result_of_a_missing_file(self):
        for garbage in ("not json", '{"a": 1}', '["s1", 2]'):
            with self.subTest(garbage=garbage):
                self.add("s1", "s2")
                self.file.write_text(garbage)
                keyword.keep_only({"s2"})
                self.assertEqual(self.held(), ["s2"])
                self.assertEqual(self.listed(), ["s2"])
                keyword.delete_session("s2")

    def test_an_index_built_before_the_file_existed_lists_every_session_after_one_start(self):
        self.add("a", "b", "c")
        self.file.unlink()
        keyword.keep_only({"a", "b", "c"})
        self.assertEqual(self.listed(), ["a", "b", "c"])

    def test_an_index_that_does_not_exist_returns_at_once(self):
        keyword.keep_only({"s1"})
        self.assertFalse(self.file.exists())

    def test_the_normal_path_has_no_all_documents_query(self):
        source = (harness.REPO / "src" / "session_recall" / "index" / "keyword.py").read_text()
        keep_only = source[source.index("def keep_only") : source.index("def doc_count")]
        self.assertNotIn("all_query", keep_only)
        self.assertNotIn("~1M messages", keep_only)


class CrashTest(Case):
    def test_a_kill_after_the_file_write_and_before_the_commit_leaves_an_extra_id(self):
        self.add("s1")
        self.crash("sids-before-commit", "keyword.replace_session('s2', [(1, 'beta')])")
        self.assertEqual(self.listed(), ["s1", "s2"])
        self.assertEqual(self.held(), ["s1"])
        keyword.keep_only({"s1"})
        self.assertEqual(self.held(), ["s1"])
        self.assertEqual(self.listed(), ["s1"])

    def test_a_kill_after_the_deleting_commit_leaves_the_deleted_id_listed(self):
        self.add("s1", "s2")
        self.crash("commit-before-sids", "keyword.keep_only({'s2'})")
        self.assertEqual(self.held(), ["s2"])
        self.assertEqual(self.listed(), ["s1", "s2"])
        keyword.keep_only({"s2"})
        self.assertEqual(self.held(), ["s2"])
        self.assertEqual(self.listed(), ["s2"])

    def test_a_kill_after_a_session_delete_commit_leaves_the_deleted_id_listed(self):
        self.add("s1", "s2")
        self.crash("commit-before-sids", "keyword.delete_session('s1')")
        self.assertEqual(self.held(), ["s2"])
        self.assertEqual(self.listed(), ["s1", "s2"])


if __name__ == "__main__":
    unittest.main()
