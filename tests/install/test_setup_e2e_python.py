"""`/session-recall setup` end to end: the Python fallback when pip fails and the stop when no Python is usable (design section 8, Python)."""

import os
import re
import shutil
import unittest
from pathlib import Path

from harness import NOTICE
from setup_fixtures import SetupCase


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
