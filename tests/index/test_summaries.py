"""Haiku summaries through the daemon: the runner's flags, the failure kinds, the wait after a turn and the batching (ticket 07)."""

import json
import shutil
import time
import unittest
from datetime import datetime, timedelta, timezone

import test_mirror_index as base
from harness import Env
from test_daemon import DaemonCase, wait_for

WAIT = 1.2  # summary_wait_minutes 0.02
OLD = "2025-12-01T10:%02d:00.000Z"  # before setup finished (2026-01-01)
NO_CLAUDE = {"PATH": "/usr/bin:/bin"}


def answer(*ids, session="the session summary"):
    return {"node_summaries": {"n%d" % k: "summary of node %d" % k for k in ids}, "session_summary": session}


class SummaryCase(DaemonCase):
    def setUp(self):
        self.env = Env()
        self.addCleanup(self.env.close)
        self.env.mark_set_up(tantivy=True)
        self.env.data.mkdir(exist_ok=True)
        self.configure()

    def configure(self, **values):
        config = {"summary_wait_minutes": WAIT / 60, "haiku_timeout_s": 1, "haiku_retry_minutes": 0.02}
        config.update(values)
        (self.env.data / "config.json").write_text(json.dumps(config))

    def talk(self, prompts, stamp=base.at, sid="s1"):
        records = []
        for i, text in enumerate(prompts):
            records += [
                base.user("%s-u%d" % (sid, i), text, stamp(i * 2)),
                base.reply("answer to " + text, stamp(i * 2 + 1)),
            ]
        return records

    def stop(self, sid="s1", **extra):
        out = self.env.run_hook("Stop", {"session_id": sid}, nth=0, **extra)
        self.assertEqual((out.returncode, out.stdout), (0, ""))

    def tree(self, sid="s1"):
        return json.loads((self.env.data / "sessions" / sid / "tree.json").read_text())

    def meta(self, sid="s1"):
        return json.loads((self.env.data / "sessions" / sid / "meta.json").read_text())

    def summarized(self, sid="s1"):
        try:
            return self.meta(sid)["summarized"]
        except OSError:
            return False

    def status(self, **extra):
        return self.env.run_skill("status", **extra).stdout

    def notice(self, **extra):
        out = self.env.run_hook("SessionStart", {}, **extra)
        self.assertEqual(out.returncode, 0)
        return out.stdout

    def stdin(self, call):
        return json.loads(call["stdin"])

    def two_prompts(self, **start):
        self.write("s1", self.talk(["alpha prompt", "beta prompt"]))
        self.start(**start)
        self.stop(**start)


class RunnerTest(SummaryCase):
    def test_every_call_has_the_exact_flags_stdin_input_and_no_claude_code_session_variables(self):
        self.env.fake_claude.can(answer(1, 2))
        session_vars = {"CLAUDECODE": "1", "CLAUDE_CODE_SESSION_ID": "outer"}
        self.two_prompts(**session_vars)
        wait_for(lambda: self.summarized())
        [call] = self.env.fake_claude.calls()
        args = call["args"]
        self.assertEqual(
            args[:9],
            [
                "-p",
                "--no-session-persistence",
                "--model",
                "haiku",
                "--safe-mode",
                "--effort",
                "medium",
                "--system-prompt",
                args[8],
            ],
        )
        self.assertTrue(args[8])
        self.assertEqual(args[9:12], ["--tools", "", "--json-schema"])
        self.assertIn("node_summaries", json.loads(args[12]).get("properties", {}))
        self.assertEqual(args[13:], ["--output-format", "json"])
        self.assertEqual(call["env"], {})
        sent = self.stdin(call)
        self.assertEqual([n["id"] for n in sent["nodes"]], ["n1", "n2"])
        self.assertEqual(sent["nodes"][0]["prompt"], "alpha prompt")
        self.assertEqual(sent["nodes"][0]["replies"], ["answer to alpha prompt"])

    def test_the_structured_output_goes_into_the_tree_and_then_meta_sets_summarized(self):
        self.env.fake_claude.can(answer(1, 2, session="what the session did"))
        self.two_prompts()
        wait_for(lambda: self.summarized())
        tree = self.tree()
        self.assertEqual([n["summary"] for n in tree["structure"]], ["summary of node 1", "summary of node 2"])
        self.assertEqual(tree["session_summary"], "what the session did")
        self.assertEqual(
            self.status().strip(),
            "sessions indexed: 1, with vectors: 0, summarized: 1\nindexing: on\ninteractive recall: on",
        )


class WaitTest(SummaryCase):
    def test_nothing_runs_before_the_wait_after_the_last_stop_has_passed(self):
        self.env.fake_claude.can(answer(1, 2))
        started = time.time()
        self.two_prompts()
        self.assertEqual(self.env.fake_claude.calls(), [])
        wait_for(lambda: self.env.fake_claude.calls())
        self.assertGreaterEqual(time.time() - started, WAIT)

    def test_a_new_prompt_after_the_stop_starts_no_call_until_the_next_stop_ends_its_turn(self):
        self.env.fake_claude.can(answer(1, 2, 3))
        self.two_prompts()
        later = datetime.now(timezone.utc) + timedelta(seconds=0.5)
        records = self.talk(["alpha prompt", "beta prompt"]) + [
            base.user("s1-u2", "gamma prompt", later.strftime("%Y-%m-%dT%H:%M:%S.%fZ"))
        ]
        self.write("s1", records)
        time.sleep(WAIT * 2.5)
        self.assertEqual(self.env.fake_claude.calls(), [])
        self.stop()
        wait_for(lambda: self.summarized())
        [call] = self.env.fake_claude.calls()
        self.assertEqual([n["id"] for n in self.stdin(call)["nodes"]], ["n1", "n2", "n3"])

    def test_a_session_with_no_typed_prompt_after_setup_is_not_summarized(self):
        self.env.fake_claude.can(answer(1, 2))
        self.write("s1", self.talk(["old one", "old two"], stamp=lambda m: OLD % m))
        self.start()
        self.stop()
        wait_for(lambda: self.indexed("s1"))
        time.sleep(WAIT * 2.5)
        self.assertEqual(self.env.fake_claude.calls(), [])
        self.assertEqual(
            self.status().strip(),
            "sessions indexed: 1, with vectors: 0, summarized: 0\nindexing: on\ninteractive recall: on",
        )

    def test_later_turns_summarize_only_the_new_nodes_and_rewrite_the_session_summary_from_the_earlier_one(self):
        self.env.fake_claude.can(answer(1, 2, session="first version"), match='"previous_session_summary": ""')
        self.env.fake_claude.can(answer(3, session="second version"), match='"id": "n3"')
        self.two_prompts()
        wait_for(lambda: self.summarized())
        self.write("s1", self.talk(["alpha prompt", "beta prompt", "gamma prompt"]))
        self.stop()
        wait_for(lambda: self.tree().get("session_summary") == "second version")
        second = self.env.fake_claude.calls()[1]
        self.assertEqual([n["id"] for n in self.stdin(second)["nodes"]], ["n3"])
        self.assertEqual(self.stdin(second)["previous_session_summary"], "first version")
        self.assertEqual(
            [n["summary"] for n in self.tree()["structure"]],
            ["summary of node 1", "summary of node 2", "summary of node 3"],
        )


class SplitTest(SummaryCase):
    def test_a_session_over_summary_split_tokens_is_summarized_in_several_calls_chained_by_the_session_summary(self):
        self.configure(summary_split_tokens=100)
        self.env.fake_claude.can(answer(1, session="after one"), match='"id": "n1"')
        self.env.fake_claude.can(answer(2, session="after two"), match='"id": "n2"')
        self.env.fake_claude.can(answer(3, session="after three"), match='"id": "n3"')
        self.write("s1", self.talk(["%s prompt %d" % ("x" * 300, k) for k in range(3)]))
        self.start()
        self.stop()
        wait_for(lambda: self.summarized())
        calls = self.env.fake_claude.calls()
        self.assertEqual([[n["id"] for n in self.stdin(c)["nodes"]] for c in calls], [["n1"], ["n2"], ["n3"]])
        self.assertEqual([self.stdin(c)["previous_session_summary"] for c in calls], ["", "after one", "after two"])
        self.assertEqual(self.tree()["session_summary"], "after three")
        self.assertEqual(len([n for n in self.tree()["structure"] if "summary" in n]), 3)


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
