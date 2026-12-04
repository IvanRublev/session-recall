import unittest

from harness import REPO

WORKFLOW = REPO / ".github" / "workflows" / "smoke.yml"
SCRIPT = REPO / "tests" / "smoke_ci.py"
PHASES = ["python", "setup", "search", "hooks", "fallbacks"]


class SmokeWorkflowTest(unittest.TestCase):
    def setUp(self):
        self.assertTrue(WORKFLOW.exists(), "missing %s" % WORKFLOW)
        self.text = WORKFLOW.read_text()

    def test_triggers_push_master_pull_requests_and_manual(self):
        on = self.text.split("\njobs:")[0]
        self.assertRegex(on, r"push:\s*\n\s+branches:\s*\[\s*master\s*\]")
        self.assertRegex(on, r"\n  pull_request:")
        self.assertRegex(on, r"workflow_dispatch:")

    def test_runs_on_both_macos_architectures_linux_and_windows(self):
        for label in ["macos-latest", "macos-15-intel", "ubuntu-24.04", "ubuntu-latest", "windows-latest"]:
            self.assertRegex(self.text, r"- os: %s\n" % label)

    def test_every_step_runs_in_bash_so_windows_uses_git_bash(self):
        self.assertRegex(self.text, r"defaults:\s*\n\s+run:\s*\n\s+shell: bash")
        self.assertNotIn("shell: pwsh", self.text)
        self.assertNotIn("shell: cmd", self.text)

    def test_macos_and_ubuntu_latest_use_the_system_python_and_the_others_get_3_9_from_setup_python(self):
        self.assertRegex(self.text, r"os: macos-latest\n\s+python: /usr/bin/python3\n")
        self.assertRegex(self.text, r"os: macos-15-intel\n\s+python: /usr/bin/python3\n")
        self.assertRegex(self.text, r"os: ubuntu-latest\n\s+python: python3\n\s+setup_python: false\n")
        self.assertRegex(self.text, r"os: ubuntu-24\.04\n\s+python: python\n")
        self.assertRegex(self.text, r"os: windows-latest\n\s+python: python\n")
        self.assertRegex(self.text, r"if: matrix\.setup_python != false\n\s+with:\s*\n\s+python-version: \"3\.9\"")
        self.assertNotIn("runner.os != 'macOS'", self.text)
        self.assertIn("actions/setup-python@", self.text)

    def test_the_model_comes_from_a_cache_keyed_on_the_pinned_revision(self):
        from session_recall import model

        self.assertIn("actions/cache@", self.text)
        self.assertIn("HF_REVISION: %s" % model.REVISION, self.text)
        self.assertRegex(self.text, r"key: .*\$\{\{ env\.HF_REVISION \}\}")

    def test_the_timezone_is_europe_berlin_on_every_runner(self):
        self.assertIn("Europe/Berlin", self.text)
        self.assertIn("W. Europe Standard Time", self.text)
        self.assertIn("tzutil", self.text)

    def test_every_phase_of_the_smoke_script_is_a_step(self):
        self.assertTrue(SCRIPT.exists())
        for phase in PHASES:
            self.assertRegex(self.text, r"run: \$\{\{ matrix\.python \}\} tests/smoke_ci\.py %s\n" % phase)
            self.assertRegex(SCRIPT.read_text(), r"\n    \"%s\": " % phase)


if __name__ == "__main__":
    unittest.main()
