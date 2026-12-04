"""The hooks step of setup: what it writes into settings.json and what it leaves alone (ticket 15)."""

import json
import os
import tempfile
import unittest
from pathlib import Path

import harness
from harness import REPO
from hook_entries import MARKER, PLUGIN_ROOT, entries, plugin_hooks

harness.use_tantivy()

from session_recall.install import setup  # noqa: E402
from session_recall.install.settings import _quoted  # noqa: E402


class HooksStepTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="session-recall-hooks-")
        self.addCleanup(tmp.cleanup)
        os.environ["CLAUDE_CONFIG_DIR"] = tmp.name
        self.addCleanup(os.environ.pop, "CLAUDE_CONFIG_DIR")
        os.environ.pop("CLAUDE_PLUGIN_ROOT", None)
        self.path = Path(tmp.name) / "settings.json"
        self.lines = []

    def run_step(self, settings=None):
        if settings is not None:
            self.path.write_text(settings if isinstance(settings, str) else json.dumps(settings))
        self.lines = []
        ok = setup.hooks(self.lines.append)
        return ok, json.loads(self.path.read_text())

    def test_every_hook_of_hooks_json_is_written_with_the_wrappers_pointing_at_the_skill_folder_and_a_marker(self):
        ok, saved = self.run_step({"theme": "dark"})
        self.assertTrue(ok)
        want = [
            (event, dict(h, command=h["command"].replace(PLUGIN_ROOT, '"%s"' % REPO) + " " + MARKER))
            for event, groups in plugin_hooks().items()
            for g in groups
            for h in g["hooks"]
        ]
        self.assertEqual(len(want), 5)
        self.assertEqual(entries(saved), want)
        self.assertEqual(saved["theme"], "dark")
        for event, hook in want:
            self.assertIn("Hooks: adding %s: %s" % (event, hook["command"]), self.lines)
        self.assertEqual(len(self.lines), 5)

    def test_a_second_run_leaves_exactly_one_copy_of_each_entry(self):
        _, first = self.run_step({})
        _, second = self.run_step()
        self.assertEqual(second, first)
        self.assertEqual(sum(MARKER in h["command"] for _, h in entries(second)), 5)

    def test_the_users_own_hooks_and_other_keys_stay_where_they_are(self):
        mine = {"matcher": "Bash", "hooks": [{"type": "command", "command": "echo mine"}], "extra": 1}
        mixed = {
            "hooks": [{"type": "command", "command": "echo also mine"}, {"type": "command", "command": "old " + MARKER}]
        }
        start = {
            "model": "opus",
            "env": {"A": "1"},
            "hooks": {"PreToolUse": [mine], "Stop": [mixed], "Notification": [mine]},
        }
        self.run_step(start)
        _, saved = self.run_step()
        self.assertEqual({k: v for k, v in saved.items() if k != "hooks"}, {"model": "opus", "env": {"A": "1"}})
        self.assertEqual(saved["hooks"]["Notification"], [mine])
        self.assertEqual(saved["hooks"]["PreToolUse"][0], mine)
        self.assertEqual(saved["hooks"]["Stop"][0], {"hooks": [{"type": "command", "command": "echo also mine"}]})
        theirs = [h["command"] for _, h in entries(saved) if MARKER not in h["command"]]
        self.assertEqual(theirs, ["echo mine", "echo also mine", "echo mine"])
        self.assertEqual(sum(MARKER in h["command"] for _, h in entries(saved)), 5)
        self.assertNotIn("old " + MARKER, [h["command"] for _, h in entries(saved)])

    def test_a_plugin_install_adds_none(self):
        os.environ["CLAUDE_PLUGIN_ROOT"] = str(REPO)
        self.addCleanup(os.environ.pop, "CLAUDE_PLUGIN_ROOT")
        self.path.write_text('{"theme": "dark"}')
        ok, saved = self.run_step()
        self.assertEqual((ok, saved), (True, {"theme": "dark"}))
        self.assertEqual(len(self.lines), 1)

    def test_unreadable_settings_are_left_alone(self):
        for bad in ("{not json", "[]", '{"hooks": []}', '{"hooks": {"Stop": {}}}'):
            self.path.write_text(bad)
            self.assertFalse(setup.hooks(self.lines.append), bad)
            self.assertEqual(self.path.read_text(), bad)

    def test_a_root_with_shell_characters_stays_inside_its_quotes(self):
        self.assertEqual(_quoted('/a b/"c"/$d/`e`/f\\g'), '/a b/\\"c\\"/\\$d/\\`e\\`/f\\\\g')


if __name__ == "__main__":
    unittest.main()
