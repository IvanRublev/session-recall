"""Progress lines carry box-drawing characters; stdout must take them whatever the console code page (Windows pipes use cp1252)."""

import os
import subprocess
import sys
import unittest
from pathlib import Path

SRC = Path(__file__).resolve().parent.parent / "src"


class StdoutUtf8Test(unittest.TestCase):
    def test_importing_the_package_makes_stdout_utf8(self):
        env = dict(os.environ, PYTHONIOENCODING="cp1252")
        out = subprocess.run(
            [sys.executable, "-s", "-c", "import session_recall; print('━ ·')"],
            cwd=str(SRC),
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        self.assertEqual(out.returncode, 0, out.stderr.decode("utf-8", "replace"))
        self.assertEqual(out.stdout.decode("utf-8").strip(), "━ ·")


if __name__ == "__main__":
    unittest.main()
