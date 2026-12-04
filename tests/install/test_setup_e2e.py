"""`/session-recall setup` end to end: venv, model, retention, the finish record and the keyword index (tickets 05 and 18)."""

import json
import re
import time
import unittest
from datetime import datetime
from pathlib import Path

from harness import NOTICE
from model_server import CONTENTS, manifest
from setup_fixtures import SetupCase, summary
from test_daemon import wait_for


class FullRunTest(SetupCase):
    def test_every_step_prints_what_it_does_and_setup_ends_with_the_finish_record(self):
        self.sessions(230, skipped=3)
        (self.env.claude_dir / "settings.json").write_text(json.dumps({"cleanupPeriodDays": 30, "theme": "dark"}))
        before = time.time()
        out = self.setup_run()
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        text = out.stdout
        self.assertRegex(text, r"Using Python \d+\.\d+: \S*python")
        self.assertIn("tantivy==0.25.1", text)
        self.assertIn("Model source", text)
        self.assertIn("sha256 ok", text)
        self.assertIn("cleanupPeriodDays: 30 -> 9999", text)
        self.assertIn("Now the plugin indexes the previous 233 sessions, newest first.", text)
        self.assertRegex(text, r"━*╸─* 100%% · 233/233 sessions · reached %s" % self.day(232))
        self.assertEqual(summary(text), (230, 0, 3))
        self.assertEqual(
            json.loads((self.env.claude_dir / "settings.json").read_text()),
            {"cleanupPeriodDays": 9999, "theme": "dark"},
        )
        self.assertTrue(self.env.venv_python.exists())
        record = json.loads((self.env.data / "setup.json").read_text())
        finished = datetime.fromisoformat(record["finished"]).timestamp()
        self.assertTrue(before - 5 < finished < time.time() + 5)
        self.assertTrue(re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d[+-]\d\d:\d\d", record["finished"]))

    def test_explicit_search_finds_an_exact_identifier_from_an_old_session(self):
        self.sessions(30)
        self.assertEqual(self.setup_run().returncode, 0)
        found = self.env.run_skill("ident29")
        self.assertIn("[s029]", found.stdout)

    def test_after_setup_session_start_stays_quiet_and_starts_the_daemon(self):
        self.sessions(3)
        self.assertEqual(self.setup_run().returncode, 0)
        out = self.env.run_hook("SessionStart", {})
        self.assertEqual((out.returncode, out.stdout), (0, ""))
        wait_for(lambda: (self.env.data / "daemon.pid").exists())

    def test_a_rerun_skips_every_step_already_done(self):
        self.sessions(12)
        self.setup_run()
        requests = len(self.server.requests)
        finished = (self.env.data / "setup.json").read_text()
        second = self.setup_run()
        self.assertEqual(second.returncode, 0, second.stdout + second.stderr)
        self.assertEqual(len(self.server.requests), requests)
        self.assertIn("already in place", second.stdout)
        self.assertEqual(summary(second.stdout), (0, 12, 0))
        self.assertEqual((self.env.data / "setup.json").read_text(), finished)

    def test_a_wrong_model_checksum_leaves_no_finish_record_and_the_notice_stays(self):
        self.sessions(3)
        folder = Path(self.env.data.parent)
        wrong = [dict(entry, sha256="0" * 64) for entry in manifest(CONTENTS)]
        (folder / "manifest.json").write_text(json.dumps(wrong))
        out = self.setup_run()
        self.assertNotEqual(out.returncode, 0)
        self.assertFalse((self.env.data / "setup.json").exists())
        self.assertEqual(self.status(), NOTICE)
        self.assertIn(NOTICE, self.env.run_hook("SessionStart").stdout)

    def test_a_settings_file_setup_cannot_update_leaves_no_finish_record(self):
        self.sessions(3)
        (self.env.claude_dir / "settings.json").write_text("not json")
        out = self.setup_run()
        self.assertNotEqual(out.returncode, 0)
        self.assertFalse((self.env.data / "setup.json").exists())
        self.assertEqual(self.status(), NOTICE)


if __name__ == "__main__":
    unittest.main()
