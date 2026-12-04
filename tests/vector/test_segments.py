"""Ticket 25: every written segment lists its owners, and the readers never read the lists."""

import unittest
from unittest import mock

import harness

harness.use_tantivy()
harness.use_fastembed()

import numpy  # noqa: E402

from session_recall.index import indexer  # noqa: E402
from session_recall.runtime import daemon  # noqa: E402
from session_recall.vector import vectors  # noqa: E402
from owners_fixtures import Case  # noqa: E402
from store_fixtures import unit  # noqa: E402


class WriteTest(Case):
    def test_every_appended_segment_lists_exactly_its_session_indexes(self):
        ids = numpy.array([[i // 7000, 1, i, 0] for i in range(100000)])
        vectors.append(self.data, ids, numpy.zeros((100000, 1), "float32"))  # the width of a row is not read here
        found = vectors._segments(self.data)
        self.assertEqual(len(found), 4)
        for number, (_, ids_file) in enumerate(found):
            held = numpy.load(str(ids_file))
            self.assertEqual(self.owners(number), sorted(set(held[:, 0].tolist())))

    def test_compaction_gives_repacked_segments_a_list_and_removes_the_lists_of_deleted_ones(self):
        for idx in range(5):
            self.segment(idx)
        vectors.compact(self.data, 3)
        self.assertEqual(
            sorted(p.name for p in self.folder().iterdir() if "owners" in p.name), ["chunks-005.owners.json"]
        )
        self.assertEqual(self.owners(5), [0, 1, 2, 3, 4])

    def test_compaction_removes_the_list_of_an_empty_segment(self):
        self.segment(0)
        self.segment(1)
        vectors.prune(self.data, {1})
        vectors.compact(self.data, 64)
        self.assertEqual(
            sorted(p.name for p in self.folder().iterdir() if "owners" in p.name), ["chunks-001.owners.json"]
        )

    def test_hand_off_with_move_lists_the_destination_and_leaves_the_rows_the_old_prune_leaves(self):
        self.segment(0, 0, 1)
        self.segment(2)
        vectors.hand_off(self.data, 0, 5, {1: (9, {1: 11, 2: 12})}, True)
        destination = len(vectors._segments(self.data)) - 1
        self.assertEqual(self.owners(destination), [5])
        self.assertEqual(self.owners(0), [1])
        kept = [r for r in self.rows() if r[0] in {1, 5}]
        vectors.prune(self.data, {1, 5})
        self.assertEqual(self.rows(), kept)
        self.assertEqual([r[0] for r in kept], [1, 5, 5])


class SegmentCountTest(Case):
    def test_an_owners_file_without_an_ids_file_is_no_segment(self):
        self.folder().mkdir(parents=True)
        (self.folder() / "chunks-000.owners.json").write_text("[0]")
        self.assertFalse(vectors.exists(self.data))
        self.assertEqual(vectors.scores(self.data, unit(0)), {})

    def test_search_and_the_row_readers_never_read_the_lists(self):
        self.segment(0, 1)
        self.segment(1, 2)
        with mock.patch.object(vectors, "_read_owners", side_effect=AssertionError("read a list")):
            self.assertEqual(sorted(vectors.scores(self.data, unit(0))), [0, 1, 2])
            self.assertEqual(sorted(vectors.message_scores(self.data, unit(0), 1)), [1, 2])
            self.assertEqual(vectors.lines_of(self.data, 1), {1, 2})
            self.assertTrue(vectors.has_rows(self.data, 2))
            vectors.hand_off(self.data, 1, 9, {1: (4, {2: 6})}, False)

    def test_status_counts_are_unchanged_by_the_lists(self):
        idx = self.make("s1", ["alpha", "beta"])
        self.give_vectors(idx, [unit(0)])
        indexer.index_session("s1", force=True)
        with_lists = daemon.Daemon().status()
        for path in self.folder().glob("*.owners.json"):
            path.unlink()
        self.assertIn("with vectors: 1", with_lists)
        self.assertEqual(daemon.Daemon().status(), with_lists)


if __name__ == "__main__":
    unittest.main()
