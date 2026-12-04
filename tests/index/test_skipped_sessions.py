"""Ticket 22: status counts the sessions indexing skipped as noninformative."""

import json
import os
import unittest
from unittest import mock

import harness
from skipped_case import Case

harness.use_tantivy()

from session_recall.index import indexer  # noqa: E402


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


if __name__ == "__main__":
    unittest.main()
