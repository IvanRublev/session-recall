"""Ticket 27: `status` shows the index queue and the time left, calculated from the usage ledger and the live queues."""

import json
import os
import re
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace

import harness

harness.use_tantivy()

from session_recall.runtime import status  # noqa: E402
from session_recall.vector import embedder  # noqa: E402


class QueueLineTest(unittest.TestCase):
    def setUp(self):
        self.data = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: os.environ.pop("SESSION_RECALL_DATA", None))
        os.environ["SESSION_RECALL_DATA"] = str(self.data)
        self.pool = embedder.Pool(lambda job, matrix: None)
        self.daemon = SimpleNamespace(pool=self.pool, stopped={})

    def queue(self, embedding=0, summary=0):
        self.pool.rest[:] = [embedder.Job("e%d" % i, 0, [(0, 0, 1)], ["text"]) for i in range(embedding)]
        self.daemon.stopped.clear()
        self.daemon.stopped.update({"s%d" % i: 0 for i in range(summary)})

    def events(self, status_name, count, minutes_ago=5):
        with open(str(self.data / "usage.jsonl"), "a") as handle:
            for i in range(count):
                record = {"type": "index", "session": "x%d" % i, "status": status_name, "messages": 1}
                handle.write(json.dumps(dict(record, time=time.time() - minutes_ago * 60)) + "\n")

    def line(self):
        found = [row for row in status.report(self.daemon).splitlines() if row.startswith("index queue")]
        self.assertEqual(len(found), 1)
        return found[0]

    def test_the_larger_stage_time_is_shown_in_whole_minutes(self):
        self.queue(embedding=12, summary=2)
        self.events("vectors", 30)
        self.events("summarized", 3)
        self.assertEqual(self.line(), "index queue: 14 sessions waiting (embedding 12, summary 2), about 20 min left")

    def test_a_stage_without_a_rate_leaves_the_time_out(self):
        self.queue(embedding=12, summary=2)
        self.events("summarized", 3)
        self.assertEqual(self.line(), "index queue: 14 sessions waiting (embedding 12, summary 2)")

    def test_an_empty_queue_prints_empty(self):
        self.events("vectors", 30)
        self.assertEqual(self.line(), "index queue: empty")

    def test_the_time_follows_the_rate_and_the_queue_at_each_call(self):
        self.queue(embedding=12)
        self.events("vectors", 30)
        before = int(re.search(r"about (\d+) min", self.line()).group(1))
        self.events("vectors", 10)
        self.queue(embedding=6)
        after = int(re.search(r"about (\d+) min", self.line()).group(1))
        self.assertLess(after, before)

    def test_events_older_than_the_window_do_not_count(self):
        self.queue(embedding=12)
        self.events("vectors", 30, minutes_ago=status.RATE_WINDOW_MINUTES + 10)
        self.assertEqual(self.line(), "index queue: 12 sessions waiting (embedding 12, summary 0)")

    def test_the_line_sits_between_the_counts_and_indexing_on(self):
        self.queue(embedding=1)
        lines = status.report(self.daemon).splitlines()
        self.assertTrue(lines[0].startswith("sessions indexed"))
        self.assertTrue(lines[1].startswith("index queue"))
        self.assertEqual(lines[-2:], ["indexing: on", "interactive recall: on"])

    def test_nothing_is_stored_and_the_ledger_keeps_its_keys(self):
        self.queue(embedding=12, summary=2)
        self.events("vectors", 30)
        status.report(self.daemon)
        status.report(self.daemon)
        self.assertEqual(sorted(p.name for p in self.data.iterdir()), ["usage.jsonl"])
        keys = {tuple(sorted(json.loads(row))) for row in (self.data / "usage.jsonl").read_text().splitlines()}
        self.assertEqual(keys, {("messages", "session", "status", "time", "type")})

    def test_the_queue_comes_from_the_daemon_not_from_wanted_json(self):
        (self.data / "wanted.json").write_text("{}")
        self.queue(embedding=5)
        self.assertEqual(self.line(), "index queue: 5 sessions waiting (embedding 5, summary 0)")


if __name__ == "__main__":
    unittest.main()
