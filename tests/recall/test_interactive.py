"""The interactive recall trigger: the UserPromptSubmit hook hands the prompt to the daemon, which searches in the
background and writes the pending file (ticket 12)."""

import json
import os
import time
import unittest

import threading
from unittest import mock

import harness
from test_daemon import wait_for
from test_vector_daemon import FAKE
from test_vector_pool import Recording, rows
from test_wanted import NODES, WantedCase, picks

harness.use_tantivy()
harness.use_fastembed()

from session_recall.runtime import daemon  # noqa: E402

ASK = "what did we decide about the quartz pipeline"


class InteractiveCase(WantedCase):
    def setUp(self):
        super().setUp()
        self.n = 0

    def config(self, **values):
        path = self.env.data / "config.json"
        current = json.loads(path.read_text())
        path.write_text(json.dumps(dict(current, **values)))

    def pending(self, sid="cur"):
        return self.env.data / "pending" / (sid + ".json")

    def running(self, sid="cur"):
        return self.env.data / "pending" / (sid + ".running")

    def injected(self, sid="cur"):
        path = self.env.data / "pending" / (sid + ".injected")
        return path.read_text().split() if path.exists() else []

    def result(self, sid="cur"):
        return json.loads(self.pending(sid).read_text())

    def prompt(self, text=ASK, sid="cur", prompt_id=None, **payload):
        """Runs the UserPromptSubmit hook as a typed prompt; returns the seconds it took."""
        self.n += 1
        started = time.monotonic()
        out = self.env.run_hook(
            "UserPromptSubmit",
            dict(
                {
                    "hook_event_name": "UserPromptSubmit",
                    "session_id": sid,
                    "prompt": text,
                    "prompt_id": prompt_id or "p%d" % self.n,
                },
                **payload,
            ),
            **FAKE,
        )
        self.assertEqual((out.returncode, out.stdout), (0, ""), out.stderr)
        return time.monotonic() - started

    def settle(self, sid="cur"):
        wait_for(lambda: not self.running(sid).exists())

    def asked(self):
        """The questions of the messages sent to Haiku, in order."""
        return [b["question"] for b in self.bodies()]

    def two_old(self):
        self.old_session("old1", ("quartz one", "quartz two"))
        self.old_session("old2", ("quartz three", "quartz four"))


class TriggerTest(InteractiveCase):
    def test_a_prompt_of_5_words_is_searched_and_one_of_4_is_not(self):
        self.fake.can(picks("s0n0"), match=NODES)
        self.start(**FAKE)
        self.old_session()
        self.prompt("the quartz pipeline again", sid="short")
        self.prompt("what about the quartz pipeline", sid="long")
        wait_for(lambda: self.pending("long").exists())
        time.sleep(1)
        self.assertEqual(self.asked(), ["what about the quartz pipeline"])
        self.assertFalse(self.pending("short").exists() or self.running("short").exists())

    def test_hand_backs_subagent_starts_and_repeated_prompt_ids_start_no_search(self):
        self.fake.can(picks("s0n0"), match=NODES)
        self.start(**FAKE)
        self.old_session()
        self.prompt('<agent-message from="a1"> the quartz pipeline report', sid="handback")
        self.prompt(sid="subagent", hook_event_name="SubagentStart", agent_id="a1")
        self.prompt(sid="twice", prompt_id="same")
        self.prompt(sid="twice", prompt_id="same")
        wait_for(lambda: self.pending("twice").exists())
        time.sleep(1)
        self.assertEqual(self.asked(), [ASK])
        self.assertEqual([p.name for p in (self.env.data / "pending").glob("*.json")], ["twice.json"])

    def test_a_task_notification_of_5_words_starts_no_search_in_the_prompt_and_the_stop_hook_but_a_typed_prompt_does(
        self,
    ):
        self.fake.can(picks("s0n0"), match=NODES)
        self.start(**FAKE)
        self.old_session()
        notice = "<task-notification> the quartz pipeline finished </task-notification>"
        self.prompt(notice, sid="monitor")
        for nth in (0, 1):  # the async indexing hook and the sync delivery hook
            out = self.env.run_hook(
                "Stop", {"hook_event_name": "Stop", "session_id": "monitor", "prompt": notice}, nth=nth, **FAKE
            )
            self.assertEqual((out.returncode, out.stdout), (0, ""), out.stderr)
        self.prompt("what about the quartz pipeline", sid="typed")
        wait_for(lambda: self.pending("typed").exists())
        time.sleep(1)
        self.assertEqual(self.asked(), ["what about the quartz pipeline"])
        self.assertFalse(self.pending("monitor").exists() or self.running("monitor").exists())

    def test_the_hook_returns_at_once_while_the_search_still_runs_and_with_no_daemon_the_daemon_starts(self):
        self.fake.fail("hang", times=1)
        self.start(**FAKE)
        self.old_session()
        self.assertLess(self.prompt(), 3)
        wait_for(lambda: self.running().exists())
        self.assertFalse(self.pending().exists())
        self.ask("exit")
        wait_for(lambda: self.ask() is None)
        self.assertLess(self.prompt(), 3)  # no daemon: this prompt gets no recall
        wait_for(lambda: self.ask())


class ExclusionTest(InteractiveCase):
    def test_a_session_in_a_pending_result_is_never_a_candidate_again_not_even_after_the_daemon_is_killed(self):
        self.fake.can(picks("s0n0"), match=NODES)
        self.config(interactive_candidates=1)
        daemon = self.start(**FAKE)
        self.two_old()
        self.prompt()
        wait_for(lambda: self.pending().exists())
        first = self.injected()
        self.assertEqual(len(first), 1)
        self.settle()
        self.pending().unlink()  # never delivered
        self.prompt()
        wait_for(lambda: len(self.injected()) == 2)
        second = self.injected()[1]
        self.assertNotEqual(second, first[0])
        self.settle()
        self.kill(daemon)
        self.start(**FAKE)
        self.pending().unlink()  # never delivered
        calls = len(self.asked())
        self.prompt()
        time.sleep(1.5)
        self.assertEqual(
            (len(self.asked()), self.injected(), self.running().exists()), (calls, [first[0], second], False)
        )

    def test_the_current_session_is_not_a_candidate(self):
        self.fake.can(picks("s0n0"), match=NODES)
        self.start(**FAKE)
        self.old_session("cur", ("quartz here", "quartz there"))
        self.prompt()
        time.sleep(1.5)
        self.assertEqual((self.asked(), self.pending().exists()), ([], False))


class SupersedeTest(InteractiveCase):
    def test_a_new_prompt_kills_the_older_search_and_only_its_own_result_is_written(self):
        self.fake.can(picks("s0n0"), match=NODES)
        self.fake.fail("hang", times=1)
        self.start(**FAKE)
        self.old_session()
        self.prompt(ASK + " first")
        old = wait_for(lambda: self.fake.calls())[0]["pid"]
        self.prompt(ASK + " second")
        wait_for(lambda: self.pending().exists())
        self.settle()
        self.assertEqual(self.result()["question"], ASK + " second")
        self.assertEqual([p.name for p in (self.env.data / "pending").glob("*.running")], [])
        with self.assertRaises(OSError):
            os.kill(old, 0)

    def test_an_explicit_request_neither_kills_nor_is_killed_by_an_interactive_search(self):
        self.fake.can(picks("s0n0"), match=NODES)
        self.fake.fail("hang", times=1)
        self.start(**FAKE)
        self.old_session()
        self.prompt()
        pid = wait_for(lambda: self.fake.calls())[0]["pid"]
        self.assertIn("historical context", self.recall("quartz"))
        os.kill(pid, 0)  # the interactive search's process still lives
        self.assertTrue(self.running().exists())

    def test_a_search_waiting_for_a_usage_limit_is_superseded_and_leaves_one_running_file(self):
        self.fake.can(picks("s0n0"), match=NODES)
        self.fake.usage_limit(int(time.time()) + 5)
        self.start(**FAKE)
        self.old_session()
        self.prompt(ASK + " first")
        wait_for(lambda: self.running().exists() and self.fake.calls())
        self.prompt(ASK + " second")
        wait_for(lambda: len(self.fake.calls()) >= 2)
        self.assertEqual([p.name for p in (self.env.data / "pending").glob("*.running")], ["cur.running"])
        (self.fake.state / "usage_limit").unlink()  # the limit resets
        wait_for(lambda: self.pending().exists(), 40)
        self.assertEqual(self.result()["question"], ASK + " second")
        self.settle()
        self.assertEqual(len(self.asked()), 1)  # the first search never got an answer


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


class EmbedderBusyTest(unittest.TestCase):
    def test_the_recall_request_returns_at_once_while_the_embedder_is_busy(self):
        env = harness.Env()
        self.addCleanup(env.close)
        env.mark_set_up(embed=True)
        patch = mock.patch.dict(os.environ, env.env())
        patch.start()
        self.addCleanup(patch.stop)
        d = daemon.Daemon()
        d.pool = Recording(d.store)
        self.addCleanup(d.pool.close)
        d.pool.gate = threading.Event()
        self.addCleanup(d.pool.gate.set)
        d.pool.add("busy", 0, *rows("busy", 3), front=False)
        self.assertTrue(d.pool.started.wait(10))
        started = time.monotonic()
        self.assertEqual(d.recall("cur", ASK, "p1"), {"ok": True})
        self.assertLess(time.monotonic() - started, 0.5)
        wait_for(lambda: not (env.data / "pending" / "cur.running").exists())


if __name__ == "__main__":
    unittest.main()
