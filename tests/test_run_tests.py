"""The test runner prints each file's line as the file finishes and keeps its summary and exit code."""

import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

RUNNER = Path(__file__).resolve().parent / "run_tests.py"
PASS = "import unittest\nclass T(unittest.TestCase):\n    def test_a(self):\n        %s\n"


class RunnerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        tests = self.tmp / "tests"
        tests.mkdir()
        shutil.copy(RUNNER, tests / "run_tests.py")

    def add(self, name, body):
        (self.tmp / "tests" / name).write_text(PASS % body)

    def run_runner(self, *args):
        return subprocess.run(
            [sys.executable, str(self.tmp / "tests" / "run_tests.py"), *args], capture_output=True, text=True
        )

    def test_faster_file_prints_before_slower_one_whatever_the_command_line_order(self):
        marker = self.tmp / "fast-done"  # the slow file waits for the event that the fast file has finished
        self.add(
            "test_slow.py",
            "import time, pathlib\n        p = pathlib.Path(%r)\n"
            "        end = time.time() + 30\n        while not p.exists() and time.time() < end: time.sleep(0.05)\n"
            "        time.sleep(0.5)" % str(marker),
        )
        self.add("test_fast.py", "import pathlib; pathlib.Path(%r).write_text('x')" % str(marker))
        out = self.run_runner("-j", "2", "test_slow.py", "test_fast.py")
        self.assertEqual(out.returncode, 0)
        self.assertLess(out.stdout.index("test_fast.py"), out.stdout.index("test_slow.py"))

    def test_failing_file_prints_fail_line_then_output_and_the_summary(self):
        self.add("test_bad.py", "self.fail('boom')")
        self.add("test_good.py", "pass")
        out = self.run_runner("test_bad.py", "test_good.py")
        self.assertEqual(out.returncode, 1)
        self.assertRegex(out.stdout, r"FAIL test_bad\.py: ")
        self.assertIn("AssertionError: boom", out.stdout)
        self.assertTrue(out.stdout.rstrip().endswith("1 of 2 files failed"))

    def test_all_passing_ends_with_summary_and_exit_0(self):
        self.add("test_one.py", "pass")
        self.add("test_two.py", "pass")
        out = self.run_runner()
        self.assertEqual(out.returncode, 0)
        self.assertTrue(out.stdout.rstrip().endswith("all 2 files passed"))


if __name__ == "__main__":
    unittest.main()
