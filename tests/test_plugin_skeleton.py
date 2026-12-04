import json
import os
import sys
import unittest
from pathlib import Path

from harness import NOTICE, REPO
from plugin_case import EVENTS, HarnessCase, all_hooks


class ManifestTest(HarnessCase):
    def test_manifest_names_skill_and_hooks_and_all_hooks_registered(self):
        manifest = json.loads((REPO / ".claude-plugin" / "plugin.json").read_text())
        self.assertEqual(manifest["hooks"], "./hooks/hooks.json")
        skill = (REPO / manifest["skills"] / "session-recall" / "SKILL.md").read_text()
        self.assertIn("name: session-recall", skill)
        commands = self.env.hook_commands()
        self.assertEqual(sorted(commands), sorted(EVENTS))
        self.assertEqual(sorted(a for _, a in commands["Stop"]), [False, True])


class SetupGateTest(HarnessCase):
    def test_before_setup_session_start_adds_notice_and_skill_prints_it(self):
        out = self.env.run_hook("SessionStart")
        self.assertEqual(out.returncode, 0)
        self.assertIn(NOTICE, out.stdout)
        self.assertEqual(self.env.run_skill().stdout.strip(), NOTICE)

    def test_before_setup_other_hooks_are_silent(self):
        for event, nth in all_hooks(self.env):
            if event != "SessionStart":
                self.assert_silent(self.env.run_hook(event, nth=nth))

    def test_default_data_folder_is_under_home_claude(self):
        folder = self.env.home / ".claude" / "session-recall"
        folder.mkdir(parents=True)
        (folder / "setup.json").write_text("{}")
        out = self.env.run_hook("SessionStart", SESSION_RECALL_DATA=None)
        self.assertNotIn(NOTICE, out.stdout)


class HeadlessTest(HarnessCase):
    def test_every_hook_is_silent_in_sdk_runs_before_and_after_setup(self):
        self.env.entrypoint = "sdk-cli"
        for _ in range(2):
            for event, nth in all_hooks(self.env):
                self.assert_silent(self.env.run_hook(event, nth=nth))
            self.env.mark_set_up()


class FakeClaudeTest(HarnessCase):
    def test_fake_claude_is_first_on_path_records_calls_and_replays_canned_json(self):
        fake = self.env.fake_claude
        fake.can({"summaries": ["s1"]}, match="summarize")
        out = self.env.run_claude("-p", "--output-format", "json", stdin="please summarize")
        self.assertEqual(json.loads(out.stdout)["structured_output"], {"summaries": ["s1"]})
        self.assertEqual(
            fake.calls(), [{"args": ["-p", "--output-format", "json"], "stdin": "please summarize", "env": {}}]
        )

    def test_stream_json_answers_each_stdin_line(self):
        self.env.fake_claude.can({"ids": [1]}, match="m1")
        self.env.fake_claude.can({"ids": [2]}, match="m2")
        out = self.env.run_claude(
            "-p",
            "--input-format",
            "stream-json",
            "--output-format",
            "stream-json",
            "--verbose",
            stdin='{"x":"m1"}\n{"x":"m2"}\n',
        )
        results = [json.loads(line)["structured_output"] for line in out.stdout.splitlines()]
        self.assertEqual(results, [{"ids": [1]}, {"ids": [2]}])

    def test_usage_limit_error_carries_reset_time(self):
        self.env.fake_claude.usage_limit(1767225600)
        out = self.env.run_claude("-p", stdin="q")
        self.assertNotEqual(out.returncode, 0)
        self.assertIn("1767225600", out.stdout)


class DataFolderAndBirthtimeTest(HarnessCase):
    def test_data_dir_follows_session_recall_data(self):
        from session_recall.core import paths

        os.environ["SESSION_RECALL_DATA"] = "/x/y"
        self.addCleanup(os.environ.pop, "SESSION_RECALL_DATA", None)
        self.assertEqual(paths.data_dir(), Path("/x/y"))
        os.environ.pop("SESSION_RECALL_DATA")
        self.assertEqual(paths.data_dir(), Path.home() / ".claude" / "session-recall")

    def test_birth_time_unavailable_with_test_switch(self):
        from session_recall.core import birthtime

        f = Path(self.env.data.parent) / "f.jsonl"
        f.write_text("{}")
        if sys.platform in ("darwin", "win32"):
            self.assertIsInstance(birthtime.birth_time(f), float)
        os.environ["SESSION_RECALL_TEST_NO_BIRTHTIME"] = "1"
        self.addCleanup(os.environ.pop, "SESSION_RECALL_TEST_NO_BIRTHTIME", None)
        self.assertIsNone(birthtime.birth_time(f))


if __name__ == "__main__":
    unittest.main()
