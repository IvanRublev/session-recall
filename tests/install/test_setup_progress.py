"""Setup, history pass: the progress bar, the hint and the stop message (ticket 18), with the daemon replaced by a stub."""

import io
import unittest
from unittest import mock

import harness
from progress_pass import LINE, ProgressCase, seconds

harness.use_tantivy()

from session_recall.install import setup  # noqa: E402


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


if __name__ == "__main__":
    unittest.main()
