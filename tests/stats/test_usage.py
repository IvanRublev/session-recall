"""The usage ledger and `/session-recall stats` (ticket 14)."""

import json
import unittest
from datetime import datetime

import harness
from summaries_fixtures import SummaryCase
from usage_ledger import DECEMBER, LEDGER, ledger  # noqa: F401 (ledger is imported from here by test_interactive_switch)

harness.use_tantivy()

from session_recall.stats import usage  # noqa: E402


class StatsTest(SummaryCase):
    def stats(self, *args):
        (self.env.data / "usage.jsonl").write_text("".join(json.dumps(r) + "\n" for r in LEDGER))
        out = self.env.run_skill("stats", *args, **{"TZ": "UTC"})
        self.assertEqual(out.returncode, 0, out.stderr)
        return out.stdout

    def test_a_month_prints_the_recall_and_indexing_blocks_with_short_numbers(self):
        self.assertEqual(self.stats("2026-12"), DECEMBER)

    def test_the_default_is_the_current_calendar_month(self):
        now = datetime.now()
        ledger_now = [
            dict(
                r, time=r["time"] + (datetime(now.year, now.month, 15).timestamp() - datetime(2026, 12, 15).timestamp())
            )
            for r in LEDGER
            if r["time"] > datetime(2026, 12, 1).timestamp()
        ]
        (self.env.data / "usage.jsonl").write_text("".join(json.dumps(r) + "\n" for r in ledger_now))
        out = self.env.run_skill("stats")
        self.assertIn("items recalled  5 from 3 sessions", out.stdout)
        self.assertEqual(
            out.stdout.splitlines()[0].split(" (")[0], "session-recall stats · %s %d" % (now.strftime("%B"), now.year)
        )

    def test_another_month_and_all(self):
        november = self.stats("2026-11")
        self.assertIn("session-recall stats · November 2026 (1–30 Nov)", november)
        self.assertIn("items recalled  0 from 0 sessions (~0 tokens)", november)
        self.assertIn("sessions        1 (7 messages)", november)
        every = self.stats("all")
        self.assertEqual(every.splitlines()[0], "session-recall stats · all time")
        self.assertIn("sessions        3 (1K messages)", every)
        self.assertIn("Total Haiku $5.17", every)

    def test_it_spends_no_tokens_and_needs_no_daemon(self):
        self.stats()
        self.assertEqual((self.env.fake_claude.calls(), (self.env.data / "daemon.pid").exists()), ([], False))

    def test_an_empty_ledger_prints_zeros(self):
        out = self.env.run_skill("stats", "all")
        self.assertIn("items recalled  0 from 0 sessions (~0 tokens)", out.stdout)

    def test_a_bad_argument_is_refused(self):
        out = self.env.run_skill("stats", "last-week")
        self.assertEqual((out.returncode, out.stdout.strip()), (1, "session-recall: stats takes YYYY-MM or all."))


class ShortTest(unittest.TestCase):
    def test_numbers_render_as_999_1K_6_7K_3M(self):
        self.assertEqual(
            [
                usage.short(n)
                for n in (0, 999, 1000, 1049, 6700, 18600, 52000, 384000, 999999, 3000000, 3040000, 12500000)
            ],
            ["0", "999", "1K", "1K", "6.7K", "18.6K", "52K", "384K", "1M", "3M", "3M", "12.5M"],
        )


if __name__ == "__main__":
    unittest.main()
