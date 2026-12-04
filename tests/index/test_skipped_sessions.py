"""Ticket 22: status counts the sessions indexing skipped as noninformative."""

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
from test_mirror_index import at, user

harness.use_tantivy()

from session_recall.runtime import daemon  # noqa: E402
from session_recall.index import indexer  # noqa: E402


class Case(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="session-recall-skipped-"))
        self.addCleanup(shutil.rmtree, str(self.root), ignore_errors=True)
        patch = mock.patch.dict(
            os.environ,
            {
                "CLAUDE_CONFIG_DIR": str(self.root / "claude"),
                "SESSION_RECALL_DATA": str(self.root / "data"),
                "TZ": "Europe/Berlin",
            },
        )
        patch.start()
        self.addCleanup(patch.stop)
        self.projects = self.root / "claude" / "projects" / "-proj"
        self.projects.mkdir(parents=True)
        self.data = self.root / "data"
        self.data.mkdir()
        self.set_finished("2000-01-01T00:00:00+0000")
        indexer._held.clear()
        self.addCleanup(indexer._held.clear)
        patch = mock.patch.object(daemon.Daemon, "queue")  # no embedding model in a unit test
        patch.start()
        self.addCleanup(patch.stop)
        self.d = daemon.Daemon()

    def set_finished(self, stamp):
        (self.data / "setup.json").write_text(json.dumps({"finished": stamp}))

    def write(self, sid, prompts, headless=False, age=0):
        extra = {"entrypoint": "sdk-cli"} if headless else {}
        path = self.projects / (sid + ".jsonl")
        path.write_text(
            "".join(
                json.dumps(user("%s-%d" % (sid, i), "word%d of %s" % (i, sid), at(i), **extra)) + "\n"
                for i in range(prompts)
            )
        )
        if age:
            os.utime(str(path), (path.stat().st_atime - age, path.stat().st_mtime - age))
        return path

    def corpus(self):
        for i in range(3):
            self.write("ok%d" % i, 2)
        for i in range(2):
            self.write("head%d" % i, 3, headless=True)
        for i in range(4):
            self.write("one%d" % i, 1)

    def first(self):
        return self.d.status().splitlines()[0]

    def recorded(self):
        path = self.data / "skipped.json"
        return sorted(json.loads(path.read_text())) if path.exists() else []


class CountTest(Case):
    def test_status_shows_the_skipped_count_in_parentheses_after_the_indexed_count(self):
        self.corpus()
        self.d.index_range(None, False, None)
        self.assertEqual(self.first(), "sessions indexed: 3 (6 noninformative skipped), with vectors: 0, summarized: 0")

    def test_a_fresh_data_directory_prints_no_parentheses(self):
        self.assertEqual(self.first(), "sessions indexed: 0, with vectors: 0, summarized: 0")

    def test_1200_recorded_skips_print_with_a_thousands_separator(self):
        (self.data / "skipped.json").write_text(json.dumps(["s%d" % i for i in range(1200)]))
        self.assertEqual(
            self.first(), "sessions indexed: 0 (1,200 noninformative skipped), with vectors: 0, summarized: 0"
        )

    def test_the_count_is_the_same_for_setup_capped_full_sweep_stop_hook_and_single_session_index(self):
        self.write("head", 3, headless=True)
        self.write("one", 1)
        paths = {
            "setup": lambda: self.d.index(None, "full", lambda part: None),
            "capped": lambda: self.d.index(None),
            "full": lambda: self.d.index(None, "full"),
            "sweep": lambda: self.d.sweep(),
            "stop": lambda: [self.d.stop_hook(sid) for sid in ("head", "one")],
            "single": lambda: [self.d.index(sid) for sid in ("head", "one")],
        }
        for name, run in paths.items():
            with self.subTest(path=name):
                (self.data / "skipped.json").unlink(missing_ok=True)
                run()
                self.assertEqual(
                    self.first(), "sessions indexed: 0 (2 noninformative skipped), with vectors: 0, summarized: 0"
                )

    def test_running_the_same_pass_twice_records_no_session_twice(self):
        self.corpus()
        self.d.index_range(None, False, None)
        self.d.index_range(None, False, None)
        self.assertEqual(len(self.recorded()), 6)
        self.assertEqual(self.recorded(), sorted(set(self.recorded())))


class LifecycleTest(Case):
    def test_a_session_whose_jsonl_vanishes_during_the_pass_is_not_recorded(self):
        self.write("one", 1)
        ghost = (1.0, self.projects / "ghost.jsonl")
        real = indexer.scan(None)
        with mock.patch.object(indexer, "scan", return_value=real + [ghost]):
            self.assertIn("skipped 2", self.d.index_range(None, False, None))
        self.assertEqual(self.recorded(), ["one"])
        self.assertNotIn("ghost", (self.data / "skipped.json").read_text())

    def test_an_indexable_session_deleted_while_it_is_indexed_is_not_recorded(self):
        self.write("ok", 2)
        with mock.patch.dict(os.environ, {"SESSION_RECALL_TEST_DELETE_JSONL": "before-meta"}):
            self.d.index_range(None, False, None)
        self.assertEqual(self.recorded(), [])

    def test_a_recorded_session_that_gains_a_second_prompt_leaves_the_record_and_counts_as_indexed(self):
        self.write("one", 1)
        self.write("ok", 2)
        self.d.index_range(None, False, None)
        self.assertEqual(self.first(), "sessions indexed: 1 (1 noninformative skipped), with vectors: 0, summarized: 0")
        self.write("one", 2)
        self.d.index_range(None, False, None)
        self.assertEqual(self.first(), "sessions indexed: 2, with vectors: 0, summarized: 0")
        self.assertEqual(self.recorded(), [])

    def test_a_recorded_session_indexed_by_a_summary_pass_leaves_the_record(self):
        self.write("one", 1)
        self.d.index_range(None, False, None)
        self.write("one", 2)
        self.d.summarize("one", 0)
        self.assertEqual(self.recorded(), [])
        self.assertEqual(self.first(), "sessions indexed: 1, with vectors: 0, summarized: 0")

    def test_the_sweep_removes_the_record_of_a_session_whose_jsonl_is_gone(self):
        self.write("one", 1)
        self.write("head", 2, headless=True)
        self.d.index_range(None, False, None)
        (self.projects / "one.jsonl").unlink()
        self.d.sweep()
        self.assertEqual(self.recorded(), ["head"])
        self.assertNotIn("one", (self.data / "skipped.json").read_text())

    def test_an_indexed_session_rewritten_to_one_prompt_stays_indexed_and_is_not_recorded(self):
        self.write("ok", 2)
        self.d.index_range(None, False, None)
        self.write("ok", 1, age=-10)
        self.d.index_range(None, False, None)
        self.assertEqual(self.first(), "sessions indexed: 1, with vectors: 0, summarized: 0")
        self.assertEqual(self.recorded(), [])

    def test_a_session_skipped_before_the_record_existed_is_recorded_by_index_and_not_by_the_sweep(self):
        self.write("one", 1)
        self.set_finished("2099-01-01T00:00:00+0000")  # the JSONL is older than setup
        self.d.sweep()
        self.assertEqual(self.recorded(), [])
        self.d.index("30d")
        self.assertEqual(self.recorded(), ["one"])

    def test_no_session_is_both_recorded_and_indexed(self):
        self.corpus()
        self.d.index_range(None, False, None)
        self.write("one0", 2)
        self.d.index_range(None, False, None)
        indexed = {p.parent.name for p in (self.data / "sessions").glob("*/meta.json")}
        self.assertEqual(indexed & set(self.recorded()), set())
        self.assertEqual(len(indexed) + len(self.recorded()), 9)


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
