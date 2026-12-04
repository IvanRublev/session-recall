"""`/session-recall setup` end to end: a setup that is killed or stopped halfway and then rerun (ticket 18)."""

import json
import os
import re
import signal
import subprocess
import unittest

from harness import NOTICE
from setup_fixtures import SetupCase, start, summary
from test_daemon import wait_for


class StopTest(SetupCase):
    def killed(self, sig, count=400):
        """A setup that got `sig` after its first progress line, with its output and exit code."""
        self.sessions(count)
        proc = start(self.env, self.extra)
        if sig == signal.SIGKILL:
            os.killpg(proc.pid, sig)
        else:
            proc.send_signal(sig)
        text = proc.stdout.read()
        proc.stdout.close()
        return text, proc.wait()

    def test_a_setup_killed_halfway_keeps_what_is_indexed_searchable_and_the_gate_open(self):
        self.killed(signal.SIGKILL)
        record = (self.env.data / "setup.json").read_text()
        self.assertTrue(json.loads(record)["finished"])
        self.assertNotIn(NOTICE, self.env.run_hook("SessionStart").stdout)
        count = int(re.match(r"sessions indexed: (\d+)", self.status()).group(1))
        self.assertGreaterEqual(count, 20)  # 5% of 400, and the daemon finished the call in flight
        self.assertIn("[s000]", self.env.run_skill("ident0").stdout)  # newest first: the newest session is in
        pid = int(
            (self.env.data / "daemon.pid").read_text()
        )  # the daemon's startup cleanup removes what has no meta.json
        os.kill(pid, signal.SIGKILL)
        wait_for(lambda: subprocess.run(["kill", "-0", str(pid)], capture_output=True).returncode != 0)
        self.assertTrue(self.status().startswith("sessions indexed:"))
        folders = [f for f in (self.env.data / "sessions").glob("*") if f.is_dir()]
        self.assertTrue(all((f / "meta.json").exists() for f in folders))

    def stopped_by(self, sig):
        text, code = self.killed(sig)
        self.assertNotEqual(code, 0)
        self.assertRegex(
            text,
            r"Setup stopped: [\d,]+ of 400 sessions indexed, reached \d{4}-\d\d-\d\d\. "
            r"Run /session-recall setup or /session-recall index to continue\.",
        )
        self.assertNotIn("Setup finished", text)

    def test_a_setup_stopped_by_sigterm_says_how_far_it_got_and_how_to_continue(self):
        self.stopped_by(signal.SIGTERM)

    def test_a_setup_stopped_by_sigint_says_how_far_it_got_and_how_to_continue(self):
        self.stopped_by(signal.SIGINT)

    def test_a_rerun_after_a_stop_indexes_only_the_sessions_left_and_keeps_the_finish_record(self):
        self.killed(signal.SIGTERM)
        record = (self.env.data / "setup.json").read_text()
        second = self.setup_run()
        self.assertEqual(second.returncode, 0, second.stdout + second.stderr)
        self.assertIn("already in place", second.stdout)
        left, done, _ = summary(second.stdout)
        self.assertGreaterEqual(done, 20)
        self.assertEqual(done + left, 400)
        self.assertIn("Setup finished", second.stdout)
        self.assertEqual((self.env.data / "setup.json").read_text(), record)

    def test_the_index_command_after_a_stop_indexes_only_the_sessions_left(self):
        self.killed(signal.SIGTERM)
        out = self.env.run_skill("index", TZ="Europe/Berlin").stdout
        match = re.search(r"indexed (\d+), unchanged (\d+)", out)
        self.assertEqual(int(match.group(1)) + int(match.group(2)), 400)
        self.assertGreaterEqual(int(match.group(2)), 20)

    def test_the_finish_record_exists_while_the_history_pass_runs(self):
        self.sessions(400)
        proc = start(self.env, self.extra)
        try:
            self.assertTrue((self.env.data / "setup.json").exists())
            self.assertTrue(self.status().startswith("sessions indexed:"))
            self.assertEqual(self.env.run_hook("SessionStart").stdout, "")
        finally:
            proc.send_signal(signal.SIGTERM)
            proc.stdout.read()
            proc.stdout.close()
            proc.wait()


if __name__ == "__main__":
    unittest.main()
