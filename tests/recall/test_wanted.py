"""Recall requests and the wanted map: an old session gets vectors and summaries once a recall result points into it (ticket 09)."""

import json
import os
import re
import threading
import unittest
from datetime import datetime, timedelta, timezone
from unittest import mock

import harness
import test_mirror_index as base
from test_daemon import wait_for
from test_vector_daemon import FAKE, VectorCase, old
from test_vector_pool import Recording, rows

harness.use_tantivy()
harness.use_fastembed()

from session_recall.runtime import daemon  # noqa: E402
from session_recall.index import indexer  # noqa: E402
from session_recall.recall import search  # noqa: E402

NODES = r"\"question\""  # in the body of the node-level message of the explicit search
SUMMARY = '"previous_session_summary"'  # in the body of a summary call


def picks(*ids):
    return {"needs_past": True, "picks": [{"id": i, "verdict": "yes"} for i in ids]}


def answer(*ids, session="the session summary"):
    return {"node_summaries": {"n%d" % k: "summary of node %d" % k for k in ids}, "session_summary": session}


class WantedCase(VectorCase):
    def setUp(self):
        super().setUp()
        self.env.data.mkdir(exist_ok=True)
        (self.env.data / "config.json").write_text(json.dumps({"haiku_timeout_s": 2, "haiku_retry_minutes": 0.02}))
        self.fake = self.env.fake_claude

    def wanted(self):
        try:
            return json.loads((self.env.data / "wanted.json").read_text())
        except OSError:
            return {}

    def old_session(self, sid="old1", prompts=("quartz one", "quartz two")):
        """An old session, indexed keyword-only through its Stop hook."""
        self.write(sid, self.talk(list(prompts), stamp=old, sid=sid))
        self.stop(sid)
        wait_for(lambda: self.indexed(sid))

    def recall(self, *words):
        out = self.env.run_skill(*words, **dict(FAKE, **base.TZ))
        self.assertEqual(out.returncode, 0, out.stderr)
        return out.stdout

    def score(self, text, sid):
        return float(re.search(r"(\d\.\d+)  \[%s\]$" % sid, text, re.M).group(1))

    def bodies(self):
        sent = [json.loads(c["stdin"]) for c in self.fake.calls() if c["stdin"]]
        return [json.loads(m["message"]["content"]) for m in sent if "message" in m]


class RecallRequestTest(WantedCase):
    def test_a_recall_result_puts_an_old_session_through_vectors_and_summaries_and_the_next_recall_uses_both(self):
        self.fake.can(picks("s0n0"), match=NODES)
        self.fake.can(answer(1, 2), match=SUMMARY)
        self.start(**FAKE)
        self.old_session()
        self.assertEqual(
            (self.meta("old1")["vectors"], self.wanted(), (self.env.data / "vectors").exists()), (False, {}, False)
        )
        first = self.recall("quartz")
        self.assertIn("historical context", first)
        wait_for(lambda: self.meta_vectors("old1") and self.meta("old1")["summarized"])
        wait_for(lambda: self.wanted() == {})
        self.assertEqual(self.segment_lines(), {"chunks-000.ids.npy": [1, 2, 3, 4]})
        self.assertEqual(
            [
                n["summary"]
                for n in json.loads((self.env.data / "sessions" / "old1" / "tree.json").read_text())["structure"]
            ],
            ["summary of node 1", "summary of node 2"],
        )
        second = self.recall("quartz")
        self.assertGreater(
            self.score(second, "old1"), self.score(first, "old1")
        )  # a vector rank joins the keyword rank
        node_items = [i["text"] for b in self.bodies()[-1:] for i in b["items"]]
        self.assertIn("quartz one -> summary of node 1", node_items)


class RankTest(unittest.TestCase):
    def test_a_5_year_old_session_ranked_first_in_both_lists_falls_between_yesterdays_29th_and_31st(self):
        now = datetime.now(timezone.utc)

        def stamp(days):
            return (now - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%S.000Z")

        metas = {"ancient": {"last_prompt_time": stamp(5 * 365), "project": "p"}}
        metas.update({"y%02d" % n: {"last_prompt_time": stamp(1), "project": "p"} for n in range(1, 61)})
        order = ["ancient"] + ["y%02d" % n for n in range(1, 61)]  # one shared order for both lists: ancient first
        hits = {sid: [(1, 100 - n)] for n, sid in enumerate(order)}
        by_vector = {sid: (1 - n / 100, metas[sid]) for n, sid in enumerate(order)}
        query = search.Query.__new__(search.Query)
        query.text, query.current_sid, query.vector, query.hits = "q", None, object(), hits
        with (
            mock.patch.object(search, "_meta", metas.get),
            mock.patch.object(search, "_vector_scores", lambda q, p: by_vector),
        ):
            ranked = [sid for _, sid, _ in search.rank(query, limit=100)]
        # yesterday's sessions rank 1..60 in both lists once ancient takes list rank 1: y28 is 29th, y30 is 31st
        self.assertLess(ranked.index("y28"), ranked.index("ancient"))
        self.assertLess(ranked.index("ancient"), ranked.index("y30"))


class PoolTierTest(unittest.TestCase):
    def setUp(self):
        self.pool = Recording(lambda job, matrix: None)
        self.addCleanup(self.pool.close)

    def test_wanted_text_goes_after_new_stop_hook_text_and_before_the_rest(self):
        self.pool.gate = threading.Event()
        gate = self.pool.gate
        self.pool.add("first", 0, *rows("first", 1), front=False)
        self.assertTrue(self.pool.started.wait(10))
        self.pool.add("rest", 1, *rows("rest", 1), front=False)
        self.pool.add("wanted", 2, *rows("wanted", 1), front=False, wanted=True)
        self.pool.add("fresh", 3, *rows("fresh", 1), front=True)
        gate.set()
        self.assertTrue(self.pool.wait_idle(10))
        self.assertEqual([b[0].split("-")[0] for b in self.pool.batches], ["first", "fresh", "wanted", "rest"])

    def test_a_long_wanted_session_yields_to_new_stop_hook_text_between_its_batches(self):
        from session_recall.vector import embedder

        self.pool.gate = threading.Event()
        gate = self.pool.gate
        self.pool.add("long", 0, *rows("long", embedder.BATCH * 3), front=False, wanted=True)
        self.assertTrue(self.pool.started.wait(10))
        self.pool.add("new", 1, *rows("new", 2), front=True)
        gate.set()
        self.assertTrue(self.pool.wait_idle(10))
        self.assertEqual([b[0].split("-")[0] for b in self.pool.batches], ["long", "new", "long", "long"])

    def test_promote_moves_the_queued_jobs_of_a_session_into_the_wanted_tier(self):
        self.pool.gate = threading.Event()
        gate = self.pool.gate
        self.pool.add("first", 0, *rows("first", 1), front=False)
        self.assertTrue(self.pool.started.wait(10))
        self.pool.add("other", 1, *rows("other", 1), front=False)
        self.pool.add("late", 2, *rows("late", 1), front=False)
        self.pool.promote("late")
        gate.set()
        self.assertTrue(self.pool.wait_idle(10))
        self.assertEqual([b[0].split("-")[0] for b in self.pool.batches], ["first", "late", "other"])


class RestartTest(WantedCase):
    def setUp(self):
        super().setUp()
        (self.env.data / "config.json").write_text(json.dumps({"haiku_timeout_s": 2, "haiku_retry_minutes": 0.02}))

    def restart(self):
        self.ask("exit")
        wait_for(lambda: self.ask() is None)
        return self.start(**FAKE)

    def test_the_daemon_drops_entries_of_sessions_not_in_sessions_json_and_requeues_the_rest_so_they_get_vectors_and_summaries(
        self,
    ):
        self.fake.can(answer(1, 2), match=SUMMARY)
        self.start(**FAKE)
        self.old_session()
        self.ask("exit")
        wait_for(lambda: self.ask() is None)
        (self.env.data / "wanted.json").write_text(
            json.dumps({"old1": {"vectors": True, "summaries": True}, "ghost": {"vectors": True, "summaries": True}})
        )
        self.start(**FAKE)
        wait_for(lambda: self.meta_vectors("old1") and self.meta("old1")["summarized"])
        wait_for(lambda: self.wanted() == {})
        self.assertEqual(self.segment_lines(), {"chunks-000.ids.npy": [1, 2, 3, 4]})

    def test_the_vectors_entry_clears_when_there_is_nothing_new_to_embed(self):
        self.start(**FAKE)
        self.old_session()
        (self.env.data / "wanted.json").write_text(json.dumps({"old1": {"vectors": True, "summaries": False}}))
        self.restart()
        wait_for(lambda: self.meta_vectors("old1") and self.wanted() == {})
        before = self.segment_lines()
        (self.env.data / "wanted.json").write_text(json.dumps({"old1": {"vectors": True, "summaries": False}}))
        self.restart()
        wait_for(lambda: self.wanted() == {})
        self.assertEqual(self.segment_lines(), before)

    def test_the_summaries_entry_clears_when_no_node_lacks_a_summary_and_no_haiku_call_is_made(self):
        self.start(**FAKE)
        self.old_session()
        path = self.env.data / "sessions" / "old1" / "tree.json"
        tree = json.loads(path.read_text())
        for node in tree["structure"]:
            node["summary"] = "already there"
        path.write_text(json.dumps(tree))
        (self.env.data / "wanted.json").write_text(json.dumps({"old1": {"vectors": False, "summaries": True}}))
        self.restart()
        wait_for(lambda: self.wanted() == {})
        self.assertEqual(self.fake.calls(), [])

    def test_a_failed_summary_clears_the_entry_and_the_next_start_makes_no_haiku_call(self):
        self.fake.fail("malformed")
        self.start(**FAKE)
        self.old_session()
        (self.env.data / "wanted.json").write_text(json.dumps({"old1": {"vectors": False, "summaries": True}}))
        self.restart()
        wait_for(lambda: self.meta("old1").get("summary_failed") and self.wanted() == {})
        calls = len(self.fake.calls())
        self.assertEqual(calls, 2)  # the call and its one retry
        (self.env.data / "wanted.json").write_text(json.dumps({"old1": {"vectors": False, "summaries": True}}))
        self.restart()
        wait_for(lambda: self.wanted() == {})
        self.assertEqual(len(self.fake.calls()), calls)

    def test_a_paused_haiku_keeps_the_summaries_entry_while_the_vectors_entry_clears(self):
        self.fake.fail("login")
        self.start(**FAKE)
        self.old_session()
        (self.env.data / "wanted.json").write_text(json.dumps({"old1": {"vectors": True, "summaries": True}}))
        self.restart()
        wait_for(lambda: self.meta_vectors("old1") and self.wanted() == {"old1": {"vectors": False, "summaries": True}})
        self.fake.recover()
        self.fake.can(answer(1, 2), match=SUMMARY)
        wait_for(lambda: self.wanted() == {}, 40)
        self.assertTrue(self.meta("old1")["summarized"])


class DeletionTest(unittest.TestCase):
    """The daemon in this process, its pool replaced by one whose child is a gated function."""

    def setUp(self):
        self.env = harness.Env()
        self.addCleanup(self.env.close)
        self.env.mark_set_up(embed=True)
        patch = mock.patch.dict(os.environ, self.env.env())
        patch.start()
        self.addCleanup(patch.stop)

    def test_deleting_the_jsonl_of_a_wanted_session_being_embedded_removes_it_from_the_map_and_saves_no_vectors(self):
        sid = "gone"
        records = []
        for i in range(2):
            records += [
                base.user("%s-u%d" % (sid, i), "prompt %d" % i, old(i * 2)),
                base.reply("reply %d" % i, old(i * 2 + 1)),
            ]
        path = self.env.projects / "-proj" / (sid + ".jsonl")
        path.parent.mkdir()
        path.write_text("".join(json.dumps(r) + "\n" for r in records))
        indexer.index_session(sid)
        d = daemon.Daemon()
        d.pool = Recording(d.store)
        self.addCleanup(d.pool.close)
        d.pool.gate = threading.Event()
        gate = d.pool.gate
        d.want([sid])
        self.assertTrue(d.pool.started.wait(10))
        self.assertIn(sid, json.loads((self.env.data / "wanted.json").read_text()))
        path.unlink()
        d.sweep()
        self.assertEqual(json.loads((self.env.data / "wanted.json").read_text()), {})
        self.assertEqual(d.pool.queued_lines(sid), set())
        gate.set()
        self.assertTrue(d.pool.wait_idle(10))
        self.assertFalse((self.env.data / "vectors").exists())
        self.assertEqual(json.loads((self.env.data / "sessions.json").read_text()), {})


if __name__ == "__main__":
    unittest.main()
