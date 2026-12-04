"""Deleting a session hands its nodes to its forks, and an original indexed after its fork takes them back (ticket 11)."""

import json
import os
import subprocess
import sys
import unittest

import harness
from test_vector_store import StoreCase, numpy, unit

from session_recall.index import indexer, keyword
from session_recall.vector import vectors
from test_mirror_index import reply, user, at

LEAD = {"type": "custom-title", "title": "shifts every line of a fork by one"}


class HandOffCase(StoreCase):
    def shared(self):
        return [
            user("p1", "shared one", at(0)),
            reply("answer one", at(1), uuid="r1"),
            user("p2", "shared two", at(2)),
            reply("answer two", at(3), uuid="r2"),
        ]

    def write(self, sid, records):
        (self.projects / "-proj").mkdir(parents=True, exist_ok=True)
        path = self.projects / "-proj" / (sid + ".jsonl")
        path.write_text("".join(json.dumps(r) + "\n" for r in records))
        return path

    def family(self):
        """aaa holds the shared nodes; bbb and ccc fork it, bbb with a leading record so its lines are one higher."""
        original = self.write("aaa", self.shared())
        self.write("bbb", [LEAD] + self.shared() + [user("b3", "bbb only", at(5))])
        self.write("ccc", self.shared() + [user("c3", "ccc only", at(6))])
        return original, [indexer.index_session(s) for s in ("aaa", "bbb", "ccc")]

    def idx(self, sid):
        return indexer.session_index(self.data, sid)

    def rows(self, sid):
        found = []
        for _, ids_file in vectors._segments(self.data):
            found += [tuple(r) for r in numpy.load(str(ids_file)).tolist() if r[0] == self.idx(sid)]
        return sorted(found)

    def holders(self, text):
        return sorted(keyword.search(text))

    def give_aaa_vectors(self):
        rows = [(1, 1, 0), (1, 2, 0), (1, 2, 40), (3, 3, 0), (3, 4, 0)]
        vectors.append(
            self.data, numpy.array([[self.idx("aaa"), *r] for r in rows]), numpy.array([unit(i) for i in range(5)])
        )

    def summarize(self, sid, node_id, text):
        path = self.data / "sessions" / sid / "tree.json"
        tree = json.loads(path.read_text())
        for node in tree["structure"]:
            if node["node_id"] == node_id:
                node["summary"] = text
        path.write_text(json.dumps(tree))

    def node_ids(self, sid):
        return [n["node_id"] for n in json.loads((self.data / "sessions" / sid / "tree.json").read_text())["structure"]]


class DeletionTest(HandOffCase):
    def test_each_shared_node_lives_once_in_the_earliest_fork_with_summary_and_vectors(self):
        original, _ = self.family()
        self.give_aaa_vectors()
        self.summarize("aaa", "p1", "summary of p1")
        original.unlink()
        indexer.remove_session("aaa")

        self.assertEqual((self.node_ids("bbb"), self.node_ids("ccc")), (["p1", "p2", "b3"], ["c3"]))
        tree = json.loads((self.data / "sessions" / "bbb" / "tree.json").read_text())
        self.assertEqual(tree["structure"][0]["summary"], "summary of p1")
        self.assertEqual(self.meta("bbb")["forked_from"], [])
        self.assertEqual(self.meta("ccc")["forked_from"], ["bbb"])
        self.assertEqual([(sid, line) for sid, line, _ in self.holders("shared")], [("bbb", 2), ("bbb", 4)])
        self.assertEqual(
            self.rows("bbb"), [(self.idx("bbb"), *r) for r in [(2, 2, 0), (2, 3, 0), (2, 3, 40), (4, 4, 0), (4, 5, 0)]]
        )
        self.assertTrue(self.meta("bbb")["vectors"])
        self.assertEqual(self.rows("ccc"), [])

    def test_the_session_and_everything_filed_under_it_is_deleted(self):
        original, _ = self.family()
        self.give_aaa_vectors()
        indexer._write_json(self.data / "wanted.json", {"aaa": {"vectors": True, "summaries": True}})
        original.unlink()
        indexer.remove_session("aaa")

        self.assertFalse((self.data / "sessions" / "aaa").exists())
        self.assertNotIn("aaa", json.loads((self.data / "sessions.json").read_text()).values())
        self.assertEqual(indexer.read_wanted(self.data), {})
        self.assertNotIn("aaa", {sid for sid, _, _ in keyword.search("shared one two answer")})
        self.assertEqual([r for r in self.rows("bbb") if r[1] not in (2, 4)], [])

    def test_a_hand_off_run_twice_leaves_one_copy(self):
        original, _ = self.family()
        self.give_aaa_vectors()
        original.unlink()
        indexer._hand_off(self.data, "aaa")
        indexer.remove_session("aaa")

        self.assertEqual(len(self.rows("bbb")), 5)
        self.assertEqual(len(self.holders("shared")), 2)

    def test_a_kill_during_the_copy_then_a_restart_leaves_one_copy(self):
        original, _ = self.family()
        self.give_aaa_vectors()
        original.unlink()
        code = "from session_recall.index import indexer; indexer.remove_session('aaa')"
        paths = [str(harness.REPO / "src"), str(harness._tantivy_dir()), str(harness._fastembed_dir())]
        killed = subprocess.run(
            [sys.executable, "-c", code],
            env=dict(os.environ, PYTHONPATH=os.pathsep.join(paths), SESSION_RECALL_TEST_CRASH="before-meta"),
        )
        self.assertEqual(killed.returncode, 9)
        indexer._held.clear()
        indexer.remove_session("aaa")

        self.assertEqual(len(self.rows("bbb")), 5)
        self.assertEqual(len(self.holders("shared")), 2)
        self.assertEqual(self.node_ids("bbb"), ["p1", "p2", "b3"])


class OriginalAfterForkTest(HandOffCase):
    def test_vectors_and_keyword_documents_of_moved_nodes_go_to_the_original(self):
        self.write("aaa", self.shared())
        self.write("bbb", [LEAD] + self.shared() + [user("b3", "bbb only", at(5))])
        indexer.index_session("bbb")
        rows = [(2, 2, 0), (2, 3, 0), (2, 3, 40), (4, 4, 0), (4, 5, 0), (6, 6, 0)]
        vectors.append(
            self.data, numpy.array([[self.idx("bbb"), *r] for r in rows]), numpy.array([unit(i) for i in range(6)])
        )
        indexer.index_session("aaa")

        self.assertEqual(
            self.rows("aaa"), [(self.idx("aaa"), *r) for r in [(1, 1, 0), (1, 2, 0), (1, 2, 40), (3, 3, 0), (3, 4, 0)]]
        )
        self.assertEqual(self.rows("bbb"), [(self.idx("bbb"), 6, 6, 0)])
        self.assertEqual({sid for sid, _, _ in self.holders("shared")}, {"aaa"})
        self.assertEqual({sid for sid, _, _ in self.holders("bbb")}, {"bbb"})
        self.assertTrue(self.meta("aaa")["vectors"])


if __name__ == "__main__":
    unittest.main()
