"""A failed or unanswered Haiku question ends the explicit search with the top 10 and the reason (ticket 08)."""

import re
import subprocess
import time
import unittest

import test_mirror_index as base
from explicit_case import NO_CLAUDE, NODES, SESSIONS, ExplicitCase, picks
from harness import REPO
from test_daemon import wait_for


class FailureTest(ExplicitCase):
    def setUp(self):
        super().setUp()
        self.crowd(5)
        self.fake.can(picks("s0"), match=SESSIONS)
        self.fake.can(picks("s0n0"), match=NODES)

    def top_10(self, out):
        self.assertEqual(len([ln for ln in out.splitlines() if re.search(r"\[c\d\]$", ln)]), 5)

    def test_an_expired_login_prints_the_top_10_then_the_fix(self):
        self.fake.fail("login")
        out = self.run_search("quartz")
        self.top_10(out)
        self.assertIn("claude login expired: run claude /login", out.splitlines()[-1])

    def test_no_claude_cli_prints_the_top_10_then_not_found(self):
        self.env.stop_daemon()
        wait_for(lambda: self.ask() is None)
        out = self.run_search("quartz", **NO_CLAUDE)
        self.top_10(out)
        self.assertIn("claude CLI not found", out.splitlines()[-1])

    def test_a_hang_or_malformed_output_is_retried_once_then_kills_the_search_and_prints_the_failure(self):
        self.configure(haiku_timeout_s=1)
        self.fake.fail("hang")
        out = self.run_search("quartz")
        self.top_10(out)
        self.assertIn("timed out", out.splitlines()[-1])
        self.assertEqual(len(self.fake.calls()), 2)
        self.fake.recover()
        self.fake.fail("malformed")
        out = self.run_search("quartz")
        self.assertIn("malformed", out.splitlines()[-1])
        self.assertNotIn("historical context", out)

    def test_one_malformed_start_is_recovered_by_the_retry(self):
        self.fake.fail("malformed", times=1)
        out = self.run_search("quartz")
        self.assertIn("historical context", out)

    def test_a_usage_limit_prints_the_top_10_at_once_then_waits_for_the_reset_and_prints_the_pointers(self):
        reset = int(time.time()) + 5
        self.fake.usage_limit(reset)
        proc = subprocess.Popen(
            ["bash", str(REPO / "scripts" / "skill.sh"), "quartz"],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            env=self.env.env(**base.TZ),
        )
        self.addCleanup(proc.kill)
        header = [proc.stdout.readline() for _ in range(5)]
        self.assertTrue(all(re.search(r"\[c\d\]$", ln.strip()) for ln in header), header)
        self.assertLess(time.time(), reset)
        self.assertIsNone(proc.poll())
        wait_for(lambda: self.fake.calls())
        time.sleep(max(0, reset + 0.5 - time.time()))
        (self.fake.state / "usage_limit").unlink()
        rest = proc.communicate(timeout=60)[0]
        self.assertIn("historical context", rest)
        self.assertGreaterEqual(time.time(), reset)


if __name__ == "__main__":
    unittest.main()
