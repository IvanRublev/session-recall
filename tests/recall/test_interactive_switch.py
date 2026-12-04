"""`/session-recall interactive off|on|status`: the marker file `interactive.off` stops interactive recall (ticket 19)."""

import json
import os
import threading
import time
import unittest
from unittest import mock

import harness
from test_daemon import wait_for
from test_hook_delivery import DeliveryCase, RESULT
from test_interactive import ASK
from test_usage import ledger
from test_vector_daemon import FAKE
from test_wanted import NODES, picks

harness.use_tantivy()
harness.use_fastembed()

from session_recall.runtime import daemon  # noqa: E402
from session_recall.recall import interactive  # noqa: E402

OFF = (
    "session-recall: interactive recall is off. /session-recall <query> still searches earlier sessions. "
    "Turn it on with /session-recall interactive on."
)
ON = "session-recall: interactive recall is on."
STATE_OFF = "session-recall: interactive recall is off."
NOTICE = (
    "session-recall: not set up yet. Run /reload-plugins first if /session-recall is unknown, then /session-recall setup (downloads a 547 MB model from Hugging Face "
    "and indexes your past sessions by keyword)."
)
USAGE = "Usage: /session-recall interactive [on|off|status]"


class SwitchCase(DeliveryCase):
    def marker(self):
        return self.env.data / "interactive.off"

    def interactive(self, *args):
        return self.env.run_skill("interactive", *args, **FAKE)


class OffTest(SwitchCase):
    def test_a_typed_prompt_starts_no_search_and_no_python(self):
        self.fake.can(picks("s0n0"), match=NODES)
        self.start(**FAKE)
        self.old_session()
        self.marker().touch()
        log = self.count_python()
        self.prompt()
        time.sleep(1)
        self.assertEqual(
            (self.running().exists(), self.pending().exists(), log.exists(), ledger(self.env, "recall")),
            (False, False, False, []),
        )
        self.assertEqual(self.asked(), [])

    def test_the_tool_call_and_sync_stop_hooks_print_nothing_start_no_python_and_leave_the_pending_file(self):
        self.put()
        self.marker().touch()
        log = self.count_python()
        self.assertEqual((self.pre().stdout, self.stop_sync().stdout), ("", ""))
        self.assertEqual((self.pending().exists(), log.exists(), self.delivered()), (True, False, []))

    def test_the_prompt_hook_delivers_no_leftover_result(self):
        self.put()
        self.marker().touch()
        self.prompt()
        self.assertEqual((self.pending().exists(), self.delivered()), (True, []))

    def test_the_async_stop_hook_still_indexes_the_new_messages(self):
        self.start(**FAKE)
        self.marker().touch()
        self.write("live", self.talk(["live alpha", "live beta"], sid="live"))
        self.stop("live")
        wait_for(lambda: self.indexed("live"))

    def test_explicit_search_returns_the_same_with_the_marker_as_without(self):
        self.fake.can(picks("s0n0"), match=NODES)
        self.start(**FAKE)
        self.old_session()
        before = self.recall("quartz")
        self.marker().touch()
        self.assertEqual(self.recall("quartz"), before)
        self.assertIn("[old1]", before)


class CommandTest(SwitchCase):
    def test_off_creates_the_marker_clears_every_pending_and_running_file_and_prints_the_notice(self):
        self.put(sid="a")
        self.put(sid="b")
        self.running("a").write_text("")
        out = self.interactive("off")
        self.assertEqual((out.returncode, out.stdout.strip()), (0, OFF))
        self.assertEqual(
            (
                self.marker().exists(),
                self.pending("a").exists(),
                self.pending("b").exists(),
                self.running("a").exists(),
            ),
            (True, False, False, False),
        )

    def test_on_removes_the_marker(self):
        self.marker().touch()
        out = self.interactive("on")
        self.assertEqual((out.returncode, out.stdout.strip(), self.marker().exists()), (0, ON, False))

    def test_status_and_no_argument_print_the_state_and_change_nothing(self):
        for args in (("status",), ()):
            self.assertEqual(self.interactive(*args).stdout.strip(), ON)
            self.assertFalse(self.marker().exists())
        self.marker().touch()
        for args in (("status",), ()):
            self.assertEqual(self.interactive(*args).stdout.strip(), STATE_OFF)
            self.assertTrue(self.marker().exists())

    def test_any_other_argument_prints_the_usage_exits_non_zero_and_leaves_the_marker(self):
        for present in (False, True):
            self.marker().unlink(missing_ok=True)
            if present:
                self.marker().touch()
            out = self.interactive("maybe")
            self.assertEqual((out.returncode, out.stdout.strip(), self.marker().exists()), (1, USAGE, present))
        self.assertEqual(self.interactive("off", "now").returncode, 1)

    def test_the_status_command_has_the_interactive_line(self):
        self.start(**FAKE)
        self.assertEqual(self.env.run_skill("status", **FAKE).stdout.splitlines()[-1], "interactive recall: on")
        self.marker().touch()
        self.assertEqual(self.env.run_skill("status", **FAKE).stdout.splitlines()[-1], "interactive recall: off")

    def test_before_setup_off_prints_the_notice_and_creates_no_marker(self):
        (self.env.data / "setup.json").unlink()
        out = self.interactive("off")
        self.assertEqual((out.stdout.strip(), self.marker().exists()), (NOTICE, False))

    def test_the_marker_survives_a_daemon_restart_and_on_brings_the_search_back(self):
        self.fake.can(picks("s0n0"), match=NODES)
        self.start(**FAKE)
        self.old_session()
        self.interactive("off")
        self.env.stop_daemon()
        wait_for(lambda: self.ask() is None)
        self.start(**FAKE)
        self.assertTrue(self.marker().exists())
        self.prompt()
        time.sleep(1)
        self.assertFalse(self.running().exists() or self.pending().exists())
        self.interactive("on")
        self.prompt()
        wait_for(lambda: self.pending().exists())
        self.assertIn(
            'for "%s"' % ASK, json.loads(self.pre().stdout)["hookSpecificOutput"]["additionalContext"].splitlines()[0]
        )


class InFlightTest(unittest.TestCase):
    def test_a_search_in_flight_when_interactive_goes_off_writes_no_result_and_leaves_no_running_file(self):
        env = harness.Env()
        self.addCleanup(env.close)
        env.mark_set_up(embed=True)
        patch = mock.patch.dict(os.environ, env.env())
        patch.start()
        self.addCleanup(patch.stop)
        release = threading.Event()

        def run(search):
            release.wait(10)
            return RESULT

        d = daemon.Daemon()
        self.addCleanup(d.pool.close)
        with mock.patch.object(interactive.Search, "run", run):
            self.assertEqual(d.recall("cur", ASK, "p1"), {"ok": True})
            running = env.data / "pending" / "cur.running"
            self.assertTrue(running.exists())
            out = env.run_skill("interactive", "off")
            self.assertEqual(out.stdout.strip(), OFF)
            self.assertFalse(running.exists())
            release.set()
            wait_for(lambda: not d.searches)
        self.assertEqual(sorted(p.name for p in (env.data / "pending").glob("*")), [])
        self.assertEqual(d.recall("cur", ASK, "p2"), {"ok": False})  # off: no new search
        self.assertFalse(running.exists())


if __name__ == "__main__":
    unittest.main()
