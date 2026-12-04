"""The daemon's recall request: a new prompt supersedes the older search and never waits for the embedder."""

import os
import threading
import time
import unittest
from unittest import mock

import harness
from test_daemon import wait_for
from test_interactive import ASK, InteractiveCase
from test_vector_daemon import FAKE
from test_vector_pool import Recording, rows
from test_wanted import NODES, picks

harness.use_tantivy()
harness.use_fastembed()

from session_recall.runtime import daemon  # noqa: E402
from session_recall.vector import embedder  # noqa: E402


class SupersedeTest(InteractiveCase):
    def test_a_new_prompt_kills_the_older_search_and_only_its_own_result_is_written(self):
        self.fake.can(picks("s0n0"), match=NODES)
        self.fake.fail("hang", times=1)
        self.start(**FAKE)
        self.old_session()
        self.prompt(ASK + " first")
        old = wait_for(lambda: self.fake.calls())[0]["pid"]
        self.prompt(ASK + " second")
        wait_for(lambda: self.pending().exists())
        self.settle()
        self.assertEqual(self.result()["question"], ASK + " second")
        self.assertEqual([p.name for p in (self.env.data / "pending").glob("*.running")], [])
        with self.assertRaises(OSError):
            os.kill(old, 0)

    def test_an_explicit_request_neither_kills_nor_is_killed_by_an_interactive_search(self):
        self.fake.can(picks("s0n0"), match=NODES)
        self.fake.fail("hang", times=1)
        self.start(**FAKE)
        self.old_session()
        self.prompt()
        pid = wait_for(lambda: self.fake.calls())[0]["pid"]
        self.assertIn("historical context", self.recall("quartz"))
        os.kill(pid, 0)  # the interactive search's process still lives
        self.assertTrue(self.running().exists())

    def test_a_search_waiting_for_a_usage_limit_is_superseded_and_leaves_one_running_file(self):
        self.fake.can(picks("s0n0"), match=NODES)
        self.fake.usage_limit(int(time.time()) + 5)
        self.start(**FAKE)
        self.old_session()
        self.prompt(ASK + " first")
        wait_for(lambda: self.running().exists() and self.fake.calls())
        self.prompt(ASK + " second")
        wait_for(lambda: len(self.fake.calls()) >= 2)
        self.assertEqual([p.name for p in (self.env.data / "pending").glob("*.running")], ["cur.running"])
        (self.fake.state / "usage_limit").unlink()  # the limit resets
        wait_for(lambda: self.pending().exists(), 40)
        self.assertEqual(self.result()["question"], ASK + " second")
        self.settle()
        self.assertEqual(len(self.asked()), 1)  # the first search never got an answer


class EmbedderBusyTest(unittest.TestCase):
    def test_the_recall_request_returns_at_once_while_the_embedder_is_busy(self):
        env = harness.Env()
        self.addCleanup(env.close)
        env.mark_set_up(embed=True)
        patch = mock.patch.dict(os.environ, env.env())
        patch.start()
        self.addCleanup(patch.stop)
        d = daemon.Daemon()
        d.pool = Recording(d.store)
        self.addCleanup(d.pool.close)
        d.pool.gate = threading.Event()
        self.addCleanup(d.pool.gate.set)
        d.pool.add(embedder.Job("busy", 0, *rows("busy", 3)), front=False)
        self.assertTrue(d.pool.started.wait(10))
        started = time.monotonic()
        self.assertEqual(d.recall("cur", ASK, "p1"), {"ok": True})
        self.assertLess(time.monotonic() - started, 0.5)
        wait_for(lambda: not (env.data / "pending" / "cur.running").exists())


if __name__ == "__main__":
    unittest.main()
