import os
import time
import unittest
from datetime import datetime

from search_case import SearchCase, ts
from index_case import TZ, user

DAY = 86400


class IndexCommandTest(SearchCase):
    def file(self, sid, mtime):
        self.write(sid, [user(sid + "-1", "one", ts(0)), user(sid + "-2", "two", ts(0, 1))])
        path = self.env.projects / "-proj" / (sid + ".jsonl")
        os.utime(str(path), (mtime, mtime))

    def run_index(self, *args):
        out = self.env.run_skill("index", *args, **TZ)
        self.assertEqual(out.returncode, 0, out.stderr)
        return out.stdout

    def check(self, arg, ages_in_days, inside):
        now = time.time()
        for sid, age in ages_in_days.items():
            self.file(sid, now - age * DAY)
        self.run_index(arg)
        self.assertEqual({s for s in ages_in_days if self.indexed(s)}, set(inside))

    def test_relative_days(self):
        self.check("30d", {"a": 5, "b": 20, "c": 45, "d": 400}, ["a", "b"])

    def test_relative_weeks(self):
        self.check("12w", {"a": 70, "b": 100}, ["a"])

    def test_relative_months(self):
        self.check("6m", {"a": 150, "b": 220}, ["a"])

    def test_month(self):
        def stamp(y, m, d):
            return datetime(y, m, d, 12).timestamp()

        for sid, when in {"a": stamp(2026, 3, 15), "b": stamp(2026, 2, 15), "c": stamp(2026, 4, 15)}.items():
            self.file(sid, when)
        self.run_index("2026-03")
        self.assertEqual([s for s in "abc" if self.indexed(s)], ["a"])

    def test_no_argument_indexes_every_session_not_yet_indexed_without_vectors_or_haiku(self):
        now = time.time()
        for sid, age in {"a": 5, "b": 400, "c": 900}.items():
            self.file(sid, now - age * DAY)
        self.assertIn("indexed 3, unchanged 0", self.run_index())
        self.assertIn("indexed 0, unchanged 3", self.run_index())
        self.assertEqual(self.doc_count(), 6)
        self.assertEqual(self.env.fake_claude.calls(), [])
        self.assertFalse((self.env.data / "vectors").exists())

    def test_single_session_id_still_prints_its_status_line(self):
        self.file("a", time.time())
        self.assertEqual(self.run_index("a").strip(), "a indexed: 2 nodes")


if __name__ == "__main__":
    unittest.main()
