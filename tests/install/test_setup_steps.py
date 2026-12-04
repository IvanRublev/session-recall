"""The setup steps that run in the venv, with the daemon replaced by a stub."""

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import harness

harness.use_tantivy()

from session_recall.install import setup  # noqa: E402


def part(number, sid, status, error=None):
    return {"done": number, "mtime": 1_700_000_000 - number, "sid": sid, "status": status, "error": error, "more": True}


class IndexHistoryTest(unittest.TestCase):
    def setUp(self):
        root = Path(tempfile.mkdtemp(prefix="session-recall-steps-"))
        self.addCleanup(__import__("shutil").rmtree, str(root), ignore_errors=True)
        for key, value in {"SESSION_RECALL_DATA": root / "data", "CLAUDE_CONFIG_DIR": root / "claude"}.items():
            os.environ[key] = str(value)
            self.addCleanup(os.environ.pop, key)
        project = root / "claude" / "projects" / "-p"
        project.mkdir(parents=True)
        for i in range(3):
            (project / ("s%d.jsonl" % i)).write_text("{}\n")
        self.lines = []

    def test_a_daemon_that_stops_answering_ends_the_step_with_a_rerun_hint(self):
        with (
            mock.patch.object(setup.ipc, "ensure", return_value=True),
            mock.patch.object(setup.ipc, "stream", side_effect=ConnectionError("gone")),
        ):
            self.assertIsNone(setup.index_history(self.lines.append))
        text = "\n".join(self.lines)
        self.assertIn("stopped answering", text)
        self.assertIn("Run setup again", text)

    def test_one_session_the_daemon_fails_on_is_named_and_skipped_and_the_rest_are_indexed(self):
        parts = [
            part(1, "s2", "indexed"),
            part(2, "s1", "failed", "session-recall: request failed"),
            part(3, "s0", "unchanged"),
            {"output": "indexed 1, unchanged 1, skipped 0, failed 1", "code": 0},
        ]
        with (
            mock.patch.object(setup.ipc, "ensure", return_value=True),
            mock.patch.object(setup.ipc, "stream", return_value=iter(parts)),
        ):
            self.assertEqual(setup.index_history(self.lines.append), (1, 1, 1))
        text = "\n".join(self.lines)
        self.assertRegex(text, r"failed on session s\d: .*request failed")
        self.assertIn("1 indexed, 1 already indexed, 1 skipped", text)

    def test_a_daemon_that_fails_on_every_session_stops_the_step(self):
        with (
            mock.patch.object(setup.ipc, "ensure", return_value=True),
            mock.patch.object(
                setup.ipc,
                "stream",
                side_effect=lambda *a, **k: iter(
                    [part(i, "s%d" % (3 - i), "failed", "session-recall: request failed") for i in (1, 2, 3)]
                    + [{"output": "indexed 0, unchanged 0, skipped 0, failed 3", "code": 0}]
                ),
            ),
        ):
            self.assertIsNone(setup.index_history(self.lines.append))
        self.assertIn("request failed", "\n".join(self.lines))
        self.assertNotIn("done:", "\n".join(self.lines))
        self.assertIn("Run setup again", "\n".join(self.lines))

    def test_finish_writes_an_iso_time_with_a_colon_in_the_offset(self):
        setup.finish()
        record = json.loads((setup.data_dir() / "setup.json").read_text())
        self.assertRegex(record["finished"], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d[+-]\d\d:\d\d$")
        setup.datetime.fromisoformat(record["finished"])


if __name__ == "__main__":
    unittest.main()
