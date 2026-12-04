"""Ticket 20: the full-speed and capped index modes."""

import unittest
from unittest import mock

import harness
from worker_fixtures import Case

harness.use_tantivy()

from session_recall.runtime import daemon, workers  # noqa: E402
from session_recall.index import indexer, keyword  # noqa: E402


class ModeTest(Case):
    def run_range(self, full, send=None):
        d = daemon.Daemon()
        return d.index_range(None, full, send)

    def test_the_parallel_pass_writes_what_the_serial_pass_writes(self):
        self.assert_parallel_equals_serial()

    def test_the_grouped_pass_writes_what_the_serial_pass_writes_with_groups_of_more_than_one(self):
        with mock.patch.object(workers.Pool, "ready", return_value=True):  # every group closes full
            self.assert_parallel_equals_serial()

    def assert_parallel_equals_serial(self):
        self.corpus()
        parallel = self.use_data("parallel")
        with mock.patch("os.cpu_count", return_value=8):
            self.run_range(True)
        queries = ["the", "test", "fix", "session", "index"]
        found = [self.ranked(q) for q in queries]
        serial = self.use_data("serial")
        for _, sid in indexer.history():
            indexer.index_session(sid)
        self.maxDiff = None
        self.assertEqual(set(self.snapshot(parallel)), set(self.snapshot(serial)))
        self.assertEqual([k for k, v in self.snapshot(parallel).items() if self.snapshot(serial)[k] != v], [])
        self.assertEqual(found, [self.ranked(q) for q in queries])

    def ranked(self, query):
        """The hits with scores rounded and ties in a fixed order: a tie breaks by position in the segments, which differ
        when a pass commits in groups."""
        return sorted(
            ((sid, line, round(score, 5)) for sid, line, score in keyword.search(query)),
            key=lambda hit: (-hit[2], hit[0], hit[1]),
        )

    def test_full_speed_starts_the_worker_count_and_capped_one_low_priority_worker(self):
        count = self.corpus()
        made = []
        real = workers.Pool

        def spy(size, low=False):
            made.append((size, low))
            return real(size, low)

        with mock.patch.object(workers, "Pool", spy), mock.patch("os.cpu_count", return_value=8):
            self.run_range(True)
            self.use_data("b")
            self.run_range(False)
        self.assertEqual(made, [(min(8, count), False), (1, True)])

    def test_progress_parts_count_up_and_a_lost_client_ends_the_workers(self):
        self.corpus()
        parts = []
        self.run_range(True, parts.append)
        self.assertEqual([p["done"] for p in parts], list(range(1, len(parts) + 1)))
        self.assertEqual([p["mtime"] for p in parts], sorted((p["mtime"] for p in parts), reverse=True))
        self.use_data("b")
        made = []
        real = workers.Pool
        with mock.patch.object(workers, "Pool", lambda *a, **k: made.append(real(*a, **k)) or made[-1]):

            def gone(part):
                raise ConnectionError

            with self.assertRaises(ConnectionError):
                self.run_range(True, gone)
        self.assertTrue(all(child.poll() is not None for pool in made for child in pool.children))
        self.assertTrue(all(not p.name.endswith(".tmp") for p in (self.root / "b").rglob("*")))

    def test_a_rerun_after_a_stop_indexes_only_the_rest(self):
        self.corpus()
        data = self.use_data("c")
        seen = []

        def stop(part):
            seen.append(part)
            if len(seen) == 5:
                raise ConnectionError

        with self.assertRaises(ConnectionError):
            self.run_range(True, stop)
        before = {p.name for p in (data / "sessions").glob("*")}
        again = []
        self.run_range(True, again.append)
        self.assertEqual(sum(p["status"] == "unchanged" for p in again) >= len(before) - 1, True)
        self.assertEqual(len(list((data / "sessions").glob("*"))) >= len(before), True)


class LowPriorityTest(Case):
    def spy(self):
        made = []
        real = workers.Pool
        patch = mock.patch.object(workers, "Pool", lambda *a, **k: made.append((a, k)) or real(*a, **k))
        patch.start()
        self.addCleanup(patch.stop)
        return made

    def test_the_stop_hook_the_sweep_and_a_single_session_parse_in_one_low_priority_worker(self):
        self.corpus()
        data = self.use_data("s")
        data.mkdir()
        (data / "setup.json").write_text('{"finished": "2000-01-01T00:00:00+0000"}')
        made = self.spy()
        patch = mock.patch.object(daemon.Daemon, "queue")  # no embedding model in a unit test
        patch.start()
        self.addCleanup(patch.stop)
        sid = sorted(p.stem for p in self.projects.glob("*.jsonl"))[0]
        d = daemon.Daemon()
        self.assertEqual(d.stop_hook(sid), {"ok": True})
        d.sweep()
        self.assertEqual(d.index(sid)["code"], 0)
        self.assertEqual(made, [((1,), {"low": True})] * 3)
        self.assertGreater(len(list((data / "sessions").glob("*"))), 1)


if __name__ == "__main__":
    unittest.main()
