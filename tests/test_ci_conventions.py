"""CI workflows stay in step with the code they run: every smoke phase is a step, and the model cache follows the pin."""

import re
import unittest

from harness import REPO

SMOKE_WORKFLOW = REPO / ".github" / "workflows" / "smoke.yml"
SMOKE_SCRIPT = REPO / "tests" / "smoke_ci.py"


class CiConventionsTest(unittest.TestCase):
    def setUp(self):
        self.workflow = SMOKE_WORKFLOW.read_text()

    def test_every_phase_of_the_smoke_script_is_a_workflow_step(self):
        phases = re.findall(r'\n    "(\w+)": phase_', SMOKE_SCRIPT.read_text())
        self.assertTrue(phases, "no phases found in smoke_ci.py")
        steps = re.findall(r"run: \$\{\{ matrix\.python \}\} tests/smoke_ci\.py (\w+)\n", self.workflow)
        self.assertEqual(sorted(phases), sorted(steps))

    def test_the_model_cache_is_keyed_on_the_pinned_revision(self):
        from session_recall.vector import model

        self.assertIn("actions/cache@", self.workflow)
        self.assertIn("HF_REVISION: %s" % model.REVISION, self.workflow)
        self.assertRegex(self.workflow, r"key: .*\$\{\{ env\.HF_REVISION \}\}")


if __name__ == "__main__":
    unittest.main()
