"""Ticket 22: the skipped-session record across killed, repeated and stopped passes."""

import json
import os
import subprocess
import sys
import unittest
from unittest import mock

import harness
from skipped_case import Case

harness.use_tantivy()

from session_recall.runtime import daemon  # noqa: E402
from session_recall.index import indexer  # noqa: E402


class KillTest(Case):
    def test_a_pass_killed_in_its_second_group_leaves_the_skips_of_the_first_group_only(self):
        for i, sid in enumerate(("one0", "head0")):  # the first group: two skips, newest first
            self.write(sid, 1 if sid.startswith("one") else 3, headless=sid.startswith("head"), age=i)
        self.write("ok", 2, age=100)  # the second group: an indexable session and a skip
        self.write("one1", 1, age=101)
        code = (
            "from session_recall.runtime import daemon, workers; workers.Pool.ready = lambda self: True; daemon.GROUP = 2; "
            "daemon.Daemon().index_range(None, True, None)"
        )
        paths = [str(harness.REPO / "src"), str(harness._tantivy_dir()), str(harness._fastembed_dir())]
        killed = subprocess.run(
            [sys.executable, "-c", code],
            env=dict(os.environ, PYTHONPATH=os.pathsep.join(paths), SESSION_RECALL_TEST_CRASH="before-meta"),
        )
        self.assertEqual(killed.returncode, 9)
        self.assertEqual(self.recorded(), ["head0", "one0"])


class ReparseTest(Case):
    def test_a_recorded_skip_is_not_parsed_again_until_its_jsonl_changes(self):
        self.write("one", 1)
        self.write("head", 3, headless=True)
        self.d.index_range(None, False, None)
        with mock.patch.object(indexer.mirror, "parse", side_effect=AssertionError("parsed again")):
            self.assertEqual(indexer.prepare("one"), "skipped: fewer than 2 typed prompts")
            self.assertEqual(indexer.prepare("head"), "skipped: headless run")
        self.write("one", 2)
        self.assertIsInstance(indexer.prepare("one"), dict)

    def test_a_pass_over_recorded_skips_counts_them_skipped_and_keeps_the_records(self):
        self.write("one", 1)
        self.d.index_range(None, False, None)
        before = (self.data / "skipped.json").read_text()
        self.assertEqual(self.d.index_range(None, False, None), "indexed 0, unchanged 0, skipped 1")
        self.assertEqual((self.data / "skipped.json").read_text(), before)

    def test_a_record_without_a_stamp_is_parsed_once_and_gets_one(self):
        self.write("one", 1)
        (self.data / "skipped.json").write_text(json.dumps(["one"]))
        self.d.index_range(None, False, None)
        self.assertEqual(sorted(json.loads((self.data / "skipped.json").read_text())), ["one"])
        with mock.patch.object(indexer.mirror, "parse", side_effect=AssertionError("parsed again")):
            self.assertEqual(indexer.prepare("one"), "skipped: fewer than 2 typed prompts")


class ExitTest(Case):
    def test_exit_ends_a_running_pass_after_the_group_it_is_committing(self):
        for i in range(8):
            self.write("ok%d" % i, 2)
        with mock.patch.object(daemon, "GROUP", 2):
            self.d.index_range(None, False, lambda part: self.d.stop.set())
        metas = len(list(self.data.glob("sessions/*/meta.json")))
        self.assertTrue(0 < metas < 8, metas)


if __name__ == "__main__":
    unittest.main()
