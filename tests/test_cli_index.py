"""Ticket 20: the index flags of the command line and the skill's text about them."""

import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import harness

harness.use_tantivy()

from session_recall import cli  # noqa: E402


class FlagTest(unittest.TestCase):
    def setUp(self):  # cli.main reads the markers of the data folder: keep the real one out of it
        data = tempfile.mkdtemp(prefix="session-recall-flags-")
        self.addCleanup(shutil.rmtree, data, ignore_errors=True)
        env = mock.patch.dict(os.environ, {"SESSION_RECALL_DATA": data})
        env.start()
        self.addCleanup(env.stop)

    def run_cli(self, *argv):
        sent = []

        def stream(op, timeout=None, **args):
            sent.append((op, args))
            yield {"output": "ok", "code": 0}

        with (
            mock.patch.object(cli.ipc, "ensure", return_value=True),
            mock.patch.object(cli.ipc, "stream", stream),
            mock.patch("builtins.print"),
        ):
            code = cli.main(list(argv))
        return code, sent

    def test_flags_set_the_mode_and_capped_is_the_default(self):
        self.assertEqual(self.run_cli("index")[1], [("index", {"target": None, "mode": "capped", "progress": True})])
        self.assertEqual(
            self.run_cli("index", "--full", "30d")[1], [("index", {"target": "30d", "mode": "full", "progress": True})]
        )
        self.assertEqual(
            self.run_cli("index", "2026-11", "--capped")[1],
            [("index", {"target": "2026-11", "mode": "capped", "progress": True})],
        )
        self.assertEqual(
            self.run_cli("index", "abc-123")[1], [("index", {"target": "abc-123", "mode": "capped", "progress": True})]
        )

    def test_progress_parts_print_a_line_and_fill_the_status_file(self):
        parts = [
            {"done": 1, "total": 4, "mtime": 1.7e9, "sid": "a", "status": "indexed", "error": None, "more": True},
            {"done": 4, "total": 4, "mtime": 1.6e9, "sid": "b", "status": "unchanged", "error": None, "more": True},
            {"output": "indexed 1, unchanged 3, skipped 0", "code": 0},
        ]
        status = Path(tempfile.mkdtemp(prefix="session-recall-status-")) / "index.status"
        self.addCleanup(shutil.rmtree, str(status.parent), ignore_errors=True)
        printed, midway = [], []

        def stream(*a, **k):
            for part in parts:
                if "output" in part:
                    midway.append(status.read_text())
                yield part

        with (
            mock.patch.object(cli.ipc, "ensure", return_value=True),
            mock.patch.object(cli.ipc, "stream", stream),
            mock.patch.dict(os.environ, {"SESSION_RECALL_INDEX_STATUS": str(status)}),
            mock.patch("builtins.print", lambda *a, **k: printed.append(a[0] if a else "")),
        ):
            self.assertEqual(cli.main(["index", "--full"]), 0)
        self.assertEqual([p for p in printed if "sessions ·" in p].__len__(), 2)
        self.assertIn("4/4 sessions", midway[0])
        self.assertIn("indexed 1, unchanged 3, skipped 0", printed[-2])
        self.assertTrue(printed[-1].startswith("Indexing finished. Search your earlier sessions now"))
        self.assertIn("Indexing finished.", status.read_text())

    def test_two_flags_are_refused(self):
        code, sent = self.run_cli("index", "--full", "--capped")
        self.assertEqual((code, sent), (1, []))


class SkillTest(unittest.TestCase):
    def test_the_skill_asks_the_load_then_whether_to_monitor(self):
        text = (harness.REPO / "skills" / "session-recall" / "SKILL.md").read_text()
        step = text[text.index("For `index` with") :]
        for want in (
            "`30% load`",
            "`100% load`",
            "--capped",
            "--full",
            "SESSION_RECALL_INDEX_STATUS",
            "Monitor",
            "run_in_background",
            "session id",
        ):
            self.assertIn(want, step)
        for gone in ("--measure", "`1x`", "speed"):
            self.assertNotIn(gone, step)


if __name__ == "__main__":
    unittest.main()
