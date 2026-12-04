"""The embedding pool puts the text of wanted sessions after new Stop-hook text and before the rest (ticket 09)."""

import threading
import unittest

import harness
from test_vector_pool import Recording, rows

harness.use_tantivy()
harness.use_fastembed()

from session_recall.vector import embedder  # noqa: E402


class PoolTierTest(unittest.TestCase):
    def setUp(self):
        self.pool = Recording(lambda job, matrix: None)
        self.addCleanup(self.pool.close)

    def test_wanted_text_goes_after_new_stop_hook_text_and_before_the_rest(self):
        self.pool.gate = threading.Event()
        gate = self.pool.gate
        self.pool.add(embedder.Job("first", 0, *rows("first", 1)), front=False)
        self.assertTrue(self.pool.started.wait(10))
        self.pool.add(embedder.Job("rest", 1, *rows("rest", 1)), front=False)
        self.pool.add(embedder.Job("wanted", 2, *rows("wanted", 1)), front=False, wanted=True)
        self.pool.add(embedder.Job("fresh", 3, *rows("fresh", 1)), front=True)
        gate.set()
        self.assertTrue(self.pool.wait_idle(10))
        self.assertEqual([b[0].split("-")[0] for b in self.pool.batches], ["first", "fresh", "wanted", "rest"])

    def test_a_long_wanted_session_yields_to_new_stop_hook_text_between_its_batches(self):
        self.pool.gate = threading.Event()
        gate = self.pool.gate
        self.pool.add(embedder.Job("long", 0, *rows("long", embedder.BATCH * 3)), front=False, wanted=True)
        self.assertTrue(self.pool.started.wait(10))
        self.pool.add(embedder.Job("new", 1, *rows("new", 2)), front=True)
        gate.set()
        self.assertTrue(self.pool.wait_idle(10))
        self.assertEqual([b[0].split("-")[0] for b in self.pool.batches], ["long", "new", "long", "long"])

    def test_promote_moves_the_queued_jobs_of_a_session_into_the_wanted_tier(self):
        self.pool.gate = threading.Event()
        gate = self.pool.gate
        self.pool.add(embedder.Job("first", 0, *rows("first", 1)), front=False)
        self.assertTrue(self.pool.started.wait(10))
        self.pool.add(embedder.Job("other", 1, *rows("other", 1)), front=False)
        self.pool.add(embedder.Job("late", 2, *rows("late", 1)), front=False)
        self.pool.promote("late")
        gate.set()
        self.assertTrue(self.pool.wait_idle(10))
        self.assertEqual([b[0].split("-")[0] for b in self.pool.batches], ["first", "late", "other"])


if __name__ == "__main__":
    unittest.main()
