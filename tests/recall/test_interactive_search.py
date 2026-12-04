"""The interactive search: the cosine threshold, the top 3 to Haiku, what a result or failure leaves (ticket 12)."""

import json
import time
import unittest

from test_daemon import wait_for
from test_interactive import ASK, InteractiveCase
from test_vector_daemon import FAKE
from test_wanted import NODES, picks


class ThresholdTest(InteractiveCase):
    def vector_sessions(self):
        for sid in ("v1", "v2"):
            self.write(sid, self.talk(["quartz alpha", "quartz beta"], sid=sid))
            self.stop(sid)
        wait_for(lambda: self.meta_vectors("v1") and self.meta_vectors("v2"))

    def test_a_best_cosine_below_the_threshold_starts_no_haiku_search_and_leaves_nothing_behind(self):
        self.fake.can(picks("s0n0"), match=NODES)
        self.start(**FAKE)
        self.vector_sessions()
        self.prompt()
        time.sleep(1.5)
        self.assertEqual((self.fake.calls(), self.pending().exists(), self.running().exists()), ([], False, False))

    def test_a_keyword_only_candidate_in_the_top_3_runs_the_search_whatever_the_cosine(self):
        self.fake.can(picks("s0n0", "s1n0", "s2n0"), match=NODES)
        self.start(**FAKE)
        self.vector_sessions()
        self.old_session("old1", ("quartz one", "quartz two"))
        self.prompt()
        wait_for(lambda: self.pending().exists())
        self.assertEqual(len(self.asked()), 1)

    def test_a_threshold_below_the_best_cosine_runs_the_search(self):
        self.fake.can(picks("s0n0"), match=NODES)
        self.config(interactive_threshold=-1)
        self.start(**FAKE)
        self.vector_sessions()
        self.prompt()
        wait_for(lambda: self.pending().exists())


class SearchTest(InteractiveCase):
    def old_sessions(self, count, nodes=3, long=""):
        for n in range(count):
            self.old_session("old%d" % n, tuple("quartz %d%d %s" % (n, j, long) for j in range(nodes)))

    def test_the_top_3_go_to_haiku_as_one_message_with_every_prompt_node_and_the_result_is_capped(self):
        everything = [("s%dn%d" % (i, j)) for i in range(3) for j in range(3)]
        self.fake.can(picks(*everything), match=NODES)
        self.start(**FAKE)
        self.old_sessions(4)
        self.prompt()
        wait_for(lambda: self.pending().exists())
        self.assertEqual(len(self.bodies()), 1)
        self.assertEqual(sorted(i["id"] for i in self.bodies()[0]["items"]), sorted(everything))
        result = self.result()
        self.assertLess(len(result["text"]), 10000)
        shown = [line for line in result["text"].splitlines() if line[:2].rstrip(". ").isdigit()]
        self.assertEqual(len(shown), 6)  # 3 sessions, 2 pointers each
        self.assertTrue(result["yes"])
        self.assertEqual(len(self.injected()), 3)

    def test_sessions_with_the_lowest_score_are_dropped_until_the_message_fits(self):
        self.fake.can(picks("s0n0"), match=NODES)
        self.config(explicit_max_tokens=500)
        self.start(**FAKE)
        self.old_sessions(3, long="word " * 150)
        self.prompt()
        wait_for(lambda: self.pending().exists())
        self.assertLess(len(json.dumps(self.bodies()[0])), 500 * 4 + 1000)
        self.assertLess(len({i["id"].split("n")[0] for i in self.bodies()[0]["items"]}), 3)

    def test_needs_past_false_writes_no_pending_file_even_with_a_yes_pick(self):
        self.fake.can({"needs_past": False, "picks": [{"id": "s0n0", "verdict": "yes"}]}, match=NODES)
        self.start(**FAKE)
        self.old_session()
        self.prompt()
        wait_for(lambda: self.fake.calls())
        self.settle()
        self.assertFalse(self.pending().exists())
        self.assertEqual(self.injected(), [])

    def test_a_failed_search_removes_running_writes_nothing_and_is_not_retried_later(self):
        self.fake.fail("malformed")
        self.start(**FAKE)
        self.old_session()
        self.prompt()
        wait_for(lambda: self.fake.calls())
        self.settle()
        calls = len(self.fake.calls())
        time.sleep(1.5)
        self.assertEqual((len(self.fake.calls()), self.pending().exists()), (calls, False))

    def test_an_expired_login_skips_the_haiku_stage_and_leaves_nothing_behind(self):
        self.fake.fail("login")
        self.start(**FAKE)
        self.old_session()
        self.prompt()
        wait_for(lambda: self.fake.calls())
        self.settle()
        self.assertFalse(self.pending().exists())

    def test_no_claude_cli_skips_the_haiku_stage_and_leaves_nothing_behind(self):
        self.fake.can(picks("s0n0"), match=NODES)
        self.start(PATH="/bin:/usr/bin", **FAKE)
        self.old_session()
        self.prompt()
        time.sleep(2)
        self.assertEqual((self.fake.calls(), self.pending().exists(), self.running().exists()), ([], False, False))

    def test_a_result_adds_the_session_it_points_into_to_the_wanted_map_so_it_gets_vectors(self):
        self.fake.can(picks("s0n0"), match=NODES)
        self.start(**FAKE)
        self.old_session()
        self.assertFalse(self.meta("old1")["vectors"])
        self.prompt()
        wait_for(lambda: self.pending().exists())
        wait_for(lambda: self.meta_vectors("old1"))

    def test_the_result_names_the_question_and_whether_a_yes_node_is_in_it(self):
        self.fake.can({"needs_past": True, "picks": [{"id": "s0n0", "verdict": "maybe"}]}, match=NODES)
        self.start(**FAKE)
        self.old_session()
        self.prompt()
        wait_for(lambda: self.pending().exists())
        result = self.result()
        self.assertEqual((result["question"], result["yes"]), (ASK, False))
        self.assertIn("historical context", result["text"])


if __name__ == "__main__":
    unittest.main()
