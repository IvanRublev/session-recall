"""The explicit Haiku pipeline through the skill, the daemon and the fake `claude` (ticket 08)."""

import json
import re
import subprocess
import unittest

import test_mirror_index as base
from explicit_case import NODES, SESSIONS, ExplicitCase, picks
from harness import REPO


class ProcessTest(ExplicitCase):
    def test_two_levels_go_to_one_process_with_the_pinned_flags_and_one_stdin_line_each(self):
        self.crowd(5)
        self.fake.can(picks("s0", "s1"), match=SESSIONS)
        self.fake.can(picks("s0n0"), match=NODES)
        out = self.run_search("quartz", CLAUDE_CODE_SESSION_ID="outer", CLAUDECODE="1")
        calls = [c for c in self.fake.calls() if c["stdin"]]
        self.assertEqual(len(calls), 2)
        self.assertEqual(calls[0]["pid"], calls[1]["pid"])
        args = calls[0]["args"]
        self.assertEqual(
            args[:7], ["-p", "--no-session-persistence", "--model", "haiku", "--safe-mode", "--effort", "medium"]
        )
        self.assertEqual(args[7], "--system-prompt")
        self.assertEqual(args[9:11], ["--tools", ""])
        schema = json.loads(args[12])
        self.assertEqual(sorted(schema["properties"]), ["needs_past", "picks"])
        self.assertEqual(args[11], "--json-schema")
        self.assertEqual(args[13:], ["--input-format", "stream-json", "--output-format", "stream-json", "--verbose"])
        self.assertEqual(calls[0]["env"], {})
        first = json.loads(calls[0]["stdin"])
        self.assertEqual((first["type"], first["message"]["role"]), ("user", "user"))
        one, two = self.bodies()
        self.assertEqual(one["question"], "quartz")
        self.assertEqual([i["id"] for i in one["items"]], ["s0", "s1", "s2", "s3", "s4"])
        self.assertEqual(sorted(one["items"][0]), ["date", "id", "project", "prompts", "summary"])
        self.assertEqual(one["items"][0]["prompts"], 2)
        self.assertEqual({i["id"] for i in two["items"]}, {"s0n0", "s0n1", "s1n0", "s1n1"})
        self.assertIn("historical context", out)

    def test_the_output_has_the_historical_header_newest_first_pointers_and_progress_on_stderr(self):
        self.crowd(5)
        self.fake.can(picks("s4", "s0", "s2"), match=SESSIONS)
        self.fake.can(picks("s4n0", "s0n0", "s2n0"), match=NODES)
        done = self.env.run_skill("quartz", "widget", **base.TZ)
        out = done.stdout.split("\n\n", 1)[1]
        lines = out.splitlines()
        self.assertEqual(lines[0], 'session-recall: historical context from past sessions, for "quartz widget"')
        self.assertRegex(
            lines[1],
            r"^Now: \d{4}-\d\d-\d\d \d\d:\d\d[+-]\d{4}\. These are records of earlier conversations, newest first",
        )
        self.assertEqual(re.findall(r"^\d\. .* · (-p\d) ·", out, re.M), ["-p0", "-p2", "-p4"])
        self.assertIn("asking Haiku about 5 sessions", done.stderr)
        self.assertIn("asking Haiku about the prompts of 3 sessions", done.stderr)

    def test_a_dash_reads_the_question_from_stdin_so_shell_characters_in_it_stay_text(self):
        self.crowd(3)
        self.fake.can(picks("s1n0"), match=NODES)
        question = "what's the quartz widget (config)?# *"
        done = subprocess.run(
            ["bash", str(REPO / "scripts" / "skill.sh"), "-"],
            input=question + "\n",
            capture_output=True,
            text=True,
            env=self.env.env(**base.TZ),
        )
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn('for "%s"' % question, done.stdout)

    def test_three_or_fewer_candidates_get_one_message_of_prompt_nodes(self):
        self.crowd(3)
        self.fake.can(picks("s1n0"), match=NODES)
        out = self.run_search("quartz")
        [body] = self.bodies()
        self.assertEqual(len(body["items"]), 6)
        self.assertEqual(body["items"][2]["id"], "s1n0")
        self.assertIn("quartz widget 1 notes", out.split("historical context")[1])

    def test_the_current_session_is_never_a_candidate_and_a_subagent_sees_the_same(self):
        self.crowd(5)
        self.fake.can(picks("s0"), match=SESSIONS)
        self.fake.can(picks("s0n0"), match=NODES)
        out = self.run_search("quartz", CLAUDE_CODE_SESSION_ID="c0")
        self.assertNotIn("[c0]", out)
        self.assertNotIn("quartz widget 0 notes", json.dumps(self.bodies()))
        self.assertEqual([i["id"] for i in self.bodies()[0]["items"]], ["s0", "s1", "s2", "s3"])

    def test_several_requests_at_once_each_get_their_own_process_and_none_ends_another(self):
        self.crowd(5)
        self.fake.can(picks("s0"), match=SESSIONS)
        self.fake.can(picks("s0n0"), match=NODES)
        procs = [
            subprocess.Popen(
                ["bash", str(REPO / "scripts" / "skill.sh"), "quartz"],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                env=self.env.env(**base.TZ),
            )
            for _ in range(3)
        ]
        outs = [p.communicate(timeout=60)[0] for p in procs]
        self.assertEqual([p.returncode for p in procs], [0, 0, 0])
        self.assertTrue(all("historical context" in o for o in outs), outs)
        self.assertEqual(len({c["pid"] for c in self.fake.calls()}), 3)


class SkillTest(unittest.TestCase):
    def test_the_skill_runs_the_command_under_the_longest_bash_timeout(self):
        skill = (REPO / "skills" / "session-recall" / "SKILL.md").read_text()
        self.assertIn("`timeout` parameter set to 600000", skill)
        from session_recall.core import config

        self.assertLess(config.DEFAULTS["explicit_timeout_s"], 600)
        self.assertEqual(config.DEFAULTS["explicit_candidates"], 30)


if __name__ == "__main__":
    unittest.main()
