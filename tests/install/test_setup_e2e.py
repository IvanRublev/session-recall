"""`/session-recall setup` end to end: venv, model, retention, the finish record and the keyword index (tickets 05 and 18)."""

import json
import os
import pty
import re
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from datetime import datetime
from pathlib import Path

import test_mirror_index as base
from harness import NOTICE, REPO, Env
from test_daemon import wait_for
from test_setup_model import CONTENTS, Server, manifest


def usable_python():
    """An interpreter setup accepts: Python 3.9 or newer."""
    for candidate in (sys.executable, "/usr/bin/python3", "/usr/local/bin/python3", shutil.which("python3.9")):
        if (
            candidate
            and subprocess.run([candidate, "-c", "import sys; sys.exit(sys.version_info[:2] < (3, 9))"]).returncode == 0
        ):
            return candidate
    return None


def wheels(py):
    """tantivy's wheel for `py`, downloaded once per machine and Python version, so pip needs no index."""
    tag = subprocess.run(
        [py, "-c", "import sys; print('%d%d' % sys.version_info[:2])"], capture_output=True, text=True, check=True
    ).stdout.strip()
    folder = Path(tempfile.gettempdir()) / ("session-recall-test-wheels-tantivy-0.25.1-py" + tag)
    if not list(folder.glob("tantivy-*.whl")):
        subprocess.run(
            [py, "-m", "pip", "download", "-q", "--only-binary=:all:", "-d", str(folder), "tantivy==0.25.1"], check=True
        )
    return folder


def summary(text):
    """(indexed, already indexed, skipped) from the last line of the keyword index step."""
    found = re.search(r"(\d+) indexed, (\d+) already indexed, (\d+) skipped", text)
    return tuple(int(n) for n in found.groups()) if found else None


def start(env, extra):
    """Starts setup in its own process group and returns it after its first progress line."""
    proc = subprocess.Popen(
        ["bash", str(REPO / "scripts" / "skill.sh"), "setup"],
        env=env.env(**extra),
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        start_new_session=True,
    )
    seen = ""
    for line in iter(proc.stdout.readline, ""):
        seen += line
        if re.search(r"\d+/\d+ sessions · reached", line):
            return proc
    raise AssertionError("setup ended before the first progress line:\n" + seen)


@unittest.skipUnless(usable_python(), "needs a Python 3.9 or newer")
class SetupCase(unittest.TestCase):
    def setUp(self):
        self.env = Env()
        self.addCleanup(self.env.close)
        self.py = usable_python()
        self.server = Server(dict(CONTENTS))
        self.addCleanup(self.server.close)
        folder = Path(self.env.data.parent)
        (folder / "requirements.txt").write_text("tantivy==0.25.1\n")
        (folder / "manifest.json").write_text(json.dumps(manifest(CONTENTS)))
        self.extra = {
            "SESSION_RECALL_PYTHON": self.py,
            "SESSION_RECALL_REQUIREMENTS": folder / "requirements.txt",
            "SESSION_RECALL_MODEL_BASE": self.server.url,
            "SESSION_RECALL_MODEL_MANIFEST": folder / "manifest.json",
            "PIP_NO_INDEX": "1",
            "PIP_FIND_LINKS": wheels(self.py),
            "PIP_DISABLE_PIP_VERSION_CHECK": "1",
            "TZ": "Europe/Berlin",
        }

    def setup_run(self, **extra):
        return self.env.run_skill("setup", **dict(self.extra, **extra))

    def sessions(self, count, skipped=0):
        """`count` indexable sessions, one per day, session 0 the newest; `skipped` more with a single prompt."""
        now = time.time()
        for i in range(count + skipped):
            records = [base.user("u%d-1" % i, "prompt one of session %d" % i, base.at(0))]
            if i < count:
                records.append(base.user("u%d-2" % i, "second prompt mentions ident%d" % i, base.at(1)))
            path = self.env.projects / "-proj" / ("s%03d.jsonl" % i)
            path.parent.mkdir(exist_ok=True)
            path.write_text("".join(json.dumps(r) + "\n" for r in records))
            os.utime(str(path), (now - i * 86400, now - i * 86400))

    def day(self, i):
        return time.strftime("%Y-%m-%d", time.localtime(time.time() - i * 86400))


class FullRunTest(SetupCase):
    def test_every_step_prints_what_it_does_and_setup_ends_with_the_finish_record(self):
        self.sessions(230, skipped=3)
        (self.env.claude_dir / "settings.json").write_text(json.dumps({"cleanupPeriodDays": 30, "theme": "dark"}))
        before = time.time()
        out = self.setup_run()
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        text = out.stdout
        self.assertRegex(text, r"Using Python \d+\.\d+: \S*python")
        self.assertIn("tantivy==0.25.1", text)
        self.assertIn("Model source", text)
        self.assertIn("sha256 ok", text)
        self.assertIn("cleanupPeriodDays: 30 -> 9999", text)
        self.assertIn("Now the plugin indexes the previous 233 sessions, newest first.", text)
        self.assertRegex(text, r"━*╸─* 100%% · 233/233 sessions · reached %s" % self.day(232))
        self.assertEqual(summary(text), (230, 0, 3))
        self.assertEqual(
            json.loads((self.env.claude_dir / "settings.json").read_text()),
            {"cleanupPeriodDays": 9999, "theme": "dark"},
        )
        self.assertTrue(self.env.venv_python.exists())
        record = json.loads((self.env.data / "setup.json").read_text())
        finished = datetime.fromisoformat(record["finished"]).timestamp()
        self.assertTrue(before - 5 < finished < time.time() + 5)
        self.assertTrue(re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d[+-]\d\d:\d\d", record["finished"]))

    def test_a_monitor_attached_late_delivers_one_progress_update_per_log_line_and_the_log_holds_every_phase_in_order(
        self,
    ):
        self.sessions(230)
        log = self.env.data.parent / "setup.log"
        status = self.env.data.parent / "setup.status"
        with open(str(log), "w") as sink:
            setup = subprocess.Popen(
                ["bash", str(REPO / "scripts" / "skill.sh"), "setup"],
                env=dict(self.env.env(**self.extra), SESSION_RECALL_SETUP_STATUS=str(status)),
                stdout=sink,
                stderr=subprocess.STDOUT,
                start_new_session=True,
            )
        self.addCleanup(setup.wait)
        wait_for(
            lambda: "Step 1/5" in log.read_text() and "Step 2/5" in log.read_text()
        )  # the first lines are written before the Monitor starts
        skill = (REPO / "skills" / "session-recall" / "SKILL.md").read_text()
        command = (
            re.search(r"`(prev=; while [^`]+ done)`", skill)
            .group(1)
            .replace("<file>", shlex.quote(str(status)))
            .replace("sleep 10", "sleep 0.2")
        )
        monitor = subprocess.Popen(command, shell=True, stdout=subprocess.PIPE, text=True, start_new_session=True)
        self.addCleanup(monitor.wait)
        self.addCleanup(monitor.stdout.close)

        def stop_monitor():
            try:
                os.killpg(monitor.pid, signal.SIGKILL)
            except OSError:  # the group is already gone
                pass

        self.addCleanup(stop_monitor)
        timer = threading.Timer(120, stop_monitor)
        timer.daemon = True
        timer.start()  # tail -f never ends on its own: a setup that dies before its banner must fail the test, not hang it
        self.assertEqual(setup.wait(), 0, log.read_text())
        lines = log.read_text().splitlines()
        events = [
            monitor.stdout.readline().rstrip("\n") for _ in range(2)
        ]  # the first lines, then the tick that sees the banner
        timer.cancel()
        stop_monitor()
        self.assertEqual(events, ["progress update"] * 2)
        short = status.read_text().splitlines()
        self.assertEqual(
            [ln for ln in short if ln.startswith("Step ")],
            [
                "Step 1/5: build Python venv",
                "Step 2/5: download embedding model",
                "Step 3/5: raise retention",
                "Step 4/5: add hooks",
                "Step 5/5: index sessions by keyword",
            ],
        )
        self.assertTrue(short[-1].startswith("Setup finished."), short)
        self.assertRegex(log.read_text(), r"(?m)^━*╸─* \d+% · tantivy package")  # the dependency bar, from the log
        self.assertRegex(log.read_text(), r"(?m)^━{29}╸ 100% · tantivy package$")
        self.assertEqual([ln for ln in short if re.search(r"[━╸]", ln)], [])  # a step line replaces the bar before it
        self.assertEqual([ln for ln in short[1::2]], [""] * len(short[1::2]))  # every line is followed by an empty one
        for detail in (
            "sha256",
            "Hooks: the plugin install registers them",
            "cleanupPeriodDays",
            "Using ",
            "Installed packages",
        ):
            self.assertNotIn(detail, "\n".join(short))
            self.assertIn(detail, log.read_text())
        text = "\n".join(lines)
        self.assertEqual(lines[0], "Step 1/5: build Python venv")
        marks = [
            r"^Step 1/5",
            r"^Step 2/5",
            r"^Model source",
            r"^━*╸─* 100% · \d+/\d+ MB",
            r"^Step 3/5",
            r"^Step 4/5",
            r"^Step 5/5",
            r"^Now the plugin indexes the previous 230 sessions",
            r"^Stop whenever",
            r"━*╸─* 100% · 230/230 sessions",
            r"^Setup finished\. Search your earlier sessions now, for example: /session-recall \S+",
        ]
        at = [next(i for i, ln in enumerate(lines) if re.search(m, ln)) for m in marks]
        self.assertEqual(at, sorted(at), text)
        self.assertEqual(
            lines[-1],
            "Setup finished. Search your earlier sessions now, for example: "
            "/session-recall where did we decide the retention period",
        )
        for step in range(1, 6):
            self.assertEqual(len([ln for ln in lines if ln.startswith("Step %d/5" % step)]), 1)
        self.assertEqual(
            [int(m.group(1)) for ln in lines for m in [re.match(r"━*╸─* (\d+)% · \d+/\d+ MB", ln)] if m],
            list(range(5, 101, 5)),
        )
        bars = [ln for ln in lines if "sessions · reached" in ln]
        self.assertEqual([int(re.search(r" (\d+)% ", ln).group(1)) for ln in bars], list(range(5, 101, 5)))
        self.assertEqual(len(bars), len(set(bars)))
        self.assertEqual(len([ln for ln in lines if ln.startswith("Setup finished")]), 1)

    def test_explicit_search_finds_an_exact_identifier_from_an_old_session(self):
        self.sessions(30)
        self.assertEqual(self.setup_run().returncode, 0)
        found = self.env.run_skill("ident29")
        self.assertIn("[s029]", found.stdout)

    def test_after_setup_session_start_stays_quiet_and_starts_the_daemon(self):
        self.sessions(3)
        self.assertEqual(self.setup_run().returncode, 0)
        out = self.env.run_hook("SessionStart", {})
        self.assertEqual((out.returncode, out.stdout), (0, ""))
        wait_for(lambda: (self.env.data / "daemon.pid").exists())

    def test_a_rerun_skips_every_step_already_done(self):
        self.sessions(12)
        self.setup_run()
        requests = len(self.server.requests)
        finished = (self.env.data / "setup.json").read_text()
        second = self.setup_run()
        self.assertEqual(second.returncode, 0, second.stdout + second.stderr)
        self.assertEqual(len(self.server.requests), requests)
        self.assertIn("already in place", second.stdout)
        self.assertEqual(summary(second.stdout), (0, 12, 0))
        self.assertEqual((self.env.data / "setup.json").read_text(), finished)

    def killed(self, sig, count=400):
        """A setup that got `sig` after its first progress line, with its output and exit code."""
        self.sessions(count)
        proc = start(self.env, self.extra)
        if sig == signal.SIGKILL:
            os.killpg(proc.pid, sig)
        else:
            proc.send_signal(sig)
        text = proc.stdout.read()
        proc.stdout.close()
        return text, proc.wait()

    def status(self):
        return self.env.run_skill("status", TZ="Europe/Berlin").stdout.strip()

    def test_a_setup_killed_halfway_keeps_what_is_indexed_searchable_and_the_gate_open(self):
        self.killed(signal.SIGKILL)
        record = (self.env.data / "setup.json").read_text()
        self.assertTrue(json.loads(record)["finished"])
        self.assertNotIn(NOTICE, self.env.run_hook("SessionStart").stdout)
        count = int(re.match(r"sessions indexed: (\d+)", self.status()).group(1))
        self.assertGreaterEqual(count, 20)  # 5% of 400, and the daemon finished the call in flight
        self.assertIn("[s000]", self.env.run_skill("ident0").stdout)  # newest first: the newest session is in
        pid = int(
            (self.env.data / "daemon.pid").read_text()
        )  # the daemon's startup cleanup removes what has no meta.json
        os.kill(pid, signal.SIGKILL)
        wait_for(lambda: subprocess.run(["kill", "-0", str(pid)], capture_output=True).returncode != 0)
        self.assertTrue(self.status().startswith("sessions indexed:"))
        folders = [f for f in (self.env.data / "sessions").glob("*") if f.is_dir()]
        self.assertTrue(all((f / "meta.json").exists() for f in folders))

    def stopped_by(self, sig):
        text, code = self.killed(sig)
        self.assertNotEqual(code, 0)
        self.assertRegex(
            text,
            r"Setup stopped: [\d,]+ of 400 sessions indexed, reached \d{4}-\d\d-\d\d\. "
            r"Run /session-recall setup or /session-recall index to continue\.",
        )
        self.assertNotIn("Setup finished", text)

    def test_a_setup_stopped_by_sigterm_says_how_far_it_got_and_how_to_continue(self):
        self.stopped_by(signal.SIGTERM)

    def test_a_setup_stopped_by_sigint_says_how_far_it_got_and_how_to_continue(self):
        self.stopped_by(signal.SIGINT)

    def test_a_rerun_after_a_stop_indexes_only_the_sessions_left_and_keeps_the_finish_record(self):
        self.killed(signal.SIGTERM)
        record = (self.env.data / "setup.json").read_text()
        second = self.setup_run()
        self.assertEqual(second.returncode, 0, second.stdout + second.stderr)
        self.assertIn("already in place", second.stdout)
        left, done, _ = summary(second.stdout)
        self.assertGreaterEqual(done, 20)
        self.assertEqual(done + left, 400)
        self.assertIn("Setup finished", second.stdout)
        self.assertEqual((self.env.data / "setup.json").read_text(), record)

    def test_the_index_command_after_a_stop_indexes_only_the_sessions_left(self):
        self.killed(signal.SIGTERM)
        out = self.env.run_skill("index", TZ="Europe/Berlin").stdout
        match = re.search(r"indexed (\d+), unchanged (\d+)", out)
        self.assertEqual(int(match.group(1)) + int(match.group(2)), 400)
        self.assertGreaterEqual(int(match.group(2)), 20)

    def test_the_finish_record_exists_while_the_history_pass_runs(self):
        self.sessions(400)
        proc = start(self.env, self.extra)
        try:
            self.assertTrue((self.env.data / "setup.json").exists())
            self.assertTrue(self.status().startswith("sessions indexed:"))
            self.assertEqual(self.env.run_hook("SessionStart").stdout, "")
        finally:
            proc.send_signal(signal.SIGTERM)
            proc.stdout.read()
            proc.stdout.close()
            proc.wait()

    def test_on_a_terminal_the_progress_is_one_line_redrawn_with_a_carriage_return(self):
        self.sessions(60)
        master, slave = pty.openpty()
        proc = subprocess.Popen(
            ["bash", str(REPO / "scripts" / "skill.sh"), "setup"],
            env=self.env.env(**self.extra),
            stdin=slave,
            stdout=slave,
            stderr=slave,
            close_fds=True,
        )
        os.close(slave)
        chunks = []
        while True:
            try:
                data = os.read(master, 65536)
            except OSError:
                break
            if not data:
                break
            chunks.append(data)
        os.close(master)
        self.assertEqual(proc.wait(), 0)
        text = b"".join(chunks).decode("utf-8")
        pass_text = text[text.index("Stop whenever") : text.index("Keyword index done")]
        self.assertGreaterEqual(pass_text.count("\r"), 60)
        self.assertEqual(
            len([ln for ln in pass_text.split("\n") if "sessions · reached" in ln]), 1
        )  # one line, redrawn (a CR is no line break)

    def test_a_wrong_model_checksum_leaves_no_finish_record_and_the_notice_stays(self):
        self.sessions(3)
        folder = Path(self.env.data.parent)
        wrong = [dict(entry, sha256="0" * 64) for entry in manifest(CONTENTS)]
        (folder / "manifest.json").write_text(json.dumps(wrong))
        out = self.setup_run()
        self.assertNotEqual(out.returncode, 0)
        self.assertFalse((self.env.data / "setup.json").exists())
        self.assertEqual(self.status(), NOTICE)
        self.assertIn(NOTICE, self.env.run_hook("SessionStart").stdout)

    def test_a_settings_file_setup_cannot_update_leaves_no_finish_record(self):
        self.sessions(3)
        (self.env.claude_dir / "settings.json").write_text("not json")
        out = self.setup_run()
        self.assertNotEqual(out.returncode, 0)
        self.assertFalse((self.env.data / "setup.json").exists())
        self.assertEqual(self.status(), NOTICE)


class FallbackTest(SetupCase):
    """The freshest Python whose pip install fails gives way to the next one (design section 8, Python)."""

    def broken(self, folder, name, minor, log="ERROR: No matching distribution found for onnxruntime==1.20.1"):
        """A python 3.<minor> whose venv passes everything except `session_recall.install.deps`, which fails with `log`."""
        path = Path(folder) / name
        path.write_text(
            "#!/bin/sh\n"
            'case "$*" in *sys.exit*) echo 3.%s; exit 0;; esac\n'
            '"%s" "$@" || exit $?\n'
            "for dir; do :; done\n"
            'mv "$dir/bin/python" "$dir/bin/real-python"\n'
            "cat > \"$dir/bin/python\" <<'EOF'\n#!/bin/sh\n"
            'case "$*" in *session_recall.install.deps*) for pip_log; do :; done; echo "%s" > "$pip_log"; exit 1;; esac\n'
            'exec "$(dirname "$0")/real-python" "$@"\nEOF\n'
            'chmod 755 "$dir/bin/python"\n' % (minor, self.py, log)
        )
        path.chmod(0o755)
        return path

    def real(self, folder):
        path = Path(folder) / "python3"  # a wrapper: the real interpreter's own folder need not pass the trust check
        path.write_text('#!/bin/sh\nexec "%s" "$@"\n' % self.py)
        path.chmod(0o755)

    def run_with(self, folder, system="linux"):
        return self.setup_run(
            SESSION_RECALL_PYTHON=None,
            SESSION_RECALL_FIXED_PATHS="/nonexistent/python3",
            SR_PATH=str(folder),
            SR_SYSTEM=system,
        )

    def folder(self):
        folder = self.env.data.parent / "pythons"
        folder.mkdir()
        return folder

    def test_when_the_freshest_python_fails_pip_setup_builds_the_venv_with_the_next_one(self):
        self.sessions(3)
        folder = self.folder()
        self.broken(folder, "python3.99", "99")
        self.real(folder)
        out = self.run_with(folder)
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        self.assertIn("Using Python 3.99: %s/python3.99" % folder, out.stdout)
        self.assertIn("Python 3.99 has no onnxruntime wheel for Linux", out.stdout)
        self.assertIn("No matching distribution found for onnxruntime", out.stdout)  # the pip log tail
        self.assertRegex(out.stdout, r"Trying Python \d+\.\d+: %s/python3" % re.escape(str(folder)))
        self.assertFalse((self.env.data / "venv" / "bin" / "real-python").exists())
        self.assertIn("Setup finished", out.stdout)

    def test_when_every_python_fails_pip_setup_stops_and_names_the_cause(self):
        folder = self.folder()
        self.broken(folder, "python3.99", "99")
        self.broken(folder, "python3.98", "98")
        out = self.run_with(folder, "darwin")
        self.assertNotEqual(out.returncode, 0)
        self.assertRegex(
            out.stdout,
            r"Python 3\.99 has no onnxruntime wheel for (Intel|Apple Silicon) macOS\. "
            r"Install the Command Line Tools \(`xcode-select --install`\) or Python 3\.98 or older\.",
        )
        self.assertIn("Python 3.98 has no onnxruntime wheel", out.stdout)
        self.assertIn("No matching distribution found for onnxruntime", out.stdout)
        self.assertFalse((self.env.data / "setup.json").exists())
        self.assertIn(NOTICE, self.env.run_hook("SessionStart").stdout)

    def test_the_wording_follows_what_failed(self):
        folder = self.folder()
        self.broken(folder, "python3.99", "99", log="ERROR: Could not install packages due to an OSError")
        out = self.run_with(folder)
        self.assertNotEqual(out.returncode, 0)
        self.assertIn("pip failed on Python 3.99", out.stdout)
        self.assertNotIn("wheel for", out.stdout)
        self.assertIn("Could not install packages due to an OSError", out.stdout)


class NoPythonTest(SetupCase):
    def test_it_lists_each_candidate_with_its_rejection_and_the_fix_then_stops(self):
        planted = self.env.data.parent / "planted"
        planted.mkdir(mode=0o775)
        planted.chmod(0o775)
        shutil.copy(self.py, str(planted / "python3"))
        out = self.setup_run(
            SESSION_RECALL_PYTHON=None,
            SESSION_RECALL_FIXED_PATHS="/nonexistent/python3",
            SR_PATH="%s:/nonexistent-bin" % planted,
        )
        self.assertNotEqual(out.returncode, 0)
        text = out.stdout
        self.assertIn("rejected %s/python3: not in a trusted location" % planted, text)
        self.assertIn("rejected /nonexistent/python3: not an executable, non-empty file", text)
        self.assertIn("SESSION_RECALL_PYTHON=/path/to/python3", text)
        self.assertFalse((self.env.data / "setup.json").exists())
        self.assertFalse((self.env.data / "venv").exists())
        self.assertIn(NOTICE, self.env.run_hook("SessionStart").stdout)
        self.assertEqual(self.env.run_hook("Stop", nth=0).stdout, "")

    def test_the_fix_names_the_command_for_each_system(self):
        fake = self.env.data.parent / "fakebin"
        fake.mkdir()
        (fake / "xcode-select").write_text("#!/bin/sh\nexit 1\n")
        (fake / "xcode-select").chmod(0o755)
        path = "%s:%s" % (fake, os.environ["PATH"])
        for system, want in (("darwin", "xcode-select --install"), ("linux", "pyenv or uv"), ("windows", "python.org")):
            out = self.setup_run(
                SESSION_RECALL_PYTHON=None,
                SESSION_RECALL_FIXED_PATHS="/nonexistent/python3",
                SR_PATH="/nonexistent-bin",
                SR_SYSTEM=system,
                PATH=path,
            )
            self.assertIn(want, out.stdout, system)
            self.assertIn("SESSION_RECALL_PYTHON=/path/to/python3", out.stdout)
            self.assertNotEqual(out.returncode, 0)

    def test_a_failing_override_prints_the_ignoring_line(self):
        out = self.setup_run(SESSION_RECALL_PYTHON="/nonexistent/../python3")
        self.assertIn(
            "SESSION_RECALL_PYTHON=/nonexistent/../python3 is not Python 3.9 or newer, ignoring it", out.stdout
        )


if __name__ == "__main__":
    unittest.main()
