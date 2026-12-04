"""Ticket 20: index workers, the full-speed and capped modes and the index flags."""

import sys
import time
import unittest
from unittest import mock

import harness
from worker_fixtures import Case

harness.use_tantivy()

from session_recall.runtime import workers  # noqa: E402
from session_recall.vector import embedder  # noqa: E402


class WorkerCountTest(unittest.TestCase):
    def test_one_worker_per_logical_cpu_limited_to_the_sessions_left(self):
        for cpus, sessions, want in ((8, 100, 8), (8, 3, 3), (1, 100, 1), (None, 100, 1), (3, 100, 3)):
            with mock.patch("os.cpu_count", return_value=cpus):
                self.assertEqual(workers.count(sessions), want, (cpus, sessions))


class OrderTest(Case):
    def test_results_come_in_order_though_the_first_session_finishes_last(self):
        pool = workers.Pool(4)
        finished = []

        def prepare(sid, force=False):
            time.sleep(0.5 if sid == "s0" else 0)
            finished.append(sid)
            return sid

        pool.prepare = prepare
        got = [sid for sid, _ in pool.ordered(["s%d" % i for i in range(8)])]
        self.assertEqual(got, ["s%d" % i for i in range(8)])
        self.assertEqual(finished[-1], "s0")

    def test_closing_the_stream_ends_every_worker(self):
        self.corpus()
        pool = workers.Pool(3)
        pool.start()
        children = list(pool.children)
        self.assertEqual(len(children), 3)
        stream = pool.ordered([p.stem for p in self.projects.glob("*.jsonl")])
        next(stream)
        stream.close()
        self.assertTrue(all(child.poll() is not None for child in children))


class SpawnTest(unittest.TestCase):
    def run_spawn(self, platform, low):
        with (
            mock.patch.object(sys, "platform", platform),
            mock.patch("shutil.which", return_value="/bin/x"),
            mock.patch("subprocess.Popen") as popen,
        ):
            embedder.spawn("session_recall.runtime.workers", low)
        return popen.call_args

    def test_low_priority_per_platform(self):
        self.assertEqual(self.run_spawn("darwin", True)[0][0][:5], ["nice", "-n", "19", "taskpolicy", "-b"])
        self.assertEqual(self.run_spawn("win32", True)[1]["creationflags"], 0x40)
        self.assertEqual(self.run_spawn("darwin", False)[0][0][0], sys.executable)
        self.assertNotIn("creationflags", self.run_spawn("win32", False)[1])


if __name__ == "__main__":
    unittest.main()
