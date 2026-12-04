import re
import unittest

from harness import REPO

WORKFLOW = REPO / ".github" / "workflows" / "install-reachability.yml"

LINUX = ["manylinux_2_28_%s", "manylinux_2_27_%s", "manylinux2014_%s", "manylinux_2_17_%s"]
TAG_SETS = {
    "win_amd64": ["win_amd64"],
    "linux_x86_64": [t % "x86_64" for t in LINUX],
    "linux_aarch64": [t % "aarch64" for t in LINUX],
    "macos_arm64": ["macosx_14_0_arm64", "macosx_13_0_arm64", "macosx_11_0_arm64", "macosx_11_0_universal2"],
    "macos_x86_64": [
        "macosx_13_0_x86_64",
        "macosx_12_0_x86_64",
        "macosx_11_0_x86_64",
        "macosx_10_15_x86_64",
        "macosx_13_0_universal2",
        "macosx_12_0_universal2",
        "macosx_11_0_universal2",
        "macosx_10_15_universal2",
    ],
}


class ReachabilityWorkflowTest(unittest.TestCase):
    def setUp(self):
        self.assertTrue(WORKFLOW.exists(), "missing %s" % WORKFLOW)
        self.text = WORKFLOW.read_text()

    def test_triggers_push_master_weekly_and_manual(self):
        on = self.text.split("\njobs:")[0]
        self.assertRegex(on, r"push:\s*\n\s+branches:\s*\[\s*master\s*\]")
        self.assertRegex(on, r"schedule:\s*\n\s+- cron: ")
        self.assertRegex(on, r"workflow_dispatch:")

    def test_model_job_downloads_the_pinned_model_on_the_smallest_runner(self):
        job = self.text[self.text.index("  model:") : self.text.index("  wheels:")]
        self.assertRegex(job, r"runs-on: ubuntu-latest")
        self.assertIn("model.download(", job)
        self.assertIn("SESSION_RECALL_DATA", job)
        self.assertIn("e9b6763023c676ca8431644204f50c2b100d9aab", job)
        self.assertIn("onnx/model.onnx", job)
        self.assertIn("147d5aa88c2101237358e17796cf3a227cead1ec304ec34b465bb08e9d952965", job)
        for heavy in ("scripts/setup.sh", "pip install", "setup-python", "macos"):
            self.assertNotIn(heavy, job)

    def test_pip_download_covers_every_platform_tag_set(self):
        self.assertIn("--only-binary=:all:", self.text)
        self.assertIn("--python-version", self.text)
        self.assertIn("requirements.txt", self.text)
        for name, tags in TAG_SETS.items():
            self.assertRegex(self.text, r"%s=\(%s\)" % (name, " ".join(re.escape(t) for t in tags)))

    def test_python_3_9_is_required_and_the_newer_pythons_only_warn(self):
        self.assertRegex(self.text, r"required_versions=\(3\.9\)")
        self.assertRegex(self.text, r"warn_versions=\(3\.12 3\.13 3\.14\)")
        self.assertIn("::warning::", self.text)
        required = self.text[self.text.index("required_versions") : self.text.index("warn_versions")]
        self.assertNotIn("::warning::", required)

    def test_every_pinned_revision_matches_the_code(self):
        from session_recall import model

        self.assertIn(model.REVISION, self.text)
        self.assertIn(model.FILES[0]["sha256"], self.text)


if __name__ == "__main__":
    unittest.main()
