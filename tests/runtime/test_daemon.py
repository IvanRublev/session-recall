import json
import os
import signal
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

import test_mirror_index as base
from harness import REPO

try:
    import numpy
except ImportError:
    numpy = None

SRC = str(REPO / "src")
VERSION = json.loads((REPO / ".claude-plugin" / "plugin.json").read_text())["version"]


def wait_for(condition, seconds=20):
    deadline = time.time() + seconds
    while time.time() < deadline:
        value = condition()
        if value:
            return value
        time.sleep(0.1)
    raise AssertionError("condition not met in %d s" % seconds)


class DaemonCase(base.IndexCase):
    def run_py(self, code, **extra):
        return subprocess.run(
            [str(self.env.venv_python), "-c", "import sys; sys.path.insert(0, %r)\n%s" % (SRC, code)],
            capture_output=True,
            text=True,
            env=self.env.env(**extra),
        )

    def ask(self, op="version", **extra):
        """The daemon's reply to `op`, or None when no daemon answers."""
        out = self.run_py("from session_recall.runtime import ipc; print(ipc.call(%r))" % op, **extra)
        return eval(out.stdout) if out.returncode == 0 else None

    def hook(self, **extra):
        out = self.env.run_hook("SessionStart", {}, **extra)
        self.assertEqual((out.returncode, out.stdout), (0, ""))

    def start(self, **extra):
        self.hook(**extra)
        return wait_for(lambda: self.ask(**extra))

    def daemons(self):
        listing = subprocess.run(["ps", "-axo", "command"], capture_output=True, text=True).stdout
        return [
            line
            for line in listing.splitlines()
            if "session_recall.runtime.daemon" in line and str(self.env.data) in line
        ]

    def kill(self, reply):
        os.kill(reply["pid"], signal.SIGKILL)
        wait_for(lambda: self.ask() is None)


class AddressTest(DaemonCase):
    def test_socket_is_mode_0600_in_the_data_folder_and_serves_explicit_index_and_search(self):
        self.write("s1", [base.user("u1", "alpha prompt", base.at(0)), base.user("u2", "beta prompt", base.at(1))])
        self.assertIn("indexed", self.index("s1"))
        reply = self.ask()
        self.assertEqual(reply["version"], VERSION)
        self.assertEqual(oct((self.env.data / "daemon.sock").stat().st_mode & 0o777), "0o600")
        self.assertEqual(str(reply["pid"]), (self.env.data / "daemon.pid").read_text())
        found = self.env.run_skill("alpha")
        self.assertIn("[s1]", found.stdout)

    def test_long_data_path_puts_the_socket_in_a_private_folder_of_mode_0700(self):
        private = Path(tempfile.mkdtemp(prefix="sr-", dir="/tmp"))
        self.addCleanup(
            lambda: (
                [p.unlink() for p in private.glob("*/*")] or [p.rmdir() for p in private.glob("*")] or private.rmdir()
            )
        )
        self.env.data = self.env.data / ("long" * 30)
        self.env.mark_set_up(tantivy=True)
        extra = {"TMPDIR": str(private), "XDG_RUNTIME_DIR": None}
        self.start(**extra)
        sockets = list(private.glob("session-recall-*/daemon-*.sock"))
        self.assertEqual(len(sockets), 1)
        self.assertEqual(oct(sockets[0].parent.stat().st_mode & 0o777), "0o700")
        self.assertFalse((self.env.data / "daemon.sock").exists())

    @unittest.skipUnless(sys.platform.startswith("linux"), "XDG_RUNTIME_DIR applies on Linux only")
    def test_long_data_path_uses_xdg_runtime_dir_on_linux(self):
        runtime = Path(tempfile.mkdtemp(prefix="sr-", dir="/tmp"))
        self.addCleanup(
            lambda: (
                [p.unlink() for p in runtime.glob("*/*")] or [p.rmdir() for p in runtime.glob("*")] or runtime.rmdir()
            )
        )
        self.env.data = self.env.data / ("long" * 30)
        self.env.mark_set_up(tantivy=True)
        self.start(XDG_RUNTIME_DIR=str(runtime))
        self.assertEqual(len(list(runtime.glob("session-recall/daemon-*.sock"))), 1)

    def test_private_folder_with_group_or_other_bits_is_refused(self):
        private = Path(tempfile.mkdtemp(prefix="sr-", dir="/tmp"))
        self.addCleanup(lambda: [p.rmdir() for p in private.glob("*")] or private.rmdir())
        folder = private / ("session-recall-%d" % os.getuid())
        folder.mkdir(mode=0o755)
        folder.chmod(0o755)
        self.env.data = self.env.data / ("long" * 30)
        self.env.mark_set_up(tantivy=True)
        self.hook(TMPDIR=str(private), XDG_RUNTIME_DIR=None)
        time.sleep(2)
        self.assertEqual(list(folder.glob("*")), [])
        self.assertIsNone(self.ask(TMPDIR=str(private), XDG_RUNTIME_DIR=None))
        self.assertEqual(oct(folder.stat().st_mode & 0o777), "0o755")


class TcpTest(DaemonCase):
    def talk(self, request):
        info = json.loads((self.env.data / "daemon.json").read_text())
        with socket.create_connection(("127.0.0.1", info["port"]), 5) as conn:
            conn.sendall((json.dumps(request) + "\n").encode())
            return info, conn.makefile("rb").readline()

    def test_port_and_token_in_daemon_json_and_requests_need_the_token(self):
        self.start(SESSION_RECALL_TEST_TCP="1")
        info, reply = self.talk({"op": "version", "token": None})
        self.assertEqual(len(bytes.fromhex(info["token"])), 32)
        self.assertEqual(reply, b"")
        self.assertEqual(self.talk({"op": "version"})[1], b"")
        self.assertEqual(self.talk({"op": "version", "token": "0" * 64})[1], b"")
        self.assertEqual(json.loads(self.talk({"op": "version", "token": info["token"]})[1])["version"], VERSION)
        self.assertEqual(oct((self.env.data / "daemon.json").stat().st_mode & 0o777), "0o600")
        self.assertFalse((self.env.data / "daemon.sock").exists())

    def test_leftover_daemon_json_does_not_block_the_restart(self):
        reply = self.start(SESSION_RECALL_TEST_TCP="1")
        self.kill_tcp(reply)
        self.assertTrue((self.env.data / "daemon.json").exists())
        self.assertNotEqual(self.start(SESSION_RECALL_TEST_TCP="1")["pid"], reply["pid"])

    def kill_tcp(self, reply):
        os.kill(reply["pid"], signal.SIGKILL)
        wait_for(lambda: self.ask(SESSION_RECALL_TEST_TCP="1") is None)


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


class RecoveryTest(DaemonCase):
    def two_prompts(self, sid):
        self.write(
            sid, [base.user(sid + "-1", "alpha prompt", base.at(0)), base.user(sid + "-2", "beta prompt", base.at(1))]
        )

    def restart(self):
        self.ask("exit")
        wait_for(lambda: self.ask() is None)
        self.start()

    def test_folder_without_meta_is_gone_after_restart_and_the_session_is_indexed_again(self):
        self.two_prompts("s1")
        crashed = self.env.run_skill("index", "s1", SESSION_RECALL_TEST_CRASH="before-meta", **base.TZ)
        self.assertEqual(crashed.returncode, 1)
        folder = self.env.data / "sessions" / "s1"
        self.assertTrue((folder / "mirror.md").exists() and not (folder / "meta.json").exists())
        entry = (self.env.data / "sessions.json").read_text()
        self.start()
        self.assertFalse(folder.exists())
        self.assertIn("indexed", self.index("s1"))
        self.assertEqual((self.env.data / "sessions.json").read_text(), entry)
        self.assertTrue((folder / "meta.json").exists())

    def test_kill_after_the_keyword_commit_leaves_one_document_per_message(self):
        self.two_prompts("s1")
        self.env.run_skill("index", "s1", SESSION_RECALL_TEST_CRASH="before-meta", **base.TZ)
        self.start()
        self.index("s1")
        self.assertEqual(
            self.run_py("from session_recall.index import keyword; print(keyword.doc_count())").stdout.strip(), "2"
        )

    def test_keyword_documents_of_sessions_missing_from_sessions_json_are_deleted(self):
        self.two_prompts("s1")
        self.index("s1")
        self.ask("exit")
        wait_for(lambda: self.ask() is None)
        (self.env.data / "sessions.json").write_text("{}")
        self.start()
        self.assertEqual(
            self.run_py("from session_recall.index import keyword; print(keyword.doc_count())").stdout.strip(), "0"
        )

    def test_missing_sessions_json_does_not_wipe_the_keyword_index(self):
        self.two_prompts("s1")
        self.index("s1")
        self.ask("exit")
        wait_for(lambda: self.ask() is None)
        (self.env.data / "sessions.json").unlink()
        self.start()
        self.assertEqual(
            self.run_py("from session_recall.index import keyword; print(keyword.doc_count())").stdout.strip(), "2"
        )

    def test_running_markers_are_deleted_and_results_stay(self):
        pending = self.env.data / "pending"
        pending.mkdir(parents=True)
        (pending / "a.running").write_text("")
        (pending / "a.json").write_text("{}")
        self.start()
        self.assertEqual(sorted(p.name for p in pending.iterdir()), ["a.json"])

    @unittest.skipIf(numpy is None, "numpy is not installed here")
    def test_vector_rows_of_sessions_missing_from_sessions_json_are_dropped(self):
        from session_recall.vector import vectors

        root = Path(tempfile.mkdtemp(prefix="sr-vec-"))
        self.addCleanup(
            lambda: [p.unlink() for p in (root / "vectors").iterdir()] or (root / "vectors").rmdir() or root.rmdir()
        )
        (root / "vectors").mkdir()
        numpy.save(str(root / "vectors" / "chunks-000.npy"), numpy.arange(12, dtype="float32").reshape(4, 3))
        numpy.save(str(root / "vectors" / "chunks-000.ids.npy"), numpy.array([[0, 1], [1, 2], [0, 3], [2, 4]]))
        vectors.prune(root, {0, 2})
        self.assertEqual(numpy.load(str(root / "vectors" / "chunks-000.ids.npy")).tolist(), [[0, 1], [0, 3], [2, 4]])
        self.assertEqual(
            numpy.load(str(root / "vectors" / "chunks-000.npy")).tolist(), [[0, 1, 2], [6, 7, 8], [9, 10, 11]]
        )


if __name__ == "__main__":
    unittest.main()
