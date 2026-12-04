"""The usage ledger records what the daemon, the hooks and the searches spend (ticket 14)."""

import json
import time
import unittest
from unittest import mock

import harness
from test_daemon import wait_for
from test_hook_delivery import DeliveryCase
from test_interactive import ASK
from summaries_fixtures import SummaryCase, answer as summary_answer
from test_vector_daemon import FAKE, NEW, VectorCase
from test_wanted import NODES, picks
from usage_ledger import USAGE, ledger

harness.use_tantivy()

from session_recall.runtime import recall_log  # noqa: E402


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


if __name__ == "__main__":
    unittest.main()
