import json
import os
import signal
import subprocess
import time
import unittest

from daemon_fixtures import SRC, VERSION, DaemonCase, wait_for


class StartTest(DaemonCase):
    def test_hook_that_cannot_connect_starts_a_daemon_in_the_background(self):
        self.assertIsNone(self.ask())
        self.hook()
        self.assertEqual(wait_for(self.ask)["version"], VERSION)

    def test_two_hooks_at_once_give_one_daemon(self):
        command = self.env.hook_commands()["SessionStart"][0][0]
        procs = [
            subprocess.Popen(
                ["/bin/sh", "-c", command], stdin=subprocess.PIPE, stdout=subprocess.PIPE, env=self.env.env()
            )
            for _ in range(2)
        ]
        for proc in procs:
            proc.communicate(b"{}")
        wait_for(self.ask)
        time.sleep(1.5)
        self.assertEqual(len(self.daemons()), 1, self.daemons())

    def test_leftover_socket_file_from_a_killed_daemon_does_not_block_the_restart(self):
        reply = self.start()
        self.kill(reply)
        self.assertTrue((self.env.data / "daemon.sock").exists())
        self.assertNotEqual(self.start()["pid"], reply["pid"])

    def test_daemon_of_another_version_is_replaced_and_the_hook_injects_nothing(self):
        old = subprocess.Popen(
            [str(self.env.venv_python), "-E", "-s", "-m", "session_recall.runtime.daemon", str(self.env.data)],
            cwd=SRC,
            env=self.env.env(SESSION_RECALL_TEST_VERSION="0.0.1"),
        )
        self.addCleanup(old.kill)
        self.assertEqual(wait_for(self.ask)["version"], "0.0.1")
        self.hook()
        self.assertEqual(
            wait_for(lambda: (self.ask() or {}).get("version") == VERSION and self.ask())["version"], VERSION
        )
        wait_for(lambda: old.poll() is not None)
        time.sleep(1)
        self.assertEqual(len(self.daemons()), 1, self.daemons())


class ExitTest(DaemonCase):
    def stop(self, reply):
        os.kill(reply["pid"], signal.SIGTERM)
        wait_for(lambda: self.daemons() == [])

    def test_daemon_leaves_a_socket_and_pid_file_that_are_not_its_own(self):
        reply = self.start()
        sock, pid = self.env.data / "daemon.sock", self.env.data / "daemon.pid"
        sock.unlink()
        sock.write_text("other socket")
        pid.unlink()
        pid.write_text("999999")
        self.stop(reply)
        self.assertEqual((sock.read_text(), pid.read_text()), ("other socket", "999999"))

    def test_daemon_leaves_a_daemon_json_that_is_not_its_own(self):
        reply = self.start(SESSION_RECALL_TEST_TCP="1")
        info = self.env.data / "daemon.json"
        tmp = self.env.data / "other.tmp"
        tmp.write_text("other port")
        os.replace(str(tmp), str(info))
        self.stop(reply)
        self.assertEqual(info.read_text(), "other port")

    def test_daemon_removes_its_own_socket_and_pid_file(self):
        reply = self.start()
        self.stop(reply)
        self.assertFalse((self.env.data / "daemon.sock").exists())
        self.assertFalse((self.env.data / "daemon.pid").exists())


class IdleTest(DaemonCase):
    def test_daemon_exits_after_the_configured_idle_minutes_with_no_queries(self):
        self.env.data.mkdir(parents=True, exist_ok=True)
        (self.env.data / "config.json").write_text(json.dumps({"daemon_idle_minutes": 0.03}))
        self.start()
        wait_for(lambda: self.ask() is None, 15)
        self.assertEqual(self.daemons(), [])
        self.assertFalse((self.env.data / "daemon.sock").exists())

    def test_default_idle_time_is_5_minutes(self):
        from session_recall.core import config

        self.assertEqual(config.DEFAULTS["daemon_idle_minutes"], 5)


if __name__ == "__main__":
    unittest.main()
