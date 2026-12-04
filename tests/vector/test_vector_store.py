"""Vector segments, the `vectors` flag and the deletion of sessions (ticket 06)."""

import json
import os
import shutil
import unittest

import harness

harness.use_tantivy()
harness.use_fastembed()

import numpy  # noqa: E402

from session_recall.index import indexer  # noqa: E402
from session_recall.vector import vectors  # noqa: E402
from store_fixtures import StoreCase, now_ts, unit  # noqa: E402
from test_mirror_index import user  # noqa: E402


class SegmentTest(StoreCase):
    def test_a_segment_is_a_float32_matrix_next_to_its_int_id_array(self):
        vectors.append(self.data, numpy.array([[0, 1, 1, 0], [0, 1, 2, 40]]), numpy.array([unit(0), unit(1)]))
        vectors.append(self.data, numpy.array([[1, 5, 5, 0]]), numpy.array([unit(2)]))
        self.assertEqual(
            sorted(p.name for p in (self.data / "vectors").iterdir()),
            [
                "chunks-000.ids.npy",
                "chunks-000.npy",
                "chunks-000.owners.json",
                "chunks-001.ids.npy",
                "chunks-001.npy",
                "chunks-001.owners.json",
            ],
        )
        rows = numpy.load(str(self.data / "vectors" / "chunks-000.npy"))
        ids = numpy.load(str(self.data / "vectors" / "chunks-000.ids.npy"))
        self.assertEqual((rows.dtype, rows.shape, ids.shape), (numpy.float32, (2, 768), (2, 4)))
        self.assertEqual(ids[1].tolist(), [0, 1, 2, 40])

    def test_embedded_lines_of_a_session_come_from_every_segment(self):
        self.give_vectors(3, [unit(0)], line=4)
        self.give_vectors(3, [unit(1)], line=9)
        self.give_vectors(4, [unit(2)], line=11)
        self.assertEqual(vectors.lines_of(self.data, 3), {4, 9})
        self.assertEqual(vectors.lines_of(self.data, 7), set())

    def test_the_best_chunk_cosine_of_each_session(self):
        self.give_vectors(0, [unit(0), unit(1)])
        self.give_vectors(1, [unit(2)])
        found = vectors.scores(self.data, unit(1))
        self.assertEqual({k: round(v, 3) for k, v in found.items()}, {0: 1.0, 1: 0.0})

    def test_compaction_drops_empty_segments_and_merges_past_the_limit_into_one(self):
        for idx in range(5):
            self.give_vectors(idx, [unit(idx)])
        vectors.prune(self.data, {0, 1, 2, 3})  # segment 004 is now empty
        vectors.compact(self.data, 64)
        self.assertEqual(len(list((self.data / "vectors").glob("chunks-*.ids.npy"))), 4)
        vectors.compact(self.data, 3)
        self.assertEqual(len(list((self.data / "vectors").glob("chunks-*.ids.npy"))), 1)
        self.assertEqual(sorted(vectors.scores(self.data, unit(0))), [0, 1, 2, 3])


class FlagTest(StoreCase):
    def test_indexing_a_session_whose_rows_are_in_the_store_sets_its_vectors_flag(self):
        idx = self.make("s1", ["alpha", "beta"])
        self.assertFalse(self.meta("s1")["vectors"])
        self.give_vectors(idx, [unit(0)])
        indexer.index_session("s1", force=True)
        self.assertTrue(self.meta("s1")["vectors"])
        shutil.rmtree(str(self.data / "vectors"))
        indexer.index_session("s1", force=True)
        self.assertFalse(self.meta("s1")["vectors"])


class DeletionTest(StoreCase):
    def test_vectors_that_come_back_for_a_deleted_session_are_discarded(self):
        from session_recall.runtime import daemon
        from session_recall.vector import embedder

        idx = self.make("s1", ["alpha", "beta"])
        job = embedder.Job("s1", idx, [(idx, 1, 1, 0)], ["alpha"])
        indexer.remove_session("s1")
        daemon.Daemon().store(job, numpy.array([unit(0)]))
        self.assertFalse((self.data / "vectors").exists())

    def test_vectors_that_come_back_set_the_flag_and_a_reused_session_number_does_not_take_a_stranger_s_rows(self):
        from session_recall.runtime import daemon
        from session_recall.vector import embedder

        idx = self.make("s1", ["alpha", "beta"])
        indexer.remove_session("s1")
        self.assertEqual(self.make("s2", ["gamma", "delta"]), idx)  # the freed number is taken again
        daemon.Daemon().store(embedder.Job("s1", idx, [(idx, 1, 1, 0)], ["alpha"]), numpy.array([unit(0)]))
        self.assertFalse(self.meta("s2")["vectors"])
        daemon.Daemon().store(embedder.Job("s2", idx, [(idx, 1, 1, 0)], ["gamma"]), numpy.array([unit(0)]))
        self.assertTrue(self.meta("s2")["vectors"])

    def test_a_jsonl_deleted_while_it_is_being_indexed_leaves_no_partial_session(self):
        (self.projects / "-proj").mkdir(parents=True)
        path = self.projects / "-proj" / "s1.jsonl"
        path.write_text("".join(json.dumps(user("u%d" % i, "word%d" % i, now_ts(i))) + "\n" for i in range(2)))
        os.environ["SESSION_RECALL_TEST_DELETE_JSONL"] = "before-meta"
        self.addCleanup(os.environ.pop, "SESSION_RECALL_TEST_DELETE_JSONL")
        with self.assertRaises(indexer.SessionNotFound):
            indexer.index_session("s1")
        self.assertEqual(sorted(p.name for p in (self.data / "sessions").glob("*")), [])
        self.assertEqual(json.loads((self.data / "sessions.json").read_text()), {})
        from session_recall.index import keyword

        self.assertEqual(keyword.search("word0"), [])


if __name__ == "__main__":
    unittest.main()
