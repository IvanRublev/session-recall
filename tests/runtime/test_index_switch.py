"""`/session-recall index off|on|status`: the marker file `index.off` stops the daemon and keeps it down."""

import subprocess
import time
import unittest

import harness
from test_daemon import wait_for
from test_hook_delivery import DeliveryCase
from test_vector_daemon import FAKE

harness.use_tantivy()
harness.use_fastembed()

OFF = (
    "session-recall: indexing is off and the daemon is stopped. Searches and indexing wait for "
    "/session-recall index on."
)
ON = "session-recall: indexing is on."
REFUSED = "session-recall: indexing is off: run /session-recall index on."
USAGE = "Usage: /session-recall index [on|off|status]"


class IndexSwitchCase(DeliveryCase):
    def marker(self):
        return self.env.data / "index.off"

    def index(self, *args):
        return self.env.run_skill("index", *args, **FAKE)


class CommandTest(IndexSwitchCase):
    def test_off_creates_the_marker_stops_the_running_daemon_and_prints_the_notice(self):
        self.start(**FAKE)
        out = self.index("off")
        self.assertEqual((out.returncode, out.stdout.strip(), self.marker().exists()), (0, OFF, True))
        wait_for(lambda: self.ask(**FAKE) is None)
        wait_for(lambda: not self.daemons())

    def test_off_with_no_daemon_running_creates_the_marker_and_starts_none(self):
        out = self.index("off")
        self.assertEqual((out.stdout.strip(), self.marker().exists(), self.daemons()), (OFF, True, []))

    def test_on_removes_the_marker(self):
        self.marker().touch()
        out = self.index("on")
        self.assertEqual((out.returncode, out.stdout.strip(), self.marker().exists()), (0, ON, False))

    def test_status_prints_that_indexing_is_on_and_index_status_is_the_same_command(self):
        out = self.env.run_skill("status", **FAKE).stdout
        self.assertIn("indexing: on\n", out)
        self.assertEqual(self.index("status").stdout, out)
        self.assertFalse(self.marker().exists())

    def test_a_switch_word_with_an_extra_argument_prints_the_usage_and_changes_nothing(self):
        out = self.index("off", "now")
        self.assertEqual((out.returncode, out.stdout.strip(), self.marker().exists()), (1, USAGE, False))

    def test_before_setup_off_prints_the_notice_and_creates_no_marker(self):
        (self.env.data / "setup.json").unlink()
        out = self.index("off")
        self.assertIn("not set up yet", out.stdout)
        self.assertFalse(self.marker().exists())

    def test_on_lets_the_hooks_start_the_daemon_again(self):
        self.marker().touch()
        self.index("on")
        self.start(**FAKE)
        self.assertEqual(len(self.daemons()), 1)


class RefuseTest(IndexSwitchCase):
    def setUp(self):
        super().setUp()
        self.marker().touch()

    def test_a_search_an_index_run_and_status_refuse_and_start_no_daemon(self):
        for args in (("quartz",), ("index",), ("index", "30d"), ("status",), ("index", "status")):
            # a command that waits for the daemon raises TimeoutExpired instead of hanging the run
            out = subprocess.run(
                ["bash", str(harness.REPO / "scripts" / "skill.sh"), *args],
                capture_output=True,
                text=True,
                env=self.env.env(**FAKE),
                timeout=20,
            )
            self.assertEqual((args, out.returncode, out.stdout.strip()), (args, 0, REFUSED))
        self.assertEqual(self.daemons(), [])


class OffTest(IndexSwitchCase):
    def setUp(self):
        super().setUp()
        self.marker().touch()
        self.log = self.count_python()

    def test_every_hook_event_starts_no_python_and_no_daemon(self):
        for event in ("SessionStart", "UserPromptSubmit", "PreToolUse"):
            self.assertEqual(
                self.env.run_hook(event, {"session_id": "cur", "prompt": "a b c d e f g"}, **FAKE).stdout, ""
            )
        self.stop("live")
        self.assertEqual(self.stop_sync().stdout, "")
        time.sleep(1)
        self.assertEqual((self.log.exists(), self.daemons()), (False, []))


if __name__ == "__main__":
    unittest.main()
