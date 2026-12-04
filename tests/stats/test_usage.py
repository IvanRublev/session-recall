"""The usage ledger and `/session-recall stats` (ticket 14)."""

import json
import time
import unittest
from unittest import mock
from datetime import datetime

import harness
from test_daemon import wait_for
from test_hook_delivery import DeliveryCase
from test_interactive import ASK
from test_summaries import SummaryCase, answer as summary_answer
from test_vector_daemon import FAKE, NEW, VectorCase
from test_wanted import NODES, picks

harness.use_tantivy()

from session_recall.runtime import recall_log  # noqa: E402
from session_recall.stats import usage  # noqa: E402

USAGE = {
    "input_tokens": 1000,
    "output_tokens": 200,
    "cache_creation_input_tokens": 3000,
    "cache_read_input_tokens": 40000,
}


def ledger(env, kind=None):
    path = env.data / "usage.jsonl"
    found = [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []
    return [r for r in found if kind is None or r["type"] == kind]


class IndexLedgerTest(SummaryCase):
    def test_a_summary_call_and_the_two_statuses_of_its_session_are_recorded(self):
        self.env.fake_claude.can(summary_answer(1, 2), usage=USAGE, cost=0.0123)
        self.two_prompts()
        wait_for(lambda: self.summarized())
        [call] = ledger(self.env, "haiku")
        self.assertEqual(
            {k: call[k] for k in ("purpose", "task", "mode", "sessions", "failed", "retry", "total_cost_usd")},
            {
                "purpose": "index",
                "task": "summary",
                "mode": None,
                "sessions": ["s1"],
                "failed": False,
                "retry": False,
                "total_cost_usd": 0.0123,
            },
        )
        self.assertEqual({k: call[k] for k in USAGE}, USAGE)
        self.assertAlmostEqual(call["time"], time.time(), delta=60)
        statuses = [(r["session"], r["status"], r["messages"]) for r in ledger(self.env, "index")]
        self.assertEqual(statuses, [("s1", "keywords", 4), ("s1", "summarized", 4)])

    def test_a_failed_call_and_its_retry_are_recorded_with_the_tokens_they_reported(self):
        self.env.fake_claude.can(summary_answer(1, 2), usage=USAGE, cost=0.01)
        self.env.fake_claude.fail("login", times=1, usage=USAGE, cost=0.5)
        self.two_prompts()
        wait_for(lambda: self.summarized())
        calls = ledger(self.env, "haiku")
        self.assertEqual(
            [(c["failed"], c["retry"], c["total_cost_usd"]) for c in calls], [(True, False, 0.5), (False, False, 0.01)]
        )
        self.assertEqual(calls[0]["input_tokens"], 1000)

    def test_a_timed_out_call_is_recorded_failed_and_its_retry_is_marked(self):
        self.env.fake_claude.can(summary_answer(1, 2))
        self.env.fake_claude.fail("hang", times=1)
        self.two_prompts()
        wait_for(lambda: self.summarized(), 30)
        self.assertEqual([(c["failed"], c["retry"]) for c in ledger(self.env, "haiku")], [(True, False), (False, True)])


class RecallLedgerTest(DeliveryCase):
    def test_an_interactive_search_is_recorded_and_its_delivery_is_counted_once_and_the_claimed_file_goes(self):
        self.fake.can(picks("s0n0"), match=NODES, usage=USAGE, cost=0.02)
        self.start(**FAKE)
        self.old_session()
        self.prompt()
        wait_for(lambda: self.pending().exists())
        self.settle()
        [call] = ledger(self.env, "haiku")
        self.assertEqual(
            (call["purpose"], call["task"], call["mode"], call["sessions"], call["failed"]),
            ("recall", "search", "interactive", ["old1"], False),
        )
        self.assertEqual(ledger(self.env, "recall"), [])  # not yet received by the agent
        text = self.result()["text"]
        self.pre()
        [recall] = wait_for(lambda: ledger(self.env, "recall"))
        self.assertEqual(
            (recall["mode"], recall["delivery"], recall["sessions"], recall["items"], recall["characters"]),
            ("interactive", "tool", ["old1"], 1, len(text)),
        )
        self.assertGreater(recall["tokens"], 0)
        wait_for(lambda: self.delivered() == [])
        time.sleep(1)
        self.assertEqual(len(ledger(self.env, "recall")), 1)

    def test_a_stop_delivery_file_stays_until_claude_has_had_time_to_read_it(self):
        folder = self.env.data / "delivered"
        folder.mkdir(parents=True, exist_ok=True)
        old = time.time_ns() - 10 * 10**9
        files = {kind: folder / ("cur-%d.1.%s.json" % (old, kind)) for kind in ("tool", "stop")}
        for path in files.values():
            path.write_text(json.dumps({"text": "body"}))
        with (
            mock.patch.object(recall_log, "data_dir", return_value=self.env.data),
            mock.patch.object(recall_log, "recall"),
        ):
            recall_log.log_delivered()
        self.assertEqual((files["tool"].exists(), files["stop"].exists()), (False, True))

    def test_a_result_dropped_as_stale_is_not_counted(self):
        self.start(**FAKE)
        self.put()
        out = self.run_py(
            "from session_recall.runtime import ipc; ipc.call('recall', sid='cur', prompt=%r, prompt_id='p9')" % ASK,
            **FAKE,
        )
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertFalse(self.pending().exists())  # the next typed prompt's search dropped it undelivered
        time.sleep(3)
        self.assertEqual((ledger(self.env, "recall"), self.delivered()), ([], []))

    def test_a_killed_interactive_search_is_recorded_failed_with_the_tokens_it_reported(self):
        self.fake.can(picks("s0n0"), match=NODES)
        self.fake.fail("hang", times=1, usage=USAGE)
        self.start(**FAKE)
        self.old_session()
        self.prompt(ASK + " first")
        wait_for(lambda: self.fake.calls())
        self.prompt(ASK + " second")
        wait_for(lambda: self.pending().exists())
        self.settle()
        killed, done = sorted(
            wait_for(lambda: len(ledger(self.env, "haiku")) == 2 and ledger(self.env, "haiku")),
            key=lambda call: not call["failed"],
        )
        self.assertEqual((killed["failed"], killed["input_tokens"], killed["output_tokens"]), (True, 1000, 200))
        self.assertFalse(done["failed"])

    def test_an_explicit_search_records_its_calls_and_one_recall_for_its_output(self):
        self.fake.can(picks("s0n0"), match=NODES, usage=USAGE, cost=0.02)
        self.start(**FAKE)
        self.old_session()
        out = self.recall("quartz")
        self.assertIn("historical context", out)
        [call] = ledger(self.env, "haiku")
        self.assertEqual((call["mode"], call["sessions"]), ("explicit", ["old1"]))
        [recall] = ledger(self.env, "recall")
        self.assertEqual(
            (recall["mode"], recall["delivery"], recall["sessions"], recall["items"]),
            ("explicit", "explicit", ["old1"], 1),
        )


class VectorLedgerTest(VectorCase):
    def test_the_vectors_status_is_recorded_once_with_the_message_count(self):
        self.write("v1", self.talk(["alpha prompt", "beta prompt"], stamp=NEW, sid="v1"))
        self.start(**FAKE)
        self.stop("v1")
        wait_for(lambda: self.meta_vectors("v1"))
        records = wait_for(lambda: [(r["session"], r["status"], r["messages"]) for r in ledger(self.env, "index")])
        self.assertEqual(records, [("v1", "keywords", 4), ("v1", "vectors", 4)])


LEDGER = [
    {
        "type": "haiku",
        "time": datetime(2026, 12, 3, 12).timestamp(),
        "purpose": "recall",
        "task": "search",
        "mode": "explicit",
        "sessions": ["a"],
        "input_tokens": 100,
        "cache_creation_input_tokens": 200,
        "cache_read_input_tokens": 700,
        "output_tokens": 300,
        "total_cost_usd": 0.25,
        "failed": False,
        "retry": False,
    },
    {
        "type": "haiku",
        "time": datetime(2026, 12, 4, 12).timestamp(),
        "purpose": "recall",
        "task": "search",
        "mode": "interactive",
        "sessions": ["a"],
        "input_tokens": 0,
        "cache_creation_input_tokens": 0,
        "cache_read_input_tokens": 5400,
        "output_tokens": 6400,
        "total_cost_usd": 0.17,
        "failed": False,
        "retry": False,
    },
    {
        "type": "recall",
        "time": datetime(2026, 12, 4, 12).timestamp(),
        "mode": "interactive",
        "delivery": "tool",
        "sessions": ["a", "b"],
        "items": 3,
        "characters": 4000,
        "tokens": 1000,
    },
    {
        "type": "recall",
        "time": datetime(2026, 12, 5, 12).timestamp(),
        "mode": "explicit",
        "delivery": "explicit",
        "sessions": ["b", "c"],
        "items": 2,
        "characters": 8000,
        "tokens": 2500,
    },
    {
        "type": "haiku",
        "time": datetime(2026, 12, 6, 12).timestamp(),
        "purpose": "index",
        "task": "summary",
        "mode": None,
        "sessions": ["a"],
        "input_tokens": 1000000,
        "cache_creation_input_tokens": 1000000,
        "cache_read_input_tokens": 1000000,
        "output_tokens": 1500,
        "total_cost_usd": 3.0,
        "failed": False,
        "retry": False,
    },
    {
        "type": "haiku",
        "time": datetime(2026, 12, 6, 13).timestamp(),
        "purpose": "index",
        "task": "summary",
        "mode": None,
        "sessions": ["a"],
        "input_tokens": 10,
        "cache_creation_input_tokens": 0,
        "cache_read_input_tokens": 0,
        "output_tokens": 0,
        "total_cost_usd": 0.5,
        "failed": True,
        "retry": False,
    },
    {
        "type": "haiku",
        "time": datetime(2026, 12, 6, 14).timestamp(),
        "purpose": "index",
        "task": "summary",
        "mode": None,
        "sessions": ["a"],
        "input_tokens": 10,
        "cache_creation_input_tokens": 0,
        "cache_read_input_tokens": 0,
        "output_tokens": 5,
        "total_cost_usd": 0.25,
        "failed": False,
        "retry": True,
    },
    {
        "type": "index",
        "time": datetime(2026, 12, 6, 11).timestamp(),
        "session": "a",
        "status": "keywords",
        "messages": 10,
    },
    {
        "type": "index",
        "time": datetime(2026, 12, 6, 12).timestamp(),
        "session": "a",
        "status": "summarized",
        "messages": 12,
    },
    {
        "type": "index",
        "time": datetime(2026, 12, 6, 12).timestamp(),
        "session": "b",
        "status": "keywords",
        "messages": 1000,
    },
    {
        "type": "haiku",
        "time": datetime(2026, 11, 20, 12).timestamp(),
        "purpose": "index",
        "task": "summary",
        "mode": None,
        "sessions": ["z"],
        "input_tokens": 50,
        "cache_creation_input_tokens": 0,
        "cache_read_input_tokens": 0,
        "output_tokens": 50,
        "total_cost_usd": 1.0,
        "failed": False,
        "retry": False,
    },
    {
        "type": "index",
        "time": datetime(2026, 11, 20, 12).timestamp(),
        "session": "z",
        "status": "keywords",
        "messages": 7,
    },
]

DECEMBER = """session-recall stats · December 2026 (1–31 Dec)

Recall
  items recalled  5 from 3 sessions (~3.5K tokens)
  Haiku           2 calls · 6.4K in · 6.7K out · $0.42

Indexing
  sessions        2 (1K messages)
  Haiku           3 calls · 3M in · 1.5K out · $3.75
  failed/retried  1 / 1

Total Haiku $4.17 at API prices; on a subscription it counts against your plan quota.
"""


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
