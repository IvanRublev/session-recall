import hashlib
import os
import shutil
import tempfile
import unittest
from pathlib import Path

import harness

harness.use_tantivy()

from session_recall.index import indexer  # noqa: E402

EXAMPLES = harness.REPO / "tests" / "_fixtures" / "examples"


class Case(unittest.TestCase):
    def setUp(self):
        root = Path(tempfile.mkdtemp(prefix="session-recall-workers-"))
        self.addCleanup(shutil.rmtree, str(root), ignore_errors=True)
        self.root = root
        os.environ["CLAUDE_CONFIG_DIR"] = str(root / "claude")
        self.addCleanup(os.environ.pop, "CLAUDE_CONFIG_DIR")
        self.projects = root / "claude" / "projects" / "-proj"
        self.projects.mkdir(parents=True)
        self.use_data("a")
        indexer._held.clear()
        self.addCleanup(indexer._held.clear)

    def use_data(self, name):
        os.environ["SESSION_RECALL_DATA"] = str(self.root / name)
        self.addCleanup(os.environ.pop, "SESSION_RECALL_DATA", None)
        indexer._held.clear()
        return self.root / name

    def corpus(self):
        for path in sorted(EXAMPLES.glob("*.jsonl")):
            shutil.copy2(str(path), str(self.projects / path.name))
        return len(list(self.projects.glob("*.jsonl")))

    def snapshot(self, data):
        return {
            str(p.relative_to(data)): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(data.rglob("*"))
            if p.is_file() and "keyword" not in p.parts and p.name != "usage.jsonl"
        }  # the ledger holds times
