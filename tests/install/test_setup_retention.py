"""Setup, step 3: cleanupPeriodDays is raised to at least 9999 in the user settings."""

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import harness

harness.use_tantivy()

from session_recall.install import setup  # noqa: E402


class RetentionTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="session-recall-retention-")
        self.addCleanup(tmp.cleanup)
        os.environ["CLAUDE_CONFIG_DIR"] = tmp.name
        self.addCleanup(os.environ.pop, "CLAUDE_CONFIG_DIR")
        self.path = Path(tmp.name) / "settings.json"
        self.lines = []

    def run_step(self, settings=None):
        if settings is not None:
            self.path.write_text(settings if isinstance(settings, str) else json.dumps(settings))
        result = setup.retention(self.lines.append)
        try:
            return result, json.loads(self.path.read_text())
        except ValueError:
            return result, None

    def test_lower_value_is_raised_and_old_and_new_are_printed(self):
        ok, saved = self.run_step({"cleanupPeriodDays": 30, "model": "opus", "hooks": {"Stop": []}})
        self.assertTrue(ok)
        self.assertEqual(saved, {"cleanupPeriodDays": 9999, "model": "opus", "hooks": {"Stop": []}})
        self.assertIn("cleanupPeriodDays: 30 -> 9999", "\n".join(self.lines))

    def test_a_larger_value_stays(self):
        ok, saved = self.run_step({"cleanupPeriodDays": 99999, "other": 1})
        self.assertEqual(saved, {"cleanupPeriodDays": 99999, "other": 1})
        self.assertIn("cleanupPeriodDays: 99999 -> 99999", "\n".join(self.lines))

    def test_value_9999_stays(self):
        self.assertEqual(self.run_step({"cleanupPeriodDays": 9999})[1], {"cleanupPeriodDays": 9999})

    def test_unset_value_and_missing_file(self):
        self.assertEqual(self.run_step({"theme": "dark"})[1], {"theme": "dark", "cleanupPeriodDays": 9999})
        self.assertIn("cleanupPeriodDays: not set -> 9999", "\n".join(self.lines))
        self.path.unlink()
        self.assertEqual(self.run_step()[1], {"cleanupPeriodDays": 9999})

    def test_a_symlinked_settings_file_stays_a_symlink(self):
        real = self.path.with_name("dotfiles-settings.json")
        real.write_text(json.dumps({"cleanupPeriodDays": 30, "theme": "dark"}))
        self.path.symlink_to(real)
        self.run_step()
        self.assertTrue(self.path.is_symlink())
        self.assertEqual(json.loads(real.read_text()), {"cleanupPeriodDays": 9999, "theme": "dark"})

    def test_the_file_mode_is_kept(self):
        self.path.write_text(json.dumps({"cleanupPeriodDays": 30}))
        self.path.chmod(0o600)
        self.run_step()
        self.assertEqual(oct(self.path.stat().st_mode & 0o777), "0o600")

    def test_the_temp_file_is_never_more_open_than_the_settings_file(self):
        self.path.write_text(json.dumps({"cleanupPeriodDays": 30}))
        self.path.chmod(0o600)
        modes = []
        original = os.replace
        with mock.patch.object(
            os, "replace", side_effect=lambda a, b: (modes.append(os.stat(a).st_mode & 0o777), original(a, b))[1]
        ):
            setup.retention(self.lines.append)
        self.assertEqual(modes, [0o600])

    def test_an_unreadable_settings_file_is_left_alone(self):
        ok, _ = self.run_step("{not json")
        self.assertFalse(ok)
        self.assertEqual(self.path.read_text(), "{not json")
        self.assertIn("settings.json", "\n".join(self.lines))


if __name__ == "__main__":
    unittest.main()
