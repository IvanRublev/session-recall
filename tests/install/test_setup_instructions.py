"""Setup, what the skill tells the agent to watch and what the code promises (ticket 18)."""

import os
import re
import shlex
import subprocess
import tempfile
import unittest
from pathlib import Path

import harness

harness.use_tantivy()

from session_recall.install import setup  # noqa: E402


class InstructionsTest(unittest.TestCase):
    def test_the_skill_tells_the_agent_to_run_setup_in_the_background_and_watch_the_file_from_its_first_line(self):
        text = (harness.REPO / "skills" / "session-recall" / "SKILL.md").read_text()
        step = text[text.index("For `setup`") :]
        self.assertIn("in the background", step)
        self.assertIn("output going to a log file", step)
        self.assertIn("Monitor", step)
        self.assertIn(
            """prev=; while :; do s=$(cksum < <file>); [ "$s" != "$prev" ] && echo "progress update"; prev=$s; sleep 10; done""",
            step,
        )
        self.assertIn("SESSION_RECALL_SETUP_STATUS", step)
        self.assertIn("read the log file", step)
        self.assertIn("unchanged", step)
        self.assertIn("with no comment", step)
        self.assertIn("Stop the Monitor after you print a line starting with `Setup finished` or `Setup stopped`", step)
        self.assertIn("1800000", step)
        self.assertIn("30 minutes", step)
        self.assertIn("Print nothing of your own", step)
        self.assertIn("`progress update`", step)

    def test_the_replaced_lines_are_gone_from_the_code_and_the_tests(self):
        for old in (
            "Keyword index: %d sessions" + ", newest first",
            "sessions done" + ", reached",
        ):  # split, so this file stays clean
            for folder in ("src", "tests"):
                for path in (harness.REPO / folder).rglob("*.py"):
                    self.assertNotIn(old, path.read_text(), path)

    def test_the_finish_record_is_written_once_before_the_history_pass(self):
        import inspect

        body = inspect.getsource(setup._run)
        self.assertEqual(body.count("finish()"), 1)
        self.assertLess(body.index("finish()"), body.index("index_history("))
        self.assertLess(body.index("start_daemon("), body.index("finish()"))

    def test_the_monitor_command_emits_one_update_per_tick_and_only_when_the_file_changed(self):
        text = (harness.REPO / "skills" / "session-recall" / "SKILL.md").read_text()
        command = re.search(r"`(prev=; while [^`]+ done)`", text).group(1)
        with tempfile.TemporaryDirectory() as folder:
            log = Path(folder) / "setup.log"
            log.write_text("one\n")
            monitor = subprocess.Popen(
                command.replace("<file>", shlex.quote(str(log))).replace("sleep 10", "sleep 0.3"),
                shell=True,
                stdout=subprocess.PIPE,
                text=True,
                start_new_session=True,
            )
            self.addCleanup(monitor.wait)
            self.addCleanup(monitor.stdout.close)
            self.addCleanup(os.killpg, monitor.pid, 9)
            self.assertEqual(monitor.stdout.readline(), "progress update\n")
            with open(str(log), "a") as handle:  # many lines between two ticks make one update
                for _ in range(50):
                    handle.write("line\n")
            self.assertEqual(monitor.stdout.readline(), "progress update\n")


if __name__ == "__main__":
    unittest.main()
