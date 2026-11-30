import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from harness import NOTICE, REPO, Env

EVENTS = ["SessionStart", "UserPromptSubmit", "PreToolUse", "Stop"]


def all_hooks(env):
    return [(event, nth) for event, cmds in env.hook_commands().items() for nth in range(len(cmds))]


class HarnessCase(unittest.TestCase):
    def setUp(self):
        self.env = Env()
        self.addCleanup(self.env.close)

    def assert_silent(self, result):
        self.assertEqual((result.returncode, result.stdout, result.stderr), (0, "", ""))

    def stub_python(self, body):
        py = self.env.venv_python
        py.unlink()
        py.write_text("#!/bin/sh\n" + body)
        py.chmod(py.stat().st_mode | stat.S_IXUSR)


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


class WrapperTest(HarnessCase):
    def setUp(self):
        super().setUp()
        self.env.mark_set_up()

    def test_runs_venv_python_with_e_s_and_passes_stdin_and_stdout(self):
        rec = self.env.data / "rec"
        self.stub_python(f'printf "%s\\n" "$@" > {rec}.args; cat > {rec}.in; echo out\n')
        self.pending()
        for event, nth in all_hooks(self.env):
            payload = {"k": event, "session_id": "cur"}
            out = self.env.run_hook(event, payload, nth=nth)
            self.assertEqual((out.returncode, out.stdout), (0, "out\n"))
            self.assertEqual(Path(f"{rec}.args").read_text().split("\n")[:2], ["-E", "-s"])
            self.assertEqual(json.loads(Path(f"{rec}.in").read_text()), payload)

    def pending(self):
        """A pending result and a running search, so the PreToolUse and sync Stop hooks start Python."""
        (self.env.data / "pending").mkdir()
        (self.env.data / "pending" / "cur.json").write_text("{}")

    def test_deleted_venv_gives_silent_exit_0(self):
        shutil.rmtree(self.env.data / "venv")
        for event, nth in all_hooks(self.env):
            self.assert_silent(self.env.run_hook(event, nth=nth))

    def test_crashing_python_gives_exit_0_and_log_not_stderr(self):
        self.stub_python("echo boom >&2; exit 3\n")
        for event, nth in all_hooks(self.env):
            self.assert_silent(self.env.run_hook(event, nth=nth))
        self.assertIn("boom", (self.env.data / "plugin.log").read_text())

    def test_real_venv_python_runs_the_hook_script_with_stdin(self):
        root = Path(self.env.data.parent) / "root"
        shutil.copytree(REPO / "scripts", root / "scripts")
        (root / "src" / "session_recall").mkdir(parents=True)
        marker = self.env.data / "marker"
        (root / "src" / "session_recall" / "hook.py").write_text(
            "import sys\nopen(%r, 'w').write(sys.argv[1] + sys.stdin.read())\n" % str(marker))
        self.pending()
        self.assert_silent(self.env.run_hook("Stop", {"session_id": "cur"}, nth=1, CLAUDE_PLUGIN_ROOT=str(root)))
        self.assertEqual(marker.read_text(), 'stop-sync{"session_id": "cur"}')
        self.assertEqual(json.loads((self.env.data / "setup.json").read_text())["finished"][:4], "2026")

    def test_unwritable_stdout_still_exits_0(self):
        self.stub_python("echo out\n")
        read_end, write_end = os.pipe()
        os.close(read_end)
        command = self.env.hook_commands()["SessionStart"][0][0]
        done = subprocess.run(["/bin/sh", "-c", command], stdout=write_end, stderr=subprocess.PIPE,
                              env=self.env.env())
        os.close(write_end)
        self.assertEqual((done.returncode, done.stderr), (0, b""))

    def test_missing_wrapper_gives_exit_0_and_no_stderr(self):
        self.assert_silent(self.env.run_hook("Stop", CLAUDE_PLUGIN_ROOT="/nonexistent/x/9.9.9"))


class BashAndRootTest(HarnessCase):
    def fake_bash(self, name_dir):
        stub = Path(name_dir) / "bash"
        stub.write_text("#!/bin/sh\necho stub-bash\n")
        stub.chmod(stub.stat().st_mode | stat.S_IXUSR)

    def test_bash_on_path_is_tried_first_and_missing_bash_falls_through(self):
        tools = Path(self.env.data.parent) / "tools"
        tools.mkdir()
        self.fake_bash(tools)
        out = self.env.run_hook("SessionStart", PATH=f"{tools}:/usr/bin:/bin")
        self.assertEqual(out.stdout.strip(), "stub-bash")
        out = self.env.run_hook("SessionStart", PATH="/nonexistent")
        self.assertIn(NOTICE, out.stdout)

    def test_removed_root_uses_highest_sibling_version(self):
        cache = Path(self.env.data.parent) / "cache"
        for name in ["1.2.3", "1.10.0", "0.9.9", "latest"]:
            (cache / name / "scripts").mkdir(parents=True)
            (cache / name / "scripts" / "hook.sh").write_text(f"echo ran-{name}\n")
        out = self.env.run_hook("SessionStart", CLAUDE_PLUGIN_ROOT=str(cache / "9.9.9"))
        self.assertEqual((out.returncode, out.stdout.strip()), (0, "ran-1.10.0"))


class FakeClaudeTest(HarnessCase):
    def test_fake_claude_is_first_on_path_records_calls_and_replays_canned_json(self):
        fake = self.env.fake_claude
        fake.can({"summaries": ["s1"]}, match="summarize")
        out = self.env.run_claude("-p", "--output-format", "json", stdin="please summarize")
        self.assertEqual(json.loads(out.stdout)["structured_output"], {"summaries": ["s1"]})
        self.assertEqual(fake.calls(), [{"args": ["-p", "--output-format", "json"],
                                         "stdin": "please summarize", "env": {}}])

    def test_stream_json_answers_each_stdin_line(self):
        self.env.fake_claude.can({"ids": [1]}, match="m1")
        self.env.fake_claude.can({"ids": [2]}, match="m2")
        out = self.env.run_claude("-p", "--input-format", "stream-json", "--output-format",
                                  "stream-json", "--verbose", stdin='{"x":"m1"}\n{"x":"m2"}\n')
        results = [json.loads(line)["structured_output"] for line in out.stdout.splitlines()]
        self.assertEqual(results, [{"ids": [1]}, {"ids": [2]}])

    def test_usage_limit_error_carries_reset_time(self):
        self.env.fake_claude.usage_limit(1767225600)
        out = self.env.run_claude("-p", stdin="q")
        self.assertNotEqual(out.returncode, 0)
        self.assertIn("1767225600", out.stdout)


class DataFolderAndBirthtimeTest(HarnessCase):
    def test_data_dir_follows_session_recall_data(self):
        from session_recall import paths
        os.environ["SESSION_RECALL_DATA"] = "/x/y"
        self.addCleanup(os.environ.pop, "SESSION_RECALL_DATA", None)
        self.assertEqual(paths.data_dir(), Path("/x/y"))
        os.environ.pop("SESSION_RECALL_DATA")
        self.assertEqual(paths.data_dir(), Path.home() / ".claude" / "session-recall")

    def test_birth_time_unavailable_with_test_switch(self):
        from session_recall import birthtime
        f = Path(self.env.data.parent) / "f.jsonl"
        f.write_text("{}")
        if sys.platform in ("darwin", "win32"):
            self.assertIsInstance(birthtime.birth_time(f), float)
        os.environ["SESSION_RECALL_TEST_NO_BIRTHTIME"] = "1"
        self.addCleanup(os.environ.pop, "SESSION_RECALL_TEST_NO_BIRTHTIME", None)
        self.assertIsNone(birthtime.birth_time(f))


if __name__ == "__main__":
    unittest.main()
