"""Setup, history pass: the progress bar, the hint and the stop message (ticket 18), with the daemon replaced by a stub."""

import io
import os
import re
import shlex
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import harness

harness.use_tantivy()

from session_recall.index import indexer  # noqa: E402
from session_recall.install import setup  # noqa: E402

BAR = r"[━]*╸[─]*"
LINE = re.compile(
    r"^(%s) (\d+)%% · ([\d,]+)/([\d,]+) sessions · reached (\d{4}-\d\d-\d\d) · completes in about (.+)$" % BAR
)
DAY = 86400


def seconds(text):
    """Seconds in a time left like `40s`, `5m 50s` or `1h 5m`."""
    parts = {unit: int(n) for n, unit in re.findall(r"(\d+)([hms])", text)}
    return parts.get("h", 0) * 3600 + parts.get("m", 0) * 60 + parts.get("s", 0)


class ProgressCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="session-recall-progress-")
        self.addCleanup(tmp.cleanup)
        self.projects = Path(tmp.name) / "projects"
        (self.projects / "-proj").mkdir(parents=True)
        os.environ["SESSION_RECALL_DATA"] = str(Path(tmp.name) / "data")
        self.addCleanup(os.environ.pop, "SESSION_RECALL_DATA")
        patch = mock.patch.object(indexer, "projects_dir", lambda: self.projects)
        patch.start()
        self.addCleanup(patch.stop)
        self.lines, self.calls, self.requests, self.now = [], [], [], [1000.0]

    def sessions(self, count):
        """`count` JSONL files one day apart, s0000 the newest."""
        base = 1_699_963_000  # midday, so a DST change in the span moves no date
        for i in range(count):
            path = self.projects / "-proj" / ("s%04d.jsonl" % i)
            path.write_text("{}\n")
            os.utime(str(path), (base - i * DAY, base - i * DAY))

    def call(self, op, timeout=None, **args):
        """The daemon's answer to the one full-speed request: a part per session, newest first, then the summary."""
        self.requests.append(args)
        for number, (mtime, sid) in enumerate(indexer.history(), 1):
            self.calls.append(sid)
            self.now[0] += 2.0  # every session takes 2 seconds of the faked clock
            if self.stop_at and len(self.calls) == self.stop_at:
                raise KeyboardInterrupt
            yield {"done": number, "mtime": mtime, "sid": sid, "status": "indexed", "error": None, "more": True}
        yield {"output": "indexed", "code": 0}

    stop_at = None

    def run_pass(self, tty=False):
        with mock.patch.object(setup.ipc, "stream", self.call):
            return setup.index_history(self.lines.append, tty=tty, clock=lambda: self.now[0])

    def progress(self):
        return [line for line in self.lines if "sessions · reached" in line]


class NonTerminalTest(ProgressCase):
    def test_a_line_at_every_5_percent_and_at_100_in_the_bar_format_with_dates_that_never_increase(self):
        self.sessions(200)
        self.assertEqual(self.run_pass(), (200, 0, 0))
        found = self.progress()
        matches = [LINE.match(line) for line in found]
        self.assertTrue(all(matches), found)
        self.assertEqual([int(m.group(2)) for m in matches], list(range(5, 101, 5)))
        for m in matches:
            self.assertEqual(len(m.group(1)), 30)
            self.assertEqual(m.group(1).count("╸"), 1)
            self.assertEqual(int(m.group(3).replace(",", "")), int(m.group(2)) * 2)
            self.assertEqual(m.group(4), "200")
        dates = [m.group(5) for m in matches]
        self.assertEqual(dates, sorted(dates, reverse=True))

    def test_the_bar_fills_with_a_leading_edge(self):
        self.assertEqual(setup.bar(0.45), "━" * 13 + "╸" + "─" * 16)
        self.assertEqual(setup.bar(0.0), "╸" + "─" * 29)
        self.assertEqual(len(setup.bar(1.0)), 30)

    def test_the_time_left_is_the_elapsed_time_over_the_fraction_done_minus_the_elapsed_time(self):
        self.sessions(200)
        self.run_pass()
        for line in self.progress():
            m = LINE.match(line)
            done, total = int(m.group(3)), int(m.group(4))
            elapsed = 2.0 * done
            want = elapsed / (done / total) - elapsed
            if done == total:
                self.assertEqual(seconds(m.group(6)), 0)
            self.assertAlmostEqual(seconds(m.group(6)), want, delta=1)

    def test_the_time_left_reads_as_seconds_minutes_or_hours(self):
        self.assertEqual([setup.left(s) for s in (0, 40, 350, 3900)], ["0s", "40s", "5m 50s", "1h 5m"])

    def test_the_hint_comes_once_before_the_first_progress_line_with_a_thousands_separator(self):
        self.sessions(4900)
        self.run_pass()
        text = "\n".join(self.lines)
        hint = [
            "Now the plugin indexes the previous 4,900 sessions, newest first.",
            "Stop whenever the reach is good enough, because search would work on what is indexed so far. "
            "Run /session-recall index later to index the rest.",
        ]
        self.assertEqual(self.lines[:2], hint)
        self.assertEqual(text.count("Now the plugin indexes"), 1)
        self.assertEqual(text.count("Stop whenever"), 1)
        self.assertLess(text.index("Stop whenever"), text.index("sessions · reached"))
        self.assertNotIn("Keyword index: 4,900 sessions", text)

    def test_the_summary_line_counts_what_was_indexed(self):
        self.sessions(3)
        self.run_pass()
        self.assertEqual(self.lines[-1], "Keyword index done: 3 indexed, 0 already indexed, 0 skipped")


class RequestTest(ProgressCase):
    def test_setup_asks_for_one_full_speed_pass_with_progress(self):
        self.sessions(5)
        self.run_pass()
        self.assertEqual(self.requests, [{"mode": "full", "progress": True}])


class TerminalTest(ProgressCase):
    def test_the_progress_is_one_line_redrawn_with_a_carriage_return(self):
        self.sessions(40)
        stdout = io.StringIO()
        with mock.patch("sys.stdout", stdout):
            self.run_pass(tty=True)
        text = stdout.getvalue()
        self.assertEqual(text.count("\r"), 40)
        self.assertEqual(text.count("\n"), 1)  # the one that ends the redrawn line
        self.assertEqual(self.progress(), [])
        self.assertRegex(text.rsplit("\r", 1)[1], r"100% · 40/40 sessions · reached \d{4}-\d\d-\d\d")


class StopTest(ProgressCase):
    def test_a_stop_prints_how_many_of_how_many_are_indexed_the_date_reached_and_the_rerun_commands(self):
        self.sessions(100)
        self.stop_at = 31  # the 31st call is cut, 30 sessions are done
        self.assertIsNone(self.run_pass())
        message = self.lines[-1]
        self.assertIn("30 of 100 sessions indexed", message)
        self.assertIn("reached 2023-10-16", message)  # 29 days before the newest session
        self.assertIn("/session-recall setup", message)
        self.assertIn("/session-recall index", message)
        self.assertNotIn("Setup finished", "\n".join(self.lines))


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
