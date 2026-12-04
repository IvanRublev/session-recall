"""Fake interpreters and a bash runner for the search in scripts/find_python.sh."""

import os
import subprocess
import tempfile
import unittest
from pathlib import Path

from harness import REPO

FIND = REPO / "scripts" / "find_python.sh"


class PythonSearchCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="session-recall-py-")
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)

    def folder(self, name, mode=0o755):
        path = self.root / name
        path.mkdir(parents=True, exist_ok=True)
        path.chmod(mode)
        return path

    def fake(self, folder, name, minor="9", body=None):
        """A python 3.<minor> that passes the version probe (3.9 or newer, printing its version) or fails it, and answers `--version`."""
        path = Path(folder) / name
        path.write_text(
            body
            if body is not None
            else (
                "#!/bin/sh\n"
                'case "$*" in *sys.exit*) echo 3.%s; exit %s;; esac\n'
                "echo Python 3.%s.0\n" % (minor, "0" if int(minor) >= 9 else "1", minor)
            )
        )
        path.chmod(0o755)
        return path

    def bash(self, script, path=(), **env):
        """Runs `script` after sourcing the search; returns the CompletedProcess."""
        full = dict(os.environ, SR_PATH=os.pathsep.join(map(str, path)))
        for key in [k for k in full if k.startswith("SESSION_RECALL")]:
            del full[key]
        full.update({k: str(v) for k, v in env.items()})
        script = ". %s\n%s" % (FIND, script)
        return subprocess.run(["/bin/bash", "-c", script], capture_output=True, text=True, env=full, cwd=str(self.root))

    def search(self, path=(), fixed=(), pre="", **env):
        """(chosen interpreter words or None, output) of sr_find_python."""
        out = self.bash(
            "SR_FIXED=(%s)\n%s\nsr_find_python; rc=$?\nsr_print_tried all\n"
            'echo "PY=${SR_PY[*]-}"; exit $rc' % (" ".join(map(str, fixed)), pre),
            path,
            **env,
        )
        chosen = [line[3:] for line in out.stdout.splitlines() if line.startswith("PY=")][0]
        return (chosen or None), out.stdout
