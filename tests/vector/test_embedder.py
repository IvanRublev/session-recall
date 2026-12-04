"""The capped background embedder: prefixes, the duty cycle and the child process (ticket 06)."""

import base64
import json
import os
import subprocess
import sys
import unittest

from unittest import mock

import harness

harness.use_fastembed()

import numpy  # noqa: E402

from session_recall.vector import embedder  # noqa: E402
from session_recall.vector import model  # noqa: E402

SRC = str(harness.REPO / "src")


class FakeClock:
    """A CPU clock and a wall clock that advance together: `work` burns CPU and wall time, sleeping only wall time."""

    def __init__(self):
        self.cpu_time = self.wall_time = 0.0

    def cpu(self):
        return self.cpu_time

    def wall(self):
        return self.wall_time

    def work(self, cpu_seconds, wall_seconds):
        self.cpu_time += cpu_seconds
        self.wall_time += wall_seconds

    def sleep(self, seconds):
        self.wall_time += seconds


class DutyCycleTest(unittest.TestCase):
    def test_the_sleep_it_picks_keeps_the_cpu_average_at_30_percent_of_the_machine(self):
        clock = FakeClock()
        duty = embedder.DutyCycle(clock.cpu, clock.wall, cpus=4, sleep=clock.sleep)
        for _ in range(40):
            clock.work(cpu_seconds=2.0, wall_seconds=1.0)  # two busy threads
            duty.pause()
            self.assertLessEqual(clock.cpu() / (clock.wall() * 4), 0.3 + 1e-9)
        self.assertGreater(clock.cpu() / (clock.wall() * 4), 0.29)  # it does not sleep more than it must

    def test_it_does_not_sleep_when_the_average_is_already_under_the_cap(self):
        clock = FakeClock()
        duty = embedder.DutyCycle(clock.cpu, clock.wall, cpus=8, sleep=clock.sleep)
        clock.work(cpu_seconds=2.0, wall_seconds=1.0)  # 25% of 8 CPUs
        self.assertEqual(duty.pause(), 0)
        self.assertEqual(clock.wall(), 1.0)


class EmbedTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        patch = mock.patch.dict(os.environ, {"SESSION_RECALL_DATA": str(harness.model_cache())})
        patch.start()
        cls.addClassCleanup(patch.stop)
        cls.model = model.load(threads=2)

    def raw(self, text):
        vector = next(iter(self.model.embed([text])))
        return vector / numpy.linalg.norm(vector)

    def test_documents_and_queries_carry_their_prefixes_and_come_back_unit_length(self):
        documents = embedder.documents(self.model, ["alpha beta"])
        self.assertEqual((documents.dtype, documents.shape), (numpy.float32, (1, 768)))
        self.assertAlmostEqual(float(numpy.linalg.norm(documents[0])), 1.0, places=5)
        self.assertTrue(numpy.allclose(documents[0], self.raw("search_document: alpha beta"), atol=1e-5))
        self.assertTrue(
            numpy.allclose(embedder.query(self.model, "alpha beta"), self.raw("search_query: alpha beta"), atol=1e-5)
        )
        self.assertFalse(numpy.allclose(documents[0], self.raw("alpha beta"), atol=1e-3))

    def test_the_child_answers_job_lines_and_exits_when_its_input_ends(self):
        child = subprocess.Popen(
            [sys.executable, "-m", "session_recall.vector.embedder"],
            cwd=SRC,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            env=dict(os.environ, PYTHONPATH=str(harness._fastembed_dir())),
        )
        self.addCleanup(child.kill)
        child.stdin.write((json.dumps({"texts": ["alpha beta", "gamma"]}) + "\n").encode())
        child.stdin.flush()
        reply = json.loads(child.stdout.readline())
        rows = numpy.frombuffer(base64.b64decode(reply["vectors"]), dtype="float32").reshape(2, 768)
        self.assertTrue(numpy.allclose(rows, embedder.documents(self.model, ["alpha beta", "gamma"]), atol=1e-4))
        child.stdin.close()
        self.assertEqual(child.wait(timeout=30), 0)


if __name__ == "__main__":
    unittest.main()
