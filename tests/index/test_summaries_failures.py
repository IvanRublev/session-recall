"""Haiku summaries through the daemon: the failure kinds, the pause and the single retry (ticket 07)."""

import shutil
import time
import unittest

from summaries_fixtures import NO_CLAUDE, WAIT, SummaryCase, answer
from test_daemon import wait_for


class FailureTest(SummaryCase):
    def test_a_usage_limit_pauses_all_haiku_work_until_the_reset_time_in_the_error(self):
        reset = int(time.time()) + 6
        self.env.fake_claude.usage_limit(reset)
        self.two_prompts()
        wait_for(lambda: self.env.fake_claude.calls())
        wait_for(lambda: "usage limit" in self.status())
        time.sleep(1.5)
        self.assertEqual(len(self.env.fake_claude.calls()), 1)
        self.assertFalse(self.summarized())
        self.assertEqual(self.notice(), "")
        (self.env.fake_claude.state / "usage_limit").unlink()
        self.env.fake_claude.can(answer(1, 2))
        wait_for(lambda: self.summarized())
        self.assertGreaterEqual(time.time(), reset)
        self.assertNotIn("usage limit", self.status())

    def test_an_expired_login_pauses_haiku_work_shows_in_status_and_session_start_and_ends_with_the_next_good_call(
        self,
    ):
        self.env.fake_claude.fail("login")
        self.env.fake_claude.can(answer(1, 2))
        self.two_prompts()
        wait_for(lambda: "claude login expired: run claude /login" in self.status())
        self.assertEqual(self.notice().count("\n"), 1)
        self.assertIn("claude /login", self.notice())
        self.env.fake_claude.recover()
        wait_for(lambda: self.summarized())
        self.assertNotIn("login", self.status())
        self.assertEqual(self.notice(), "")

    def test_a_missing_claude_cli_pauses_haiku_work_and_shows_in_status_and_session_start(self):
        if shutil.which("claude", path=NO_CLAUDE["PATH"]):
            self.skipTest("a claude binary sits in /usr/bin or /bin")
        self.two_prompts(**NO_CLAUDE)
        wait_for(lambda: "claude CLI not found" in self.status(**NO_CLAUDE))
        self.assertEqual(self.env.fake_claude.calls(), [])
        self.assertEqual(self.notice(**NO_CLAUDE).count("\n"), 1)
        self.assertIn("claude CLI not found", self.notice(**NO_CLAUDE))

    def test_a_call_that_hangs_is_killed_at_haiku_timeout_s_and_retried_once_then_the_session_is_failed(self):
        self.env.fake_claude.fail("hang")
        self.two_prompts()
        wait_for(lambda: "summary failed: 1" in self.status())
        time.sleep(WAIT)
        self.assertEqual(len(self.env.fake_claude.calls()), 2)
        self.assertFalse(self.summarized())

    def test_a_call_that_hangs_once_is_retried_and_the_retry_succeeds(self):
        self.env.fake_claude.fail("hang", times=1)
        self.env.fake_claude.can(answer(1, 2))
        self.two_prompts()
        wait_for(lambda: self.summarized())
        self.assertEqual(len(self.env.fake_claude.calls()), 2)
        self.assertNotIn("failed", self.status())

    def test_malformed_output_is_retried_once_then_the_session_is_failed(self):
        self.env.fake_claude.fail("malformed")
        self.two_prompts()
        wait_for(lambda: "summary failed: 1" in self.status())
        time.sleep(WAIT)
        self.assertEqual(len(self.env.fake_claude.calls()), 2)

    def test_malformed_output_once_is_retried_and_the_retry_succeeds(self):
        self.env.fake_claude.fail("malformed", times=1)
        self.env.fake_claude.can(answer(1, 2))
        self.two_prompts()
        wait_for(lambda: self.summarized())
        self.assertEqual(len(self.env.fake_claude.calls()), 2)

    def test_unknown_or_missing_node_ids_are_retried_once_then_the_session_is_failed(self):
        for ids, session in (({"n1": "a", "zz": "b", "n2": "c"}, "s1"), ({"n1": "a"}, "s2")):
            self.env.fake_claude.rules = []
            self.env.fake_claude.can({"node_summaries": ids, "session_summary": "x"})
            before = len(self.env.fake_claude.calls())
            self.write(session, self.talk(["alpha prompt " + session, "beta prompt"], sid=session))
            self.start()
            self.stop(session)
            wait_for(lambda: len(self.env.fake_claude.calls()) == before + 2)  # noqa: B023 (runs within this iteration)
            wait_for(lambda: self.meta(session).get("summary_failed"))  # noqa: B023
            self.assertFalse(self.summarized(session))
            self.assertEqual([n for n in self.tree(session)["structure"] if "summary" in n], [])


if __name__ == "__main__":
    unittest.main()
