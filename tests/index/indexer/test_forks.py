import json
import sys
import time
import unittest

from index_case import IndexCase, at, reply, user


class ForkTest(IndexCase):
    def pair(self, original, fork, fork_ts=None):
        shared = [user("p1", "shared one", at(0)), reply("r1", at(1)), user("p2", "shared two", at(2))]
        self.write(original, shared)
        self.write(
            fork,
            [dict(r, **({"timestamp": fork_ts} if fork_ts and i == 0 else {})) for i, r in enumerate(shared)]
            + [user("p3", "fork only", at(5))],
        )

    def node_ids(self, sid):
        return [n["node_id"] for n in self.session(sid, "tree.json")["structure"]]

    def test_tie_without_birth_time_goes_to_the_lower_session_id(self):
        self.pair("aaa", "bbb")
        self.index("bbb", SESSION_RECALL_TEST_NO_BIRTHTIME="1")
        self.assertEqual(self.node_ids("bbb"), ["p1", "p2", "p3"])
        self.index("aaa", SESSION_RECALL_TEST_NO_BIRTHTIME="1")
        self.assertEqual((self.node_ids("aaa"), self.node_ids("bbb")), (["p1", "p2"], ["p3"]))
        self.assertEqual(self.session("bbb", "meta.json")["forked_from"], ["aaa"])
        self.assertEqual(self.session("aaa", "meta.json")["forked_from"], [])

    def test_fork_indexed_second_leaves_shared_nodes_with_the_original(self):
        self.pair("aaa", "bbb")
        self.index("aaa", SESSION_RECALL_TEST_NO_BIRTHTIME="1")
        self.index("bbb", SESSION_RECALL_TEST_NO_BIRTHTIME="1")
        self.assertEqual((self.node_ids("aaa"), self.node_ids("bbb")), (["p1", "p2"], ["p3"]))
        self.assertNotIn("shared", self.session("bbb", "mirror.md"))

    def test_earlier_first_record_wins_over_a_lower_session_id(self):
        self.pair("aaa", "bbb", fork_ts="2026-03-01T09:00:00.000Z")
        for sid in ["aaa", "bbb"]:
            self.index(sid, SESSION_RECALL_TEST_NO_BIRTHTIME="1")
        self.assertEqual((self.node_ids("aaa"), self.node_ids("bbb")), ([], ["p1", "p2", "p3"]))
        self.assertEqual(self.session("aaa", "meta.json")["forked_from"], ["bbb"])

    def test_original_indexed_after_fork_takes_nodes_and_summaries(self):
        self.pair("aaa", "bbb")
        self.index("bbb", SESSION_RECALL_TEST_NO_BIRTHTIME="1")
        tree_path = self.env.data / "sessions" / "bbb" / "tree.json"
        tree = json.loads(tree_path.read_text())
        tree["structure"][1]["summary"] = "summary of p2"
        tree_path.write_text(json.dumps(tree))
        self.index("aaa", SESSION_RECALL_TEST_NO_BIRTHTIME="1")
        aaa = {n["node_id"]: n for n in self.session("aaa", "tree.json")["structure"]}
        self.assertEqual(aaa["p2"]["summary"], "summary of p2")
        self.assertEqual(self.node_ids("bbb"), ["p3"])
        self.assertEqual(self.session("bbb", "meta.json")["forked_from"], ["aaa"])
        self.assertEqual(self.session("bbb", "tree.json")["structure"][0]["mirror_lines"][0], 1)
        self.assertEqual(self.index("bbb"), "bbb unchanged")

    @unittest.skipUnless(sys.platform in ("darwin", "win32"), "needs file birth time")
    def test_older_jsonl_by_birth_time_wins_a_tie(self):
        shared = [user("p1", "shared one", at(0)), reply("r1", at(1)), user("p2", "shared two", at(2))]
        self.write("bbb", shared + [user("p3", "fork only", at(5))])
        time.sleep(0.05)
        self.write("aaa", shared)
        self.index("aaa")
        self.index("bbb")
        self.assertEqual((self.node_ids("aaa"), self.node_ids("bbb")), ([], ["p1", "p2", "p3"]))


if __name__ == "__main__":
    unittest.main()
