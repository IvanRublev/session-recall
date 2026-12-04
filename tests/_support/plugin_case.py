"""The fixture of the plugin skeleton tests: a fresh harness environment and the hooks it registers."""

import stat
import unittest

from harness import Env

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
