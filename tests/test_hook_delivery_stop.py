"""The Stop hook delivers the pending result, waiting for a search in flight, and a search end to end (ticket 13)."""

import json
import threading
import time
import unittest

import harness
from test_daemon import wait_for
from test_hook_delivery import MAYBE, PRE, RESULT, DeliveryCase, context
from test_interactive import ASK
from test_vector_daemon import FAKE
from test_wanted import NODES, picks

harness.use_tantivy()
harness.use_fastembed()

from session_recall import hook  # noqa: E402


class StopHookTest(DeliveryCase):
    def test_nothing_pending_or_running_exits_at_once_without_python(self):
        log = self.count_python()
        started = time.monotonic()
        out = self.stop_sync()
        self.assertEqual((out.stdout, log.exists()), ("", False))
        self.assertLess(time.monotonic() - started, 3)

    def test_stop_hook_active_exits_at_once_and_leaves_the_result(self):
        self.put()
        log = self.count_python()
        out = self.stop_sync(stop_hook_active=True)
        self.assertEqual((out.stdout, self.pending().exists(), log.exists()), ("", True, False))

    def test_a_yes_result_is_claimed_and_stop_additional_context_names_its_file(self):
        self.put()
        out = self.stop_sync(stop_hook_active=False)
        self.assertEqual((self.pending().exists(), len(self.delivered())), (False, 1))
        path = self.delivered()[0]
        self.assertEqual(context(out, "Stop"), hook.STOP_NOTE % path)
        self.assertEqual(json.loads(path.read_text())["text"], RESULT["text"])

    def test_a_maybe_only_result_is_not_delivered_and_stays_pending(self):
        self.put(MAYBE)
        out = self.stop_sync()
        self.assertEqual((out.stdout, self.pending().exists(), self.delivered()), ("", True, []))

    def test_it_waits_for_a_search_in_flight_and_delivers_what_appears(self):
        self.running().parent.mkdir(parents=True)
        self.running().write_text("")

        def finish():
            time.sleep(1)
            self.put()
            self.running().unlink()

        threading.Thread(target=finish).start()
        out = self.stop_sync()
        self.assertEqual(context(out, "Stop"), hook.STOP_NOTE % self.delivered()[0])

    def test_a_search_that_ends_without_a_result_exits_at_once(self):
        self.running().parent.mkdir(parents=True)
        self.running().write_text("")
        threading.Timer(0.5, self.running().unlink).start()
        started = time.monotonic()
        out = self.stop_sync()
        self.assertEqual(out.stdout, "")
        self.assertLess(time.monotonic() - started, 5)

    def test_the_wait_ends_after_its_limit_when_the_search_never_ends(self):
        self.running().parent.mkdir(parents=True)
        self.running().write_text("")
        self.assertEqual(hook.STOP_WAIT, 15)
        self.assertIsNone(hook.wait_for_result("cur", limit=0.5))


class EndToEndTest(DeliveryCase):
    def test_a_typed_prompt_search_result_is_injected_at_the_next_tool_call(self):
        self.fake.can(picks("s0n0"), match=NODES)
        self.start(**FAKE)
        self.old_session()
        self.prompt()
        wait_for(lambda: self.pending().exists())
        text = context(self.pre(), PRE)
        self.assertIn('for "%s"' % ASK, text.splitlines()[0])
        self.assertEqual(len(self.delivered()), 1)

    def test_the_stop_hook_waits_for_the_search_and_returns_its_yes_result(self):
        self.fake.can(picks("s0n0"), match=NODES)
        self.start(**FAKE)
        self.old_session()
        self.prompt()
        note = context(self.stop_sync(), "Stop")
        self.assertEqual(note, hook.STOP_NOTE % self.delivered()[0])
        self.assertIn('for "%s"' % ASK, json.loads(self.delivered()[0].read_text())["text"].splitlines()[0])
        self.assertFalse(self.pending().exists())

    def test_a_threshold_stop_leaves_the_stop_hook_nothing_to_wait_for(self):
        self.start(**FAKE)
        self.prompt()  # no candidate: the search ends without a result
        wait_for(lambda: not self.running().exists())
        started = time.monotonic()
        self.assertEqual(self.stop_sync().stdout, "")
        self.assertLess(time.monotonic() - started, 3)


if __name__ == "__main__":
    unittest.main()
