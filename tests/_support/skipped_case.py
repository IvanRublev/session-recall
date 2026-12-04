import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import harness
from index_case import at, user

harness.use_tantivy()

from session_recall.runtime import daemon  # noqa: E402
from session_recall.index import indexer  # noqa: E402


class Case(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="session-recall-skipped-"))
        self.addCleanup(shutil.rmtree, str(self.root), ignore_errors=True)
        patch = mock.patch.dict(
            os.environ,
            {
                "CLAUDE_CONFIG_DIR": str(self.root / "claude"),
                "SESSION_RECALL_DATA": str(self.root / "data"),
                "TZ": "Europe/Berlin",
            },
        )
        patch.start()
        self.addCleanup(patch.stop)
        self.projects = self.root / "claude" / "projects" / "-proj"
        self.projects.mkdir(parents=True)
        self.data = self.root / "data"
        self.data.mkdir()
        self.set_finished("2000-01-01T00:00:00+0000")
        indexer._held.clear()
        self.addCleanup(indexer._held.clear)
        patch = mock.patch.object(daemon.Daemon, "queue")  # no embedding model in a unit test
        patch.start()
        self.addCleanup(patch.stop)
        self.d = daemon.Daemon()

    def set_finished(self, stamp):
        (self.data / "setup.json").write_text(json.dumps({"finished": stamp}))

    def write(self, sid, prompts, headless=False, age=0):
        extra = {"entrypoint": "sdk-cli"} if headless else {}
        path = self.projects / (sid + ".jsonl")
        path.write_text(
            "".join(
                json.dumps(user("%s-%d" % (sid, i), "word%d of %s" % (i, sid), at(i), **extra)) + "\n"
                for i in range(prompts)
            )
        )
        if age:
            os.utime(str(path), (path.stat().st_atime - age, path.stat().st_mtime - age))
        return path

    def corpus(self):
        for i in range(3):
            self.write("ok%d" % i, 2)
        for i in range(2):
            self.write("head%d" % i, 3, headless=True)
        for i in range(4):
            self.write("one%d" % i, 1)

    def first(self):
        return self.d.status().splitlines()[0]

    def recorded(self):
        path = self.data / "skipped.json"
        return sorted(json.loads(path.read_text())) if path.exists() else []
