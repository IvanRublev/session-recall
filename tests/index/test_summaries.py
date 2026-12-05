"""Haiku summaries through the daemon: the runner's flags, the failure kinds, the wait after a turn and the batching (ticket 07)."""

import json
import time
import unittest
from datetime import datetime, timedelta, timezone

from index_case import user
from summaries_fixtures import OLD, WAIT, SummaryCase, answer
from test_daemon import wait_for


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
            "sessions indexed: 1, with vectors: 0, summarized: 1\nindex queue: empty\nindexing: on\ninteractive recall: on",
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
            user("s1-u2", "gamma prompt", later.strftime("%Y-%m-%dT%H:%M:%S.%fZ"))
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
            "sessions indexed: 1, with vectors: 0, summarized: 0\nindex queue: empty\nindexing: on\ninteractive recall: on",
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


if __name__ == "__main__":
    unittest.main()
