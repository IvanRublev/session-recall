"""The `npx skills add` install: the manifest finds the skill, and setup writes the hooks itself (ticket 15)."""

import json
import os
import re
import unittest
from pathlib import Path

import harness
from harness import REPO
from hook_entries import MARKER, entries
from setup_fixtures import SetupCase, summary, usable_python
from test_daemon import wait_for
from test_hook_delivery import PRE, DeliveryCase, context
from test_interactive import ASK
from test_vector_daemon import FAKE
from test_wanted import NODES, picks

harness.use_tantivy()

from session_recall.install import setup  # noqa: E402

EVENTS = ["SessionStart", "UserPromptSubmit", "PreToolUse", "Stop"]


class ManifestTest(unittest.TestCase):
    def test_the_manifest_points_at_the_skill_folder_the_way_npx_skills_add_reads_it(self):
        manifest = json.loads((REPO / ".claude-plugin" / "plugin.json").read_text())
        paths = manifest["skills"] if isinstance(manifest["skills"], list) else [manifest["skills"]]
        found = []
        for path in paths:
            self.assertTrue(path.startswith("./") and ".." not in Path(path).parts, path)
            for skill in sorted((REPO / path).iterdir()):
                if (skill / "SKILL.md").is_file():
                    found.append(skill)
        self.assertEqual([s.name for s in found], ["session-recall"])
        head = (found[0] / "SKILL.md").read_text().split("---")[1]
        self.assertRegex(head, r"(?m)^name: session-recall$")
        self.assertRegex(head, r"(?m)^description: \S")


class SkillsInstallCase(SetupCase):
    """Setup and the commands as an `npx skills add` user runs them: no CLAUDE_PLUGIN_ROOT, no CLAUDE_PLUGIN_DATA,
    data in the default folder under the home directory."""

    def setUp(self):
        super().setUp()
        self.env.data = self.env.home / ".claude" / "session-recall"
        self.extra.update(CLAUDE_PLUGIN_ROOT=None, CLAUDE_PLUGIN_DATA=None, SESSION_RECALL_DATA=None)

    def skill(self, *args):
        out = self.env.run_skill(*args, **self.extra)
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        return out.stdout


class SetupWithoutPluginTest(SkillsInstallCase):
    def test_setup_writes_the_hooks_and_every_command_works_on_the_default_data_folder(self):
        self.sessions(30)
        out = self.setup_run()
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        self.assertIn("Step 4/5: add hooks", out.stdout)
        self.assertEqual(len(re.findall(r"Hooks: adding ", out.stdout)), 5)
        saved = json.loads((self.env.claude_dir / "settings.json").read_text())
        self.assertEqual(sorted({e for e, _ in entries(saved)}), sorted(EVENTS))
        self.assertTrue(all(MARKER in h["command"] for _, h in entries(saved)))
        self.assertTrue((self.env.data / "setup.json").exists())
        self.assertEqual(summary(out.stdout), (30, 0, 0))
        self.assertIn("[s029]", self.skill("ident29"))
        self.assertRegex(self.skill("index"), r"indexed 0, unchanged 30")
        self.assertTrue(self.skill("status").strip())
        self.assertIn("recall", self.skill("stats").lower())
        again = self.setup_run()
        self.assertEqual(again.returncode, 0, again.stdout + again.stderr)
        after = json.loads((self.env.claude_dir / "settings.json").read_text())
        self.assertEqual(sum(MARKER in h["command"] for _, h in entries(after)), 5)

    def test_under_a_plugin_install_setup_writes_none(self):
        self.sessions(2)
        out = self.setup_run(CLAUDE_PLUGIN_ROOT=str(REPO))
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        self.assertNotIn("hooks", json.loads((self.env.claude_dir / "settings.json").read_text()))


@unittest.skipUnless(usable_python(), "needs a Python 3.9 or newer")
class WrittenHooksTest(DeliveryCase):
    """Interactive recall and delivery through the hooks that setup wrote into settings.json."""

    def setUp(self):
        super().setUp()
        os.environ["CLAUDE_CONFIG_DIR"] = str(self.env.claude_dir)
        self.addCleanup(os.environ.pop, "CLAUDE_CONFIG_DIR")
        os.environ.pop("CLAUDE_PLUGIN_ROOT", None)
        self.assertTrue(setup.hooks(lambda line: None))
        written = json.loads(self.env.settings.read_text())
        self.env.hook_commands = lambda: {
            event: [(h["command"], h.get("async", False)) for g in groups for h in g["hooks"]]
            for event, groups in written["hooks"].items()
        }
        plain = self.env.env
        self.env.env = lambda **extra: plain(**dict(extra, CLAUDE_PLUGIN_ROOT=None))

    def test_a_typed_prompt_is_recalled_and_delivered_at_the_next_tool_call(self):
        self.fake.can(picks("s0n0"), match=NODES)
        self.start(**FAKE)
        self.old_session()
        self.prompt()
        wait_for(lambda: self.pending().exists())
        text = context(self.pre(), PRE)
        self.assertIn('for "%s"' % ASK, text.splitlines()[0])
        self.assertEqual(len(self.delivered()), 1)


if __name__ == "__main__":
    unittest.main()
