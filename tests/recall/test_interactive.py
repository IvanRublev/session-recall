"""The interactive recall trigger: the UserPromptSubmit hook hands the prompt to the daemon, which searches in the
background and writes the pending file (ticket 12)."""

import json
import time
import unittest

from test_daemon import wait_for
from test_vector_daemon import FAKE
from test_wanted import NODES, WantedCase, picks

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


if __name__ == "__main__":
    unittest.main()
