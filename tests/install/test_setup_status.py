"""Setup, the short status file: the lines a monitor follows (ticket 18)."""

import tempfile
import unittest
from pathlib import Path
from unittest import mock

import harness
from progress_pass import ProgressCase

harness.use_tantivy()

from session_recall.install import setup  # noqa: E402


class StatusTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="session-recall-status-")
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "setup.status"

    def read(self):
        return self.path.read_text().splitlines()

    def test_a_progress_line_replaces_the_one_before_and_a_step_line_replaces_the_progress_line(self):
        status = setup.Status(str(self.path))
        status.step("Step 2/5: download embedding model")
        status.progress("━╸ 5% · 27/548 MB · completes in about 9m 1s")
        status.progress("━━╸ 10% · 55/548 MB · completes in about 8m 59s")
        self.assertEqual(
            self.read(),
            ["Step 2/5: download embedding model", "", "2/5 ━━╸ 10% · 55/548 MB · completes in about 8m 59s"],
        )
        status.step("Step 3/5: raise retention")
        status.step("Step 4/5: add hooks")
        self.assertEqual(
            self.read(),
            ["Step 2/5: download embedding model", "", "Step 3/5: raise retention", "", "Step 4/5: add hooks"],
        )

    def test_it_continues_the_lines_setup_sh_wrote(self):
        self.path.write_text(
            "Step 1/5: build Python venv\n\n1/5 ━╸ 5% · numpy package\n"
        )  # a dependency bar line is dropped
        setup.Status(str(self.path)).step("Step 2/5: download embedding model")
        self.assertEqual(self.read(), ["Step 1/5: build Python venv", "", "Step 2/5: download embedding model"])

    def test_a_progress_line_names_the_step_that_wrote_the_last_step_line_even_after_a_restart_of_the_writer(self):
        self.path.write_text("Step 1/5: build Python venv\n")
        setup.Status(str(self.path)).progress("━╸ 5% · numpy package")
        self.assertEqual(self.read(), ["Step 1/5: build Python venv", "", "1/5 ━╸ 5% · numpy package"])

    def test_with_no_path_it_writes_nothing(self):
        status = setup.Status()
        status.step("Step 2/5: download embedding model")
        status.progress("━╸ 5%")
        self.assertEqual(list(self.path.parent.iterdir()), [])

    def test_the_index_pass_puts_the_hint_and_the_last_bar_in_it_and_the_stop_message_after_them(self):
        status = setup.Status(str(self.path))
        fixture = ProgressCase("run_pass")
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        fixture.sessions(200)
        fixture.stop_at = 120
        with mock.patch.object(setup.ipc, "stream", fixture.call):
            self.assertIsNone(setup.index_history(lambda line: None, clock=lambda: fixture.now[0], short=status))
        lines = [ln for ln in self.read() if ln]  # the empty lines between messages
        self.assertEqual(lines[0], "Now the plugin indexes the previous 200 sessions, newest first.")
        self.assertTrue(lines[1].startswith("Stop whenever"))
        self.assertTrue(lines[-1].startswith("Setup stopped: 119 of 200 sessions indexed"), lines)
        self.assertEqual(len(lines), 3)


if __name__ == "__main__":
    unittest.main()
