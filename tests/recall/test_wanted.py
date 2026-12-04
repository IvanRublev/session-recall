"""Recall requests and the wanted map: an old session gets vectors and summaries once a recall result points into it (ticket 09)."""

import json
import re
import unittest
from datetime import datetime, timedelta, timezone
from unittest import mock

import harness
import test_mirror_index as base
from test_daemon import wait_for
from test_vector_daemon import FAKE, VectorCase, old

harness.use_tantivy()
harness.use_fastembed()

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


if __name__ == "__main__":
    unittest.main()
