"""Indexing all history in one daemon: the other sessions' trees are read once, not once per indexed session."""

import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path

import harness
from test_mirror_index import at, reply, user

harness.use_tantivy()

from session_recall.index import indexer  # noqa: E402
from session_recall.index.indexer import store  # noqa: E402


class HoldersCase(unittest.TestCase):
    def setUp(self):
        root = Path(tempfile.mkdtemp(prefix="session-recall-index-"))
        self.addCleanup(shutil.rmtree, str(root), ignore_errors=True)
        for key, value in {
            "SESSION_RECALL_DATA": root / "data",
            "CLAUDE_CONFIG_DIR": root / "claude",
            "SESSION_RECALL_TEST_NO_BIRTHTIME": "1",
        }.items():
            os.environ[key] = str(value)
            self.addCleanup(os.environ.pop, key)
        self.projects = root / "claude" / "projects" / "-proj"
        self.projects.mkdir(parents=True)
        self.data = root / "data"
        indexer._held.clear()
        self.addCleanup(indexer._held.clear)

    def write(self, sid, records):
        (self.projects / (sid + ".jsonl")).write_text("".join(json.dumps(r) + "\n" for r in records))

    def session(self, sid, records):
        self.write(sid, records)
        return indexer.index_session(sid)

    def test_unchanged_trees_of_other_sessions_are_not_read_again(self):
        reads = []
        original = store.read_json
        store.read_json = lambda path, default: (reads.append(path.name), original(path, default))[1]
        self.addCleanup(setattr, store, "read_json", original)
        for i in range(12):
            self.session("s%02d" % i, [user("a%d" % i, "first %d" % i, at(0)), user("b%d" % i, "second %d" % i, at(1))])
        self.assertLessEqual(
            reads.count("tree.json"), 24
        )  # one own tree and one load per session; rereading every tree would take 78

    def test_a_rewritten_tree_replaces_what_was_cached_for_it(self):
        shared = [user("p1", "shared one", at(0)), reply("r", at(1)), user("p2", "shared two", at(2))]
        self.session("bbb", shared + [user("p3", "only b", at(5))])
        self.session("aaa", shared[:3])  # aaa loads bbb's tree into the cache and takes p1, p2 from it
        tree_path = self.data / "sessions" / "bbb" / "tree.json"
        tree = json.loads(tree_path.read_text())
        tree["structure"] = [n for n in tree["structure"] if n["node_id"] != "p3"]
        tree_path.write_text(json.dumps(tree))
        later = [
            dict(r, timestamp=r["timestamp"].replace("10:", "11:"))
            for r in [user("p3", "only b", at(5)), user("p9", "new", at(6))]
        ]
        self.session("ccc", later)
        self.assertEqual(
            [n["node_id"] for n in json.loads((self.data / "sessions" / "ccc" / "tree.json").read_text())["structure"]],
            ["p3", "p9"],
        )


if __name__ == "__main__":
    unittest.main()
