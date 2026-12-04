"""A `/session-recall setup` run against a local model server and a pip index-free venv, shared by the setup end-to-end tests."""

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

import test_mirror_index as base
from harness import REPO, Env
from model_server import CONTENTS, Server, manifest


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

    def status(self):
        return self.env.run_skill("status", TZ="Europe/Berlin").stdout.strip()
