"""The dependency install's progress: one line per package, each package an equal part of the bar."""

import re
import sys
import tempfile
import unittest
from pathlib import Path

import harness

sys.path.insert(0, str(harness.REPO / "src"))
from session_recall.install import deps  # noqa: E402
from session_recall.core.progress import Status  # noqa: E402

FAKE_PIP = [
    sys.executable,
    "-c",
    (
        "import sys\n"
        "for name in ('numpy', 'Onnx_Runtime', 'numpy', 'tokenizers'):\n"  # a repeated name counts once
        "    print('Collecting ' + name + '==1.0')\n"
        "print('Installing collected packages: numpy')\n"
    ),
]


class InstallTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="session-recall-deps-")
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.lines = []

    def run_install(self, command=FAKE_PIP, expected=4):
        (self.dir / "status").write_text("Step 1/5: build Python venv\n")
        status = Status(str(self.dir / "status"))
        progress = deps.PackageProgress(self.lines.append, status, expected=expected)
        code = deps.install("req.txt", str(self.dir / "pip.log"), progress, command=command)
        return code, status

    def test_each_package_takes_an_equal_part_of_the_bar_and_the_end_shows_100_percent(self):
        code, _ = self.run_install()
        self.assertEqual(code, 0)
        percents = [int(re.search(r" (\d+)% · ", ln).group(1)) for ln in self.lines]
        self.assertEqual(percents, [22, 45, 67, 100])
        self.assertRegex(self.lines[0], r"^━*╸─* 22% · numpy package · completes in about \d+s$")
        self.assertIn(" · onnx-runtime package", self.lines[1])
        self.assertRegex(self.lines[-1], r"^━{29}╸ 100% · tokenizers package$")

    def test_a_wheel_from_a_local_folder_counts_by_its_package_name(self):
        local = [
            sys.executable,
            "-c",
            "print('Processing /tmp/wheels-tantivy-0.25.1/tantivy-0.25.1-cp39-cp39-macosx_11_0_arm64.whl')",
        ]
        self.run_install(local, expected=1)
        self.assertIn(" · tantivy package", self.lines[0])

    def test_the_whole_pip_output_goes_to_the_log_and_only_the_last_bar_line_to_the_status_file(self):
        _, status = self.run_install()
        self.assertIn("Installing collected packages", (self.dir / "pip.log").read_text())
        self.assertEqual(
            (self.dir / "status").read_text(), "Step 1/5: build Python venv\n\n1/5 " + self.lines[-1] + "\n"
        )

    def test_a_failed_pip_returns_its_code_and_prints_no_100_percent(self):
        failing = [sys.executable, "-c", "print('Collecting numpy==1.0'); raise SystemExit(3)"]
        code, _ = self.run_install(failing)
        self.assertEqual(code, 3)
        self.assertNotIn("100%", "\n".join(self.lines))

    def test_the_last_package_shows_90_percent_and_100_comes_only_when_pip_meets_more_packages_than_expected(self):
        self.run_install(expected=2)
        self.assertEqual([int(re.search(r" (\d+)% · ", ln).group(1)) for ln in self.lines], [45, 90, 90, 100])


if __name__ == "__main__":
    unittest.main()
