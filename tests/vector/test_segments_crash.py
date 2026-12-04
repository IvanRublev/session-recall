"""Ticket 25: a kill between the writes of a segment leaves a state the prune and the compaction complete."""

import unittest

import harness

harness.use_tantivy()
harness.use_fastembed()

import numpy  # noqa: E402

from session_recall.vector import vectors  # noqa: E402
from owners_fixtures import Case  # noqa: E402


class CrashTest(Case):
    def test_a_kill_before_the_ids_swap_leaves_a_state_prune_completes_and_append_reuses(self):
        self.segment(0)
        self.crash(
            "owners-before-ids",
            "vectors._write(__import__('pathlib').Path(%r), numpy.array([[3, 1, 1, 0]]), numpy.zeros((1, 768), 'float32'))"
            % str(self.data),
        )
        self.assertTrue((self.folder() / "chunks-001.owners.json").exists())
        self.assertFalse((self.folder() / "chunks-001.ids.npy").exists())
        self.assertEqual(len(vectors._segments(self.data)), 1)
        vectors.prune(self.data, {0})
        self.assertEqual(self.rows(), [(0, 1, 1, 0)])
        self.segment(4, 5)
        self.assertEqual(self.owners(1), [4, 5])
        self.assertEqual(self.rows(), [(0, 1, 1, 0), (4, 1, 1, 0), (5, 1, 2, 0)])

    def test_a_kill_before_the_exact_list_leaves_a_larger_list_the_next_prune_makes_exact(self):
        self.segment(0, 1, 1)
        self.crash(
            "rewrite-before-owners",
            "vectors.prune(__import__('pathlib').Path(%r), {1})" % str(self.data),
        )
        self.assertEqual(self.owners(0), [0, 1])
        self.assertEqual(self.rows(), [(1, 1, 2, 0), (1, 1, 3, 0)])
        before = {n: b for n, b in self.listed().items() if not n.endswith(".owners.json")}
        vectors.prune(self.data, {1})
        self.assertEqual(self.owners(0), [1])
        self.assertEqual({n: b for n, b in self.listed().items() if not n.endswith(".owners.json")}, before)
        with self.no_load():
            vectors.prune(self.data, {1})

    def test_compaction_deletes_what_a_write_that_crashed_before_its_ids_swap_left(self):
        self.segment(0)
        self.segment(1)
        (self.folder() / "chunks-007.owners.json").write_text("[3]")
        numpy.save(str(self.folder() / "chunks-007.npy"), numpy.zeros((1, 768), "float32"))
        before = {n: b for n, b in self.listed().items() if "007" not in n}
        vectors.compact(self.data, 64)
        self.assertEqual(self.listed(), before)

    def test_no_owners_or_vectors_file_is_left_without_its_ids_file(self):
        self.segment(0)
        self.crash(
            "owners-before-ids",
            "vectors._write(__import__('pathlib').Path(%r), numpy.array([[3, 1, 1, 0]]), numpy.zeros((1, 768), 'float32'))"
            % str(self.data),
        )
        vectors.compact(self.data, 64)
        vectors.prune(self.data, {0})
        names = {p.name for p in self.folder().iterdir()}
        for name in names:
            if name.endswith(".owners.json") or (name.endswith(".npy") and ".ids." not in name):
                stem = name.split(".")[0]
                self.assertIn(stem + ".ids.npy", names, name)


if __name__ == "__main__":
    unittest.main()
