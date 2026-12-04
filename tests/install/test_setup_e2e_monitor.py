"""`/session-recall setup` end to end: what a monitor and a terminal see of the progress (ticket 18)."""

import os
import pty
import re
import shlex
import signal
import subprocess
import threading
import unittest

from harness import REPO
from setup_fixtures import SetupCase
from test_daemon import wait_for


class ProgressOutputTest(SetupCase):
    def test_a_monitor_attached_late_delivers_one_progress_update_per_log_line_and_the_log_holds_every_phase_in_order(
        self,
    ):
        self.sessions(230)
        log = self.env.data.parent / "setup.log"
        status = self.env.data.parent / "setup.status"
        with open(str(log), "w") as sink:
            setup = subprocess.Popen(
                ["bash", str(REPO / "scripts" / "skill.sh"), "setup"],
                env=dict(self.env.env(**self.extra), SESSION_RECALL_SETUP_STATUS=str(status)),
                stdout=sink,
                stderr=subprocess.STDOUT,
                start_new_session=True,
            )
        self.addCleanup(setup.wait)
        wait_for(
            lambda: "Step 1/5" in log.read_text() and "Step 2/5" in log.read_text()
        )  # the first lines are written before the Monitor starts
        skill = (REPO / "skills" / "session-recall" / "SKILL.md").read_text()
        command = (
            re.search(r"`(prev=; while [^`]+ done)`", skill)
            .group(1)
            .replace("<file>", shlex.quote(str(status)))
            .replace("sleep 10", "sleep 0.2")
        )
        monitor = subprocess.Popen(command, shell=True, stdout=subprocess.PIPE, text=True, start_new_session=True)
        self.addCleanup(monitor.wait)
        self.addCleanup(monitor.stdout.close)

        def stop_monitor():
            try:
                os.killpg(monitor.pid, signal.SIGKILL)
            except OSError:  # the group is already gone
                pass

        self.addCleanup(stop_monitor)
        timer = threading.Timer(120, stop_monitor)
        timer.daemon = True
        timer.start()  # tail -f never ends on its own: a setup that dies before its banner must fail the test, not hang it
        self.assertEqual(setup.wait(), 0, log.read_text())
        lines = log.read_text().splitlines()
        events = [
            monitor.stdout.readline().rstrip("\n") for _ in range(2)
        ]  # the first lines, then the tick that sees the banner
        timer.cancel()
        stop_monitor()
        self.assertEqual(events, ["progress update"] * 2)
        short = status.read_text().splitlines()
        self.assertEqual(
            [ln for ln in short if ln.startswith("Step ")],
            [
                "Step 1/5: build Python venv",
                "Step 2/5: download embedding model",
                "Step 3/5: raise retention",
                "Step 4/5: add hooks",
                "Step 5/5: index sessions by keyword",
            ],
        )
        self.assertTrue(short[-1].startswith("Setup finished."), short)
        self.assertRegex(log.read_text(), r"(?m)^━*╸─* \d+% · tantivy package")  # the dependency bar, from the log
        self.assertRegex(log.read_text(), r"(?m)^━{29}╸ 100% · tantivy package$")
        self.assertEqual([ln for ln in short if re.search(r"[━╸]", ln)], [])  # a step line replaces the bar before it
        self.assertEqual([ln for ln in short[1::2]], [""] * len(short[1::2]))  # every line is followed by an empty one
        for detail in (
            "sha256",
            "Hooks: the plugin install registers them",
            "cleanupPeriodDays",
            "Using ",
            "Installed packages",
        ):
            self.assertNotIn(detail, "\n".join(short))
            self.assertIn(detail, log.read_text())
        text = "\n".join(lines)
        self.assertEqual(lines[0], "Step 1/5: build Python venv")
        marks = [
            r"^Step 1/5",
            r"^Step 2/5",
            r"^Model source",
            r"^━*╸─* 100% · \d+/\d+ MB",
            r"^Step 3/5",
            r"^Step 4/5",
            r"^Step 5/5",
            r"^Now the plugin indexes the previous 230 sessions",
            r"^Stop whenever",
            r"━*╸─* 100% · 230/230 sessions",
            r"^Setup finished\. Search your earlier sessions now, for example: /session-recall \S+",
        ]
        at = [next(i for i, ln in enumerate(lines) if re.search(m, ln)) for m in marks]
        self.assertEqual(at, sorted(at), text)
        self.assertEqual(
            lines[-1],
            "Setup finished. Search your earlier sessions now, for example: "
            "/session-recall where did we decide the retention period",
        )
        for step in range(1, 6):
            self.assertEqual(len([ln for ln in lines if ln.startswith("Step %d/5" % step)]), 1)
        self.assertEqual(
            [int(m.group(1)) for ln in lines for m in [re.match(r"━*╸─* (\d+)% · \d+/\d+ MB", ln)] if m],
            list(range(5, 101, 5)),
        )
        bars = [ln for ln in lines if "sessions · reached" in ln]
        self.assertEqual([int(re.search(r" (\d+)% ", ln).group(1)) for ln in bars], list(range(5, 101, 5)))
        self.assertEqual(len(bars), len(set(bars)))
        self.assertEqual(len([ln for ln in lines if ln.startswith("Setup finished")]), 1)

    def test_on_a_terminal_the_progress_is_one_line_redrawn_with_a_carriage_return(self):
        self.sessions(60)
        master, slave = pty.openpty()
        proc = subprocess.Popen(
            ["bash", str(REPO / "scripts" / "skill.sh"), "setup"],
            env=self.env.env(**self.extra),
            stdin=slave,
            stdout=slave,
            stderr=slave,
            close_fds=True,
        )
        os.close(slave)
        chunks = []
        while True:
            try:
                data = os.read(master, 65536)
            except OSError:
                break
            if not data:
                break
            chunks.append(data)
        os.close(master)
        self.assertEqual(proc.wait(), 0)
        text = b"".join(chunks).decode("utf-8")
        pass_text = text[text.index("Stop whenever") : text.index("Keyword index done")]
        self.assertGreaterEqual(pass_text.count("\r"), 60)
        self.assertEqual(
            len([ln for ln in pass_text.split("\n") if "sessions · reached" in ln]), 1
        )  # one line, redrawn (a CR is no line break)


if __name__ == "__main__":
    unittest.main()
