"""The embedding queue of the daemon: batches, Stop-hook text first, dropped sessions (ticket 06)."""

import threading
import unittest

import harness

harness.use_fastembed()

import numpy  # noqa: E402

from session_recall.vector import embedder  # noqa: E402


class Recording(embedder.Pool):
    """A pool whose child is replaced by a function; `gate`, when set, holds the first batch."""

    def __init__(self, done):
        super().__init__(done)
        self.batches = []
        self.gate = None
        self.started = threading.Event()

    def _embed(self, texts):
        self.batches.append(list(texts))
        self.started.set()
        if self.gate is not None:
            self.gate.wait(10)
            self.gate = None
        return numpy.zeros((len(texts), 768), dtype="float32")


def rows(sid, n):
    return [(0, 1, i, 0) for i in range(n)], ["%s-%d" % (sid, i) for i in range(n)]


class PoolTest(unittest.TestCase):
    def setUp(self):
        self.finished = []
        self.done = threading.Event()
        self.pool = Recording(lambda job, matrix: (self.finished.append((job.sid, matrix.shape)), self.done.set()))
        self.addCleanup(self.pool.close)

    def test_a_job_is_embedded_in_batches_and_handed_back_whole(self):
        ids, texts = rows("a", embedder.BATCH * 2 + 1)
        self.pool.add(embedder.Job("a", 0, ids, texts), front=False)
        self.assertTrue(self.done.wait(10))
        self.assertEqual([len(b) for b in self.pool.batches], [embedder.BATCH, embedder.BATCH, 1])
        self.assertEqual(self.finished, [("a", (embedder.BATCH * 2 + 1, 768))])
        self.assertFalse(self.pool.busy())

    def test_new_stop_hook_text_goes_before_the_next_batch_of_a_long_session(self):
        self.pool.gate = threading.Event()
        gate = self.pool.gate
        ids, texts = rows("long", embedder.BATCH * 3)
        self.pool.add(embedder.Job("long", 0, ids, texts), front=False)
        self.assertTrue(self.pool.started.wait(10))
        ids, texts = rows("new", 2)
        self.pool.add(embedder.Job("new", 1, ids, texts), front=True)
        gate.set()
        self.assertTrue(self.pool.wait_idle(10))
        order = [b[0].split("-")[0] for b in self.pool.batches]
        self.assertEqual(order, ["long", "new", "long", "long"])

    def test_queued_lines_cover_every_job_of_a_session_until_it_is_done(self):
        self.pool.gate = threading.Event()
        gate = self.pool.gate
        ids, texts = rows("a", 3)
        self.pool.add(embedder.Job("a", 0, ids, texts), front=True)
        self.assertEqual(self.pool.queued_lines("a"), {0, 1, 2})
        self.assertEqual(self.pool.queued_lines("b"), set())
        gate.set()
        self.assertTrue(self.pool.wait_idle(10))
        self.assertEqual(self.pool.queued_lines("a"), set())

    def test_a_dropped_session_is_never_handed_back_even_when_its_batch_is_running(self):
        self.pool.gate = threading.Event()
        gate = self.pool.gate
        ids, texts = rows("gone", embedder.BATCH * 2)
        self.pool.add(embedder.Job("gone", 0, ids, texts), front=False)
        self.assertTrue(self.pool.started.wait(10))
        self.pool.drop("gone")
        gate.set()
        self.assertTrue(self.pool.wait_idle(10))
        self.assertEqual((self.finished, len(self.pool.batches)), ([], 1))


if __name__ == "__main__":
    unittest.main()
