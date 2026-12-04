"""Ticket 21: `segment_rows` sizes the segments and compaction repacks them."""

import unittest
from pathlib import Path

import harness

harness.use_tantivy()
harness.use_fastembed()

import numpy  # noqa: E402

from session_recall.vector import vectors  # noqa: E402
from store_fixtures import MemoryMappedCase  # noqa: E402


class SegmentRowsTest(MemoryMappedCase):
    def test_an_append_of_more_than_segment_rows_is_written_as_several_segments(self):
        self.configure(segment_rows=100)
        rows = self.rng.normal(size=(250, 768)).astype("float32")
        vectors.append(self.data, numpy.array([[5, i, i, 0] for i in range(250)]), rows)
        sizes = [len(numpy.load(str(i))) for _, i in vectors._segments(self.data)]
        self.assertEqual(sizes, [100, 100, 50])
        self.assertEqual(vectors.lines_of(self.data, 5), set(range(250)))
        self.assertTrue(vectors.has_rows(self.data, 5))
        self.assertEqual(sorted(vectors.message_scores(self.data, rows[0], 5)), list(range(250)))

    def test_segment_rows_defaults_to_32768(self):
        from session_recall.core import config

        self.assertEqual(config.get("segment_rows"), 32768)

    def sizes(self):
        return [len(numpy.load(str(i))) for _, i in vectors._segments(self.data)]

    def fill(self, count, rows):
        """`count` segments of `rows` rows each, every row marked by its running number in the node id."""
        made = 0
        for _ in range(count):
            vectors.append(
                self.data,
                numpy.array([[0, made + n, made + n, 0] for n in range(rows)]),
                self.rng.normal(size=(rows, 768)).astype("float32"),
            )
            made += rows

    def stacked_ids(self):
        return numpy.concatenate([numpy.load(str(i)) for _, i in vectors._segments(self.data)])[:, 1].tolist()

    def test_compaction_repacks_many_small_segments_into_full_ones_and_a_remainder_in_order(self):
        self.configure(segment_rows=32)  # 70 segments of 1,024 rows become 2 of 32,768 and 1 of 6,144
        self.fill(70, 1)
        vectors.compact(self.data, 64)
        self.assertEqual(self.sizes(), [32, 32, 6])
        self.assertEqual(self.stacked_ids(), list(range(70)))

    def test_compaction_leaves_exactly_64_small_segments_alone_and_repacks_65(self):
        self.configure(segment_rows=64)  # 65 segments of 19,968 rows become 39 of 32,768 and 1 of 19,968
        self.fill(64, 39)
        vectors.compact(self.data, 64)
        self.assertEqual(self.sizes(), [39] * 64)
        self.fill(1, 39)
        vectors.compact(self.data, 64)
        self.assertEqual(self.sizes(), [64] * 39 + [39])
        self.assertEqual(sorted(self.stacked_ids()), sorted(list(range(39 * 64)) + list(range(39))))

    def test_compaction_deletes_empty_segments_and_never_touches_full_ones(self):
        self.configure(segment_rows=4)
        self.fill(100, 4)
        self.fill(10, 1)
        full = {v.name: v.stat().st_mtime_ns for v, i in vectors._segments(self.data) if len(numpy.load(str(i))) == 4}
        self.assertEqual(len(full), 100)
        real, loaded = numpy.load, []
        numpy.load = lambda path, *a, **k: loaded.append(Path(path).name) or real(path, *a, **k)
        try:
            vectors.compact(self.data, 64)
        finally:
            numpy.load = real
        self.assertEqual(len(self.sizes()), 110)
        self.assertEqual([n for n in loaded if not n.endswith(".ids.npy")], [])
        self.fill(55, 1)  # 65 small segments
        vectors.compact(self.data, 64)
        after = {
            p.name: p.stat().st_mtime_ns for p in (self.data / "vectors").glob("chunks-*.npy") if "ids" not in p.name
        }
        self.assertEqual({n: t for n, t in after.items() if n in full}, full)
        self.assertEqual(self.sizes(), [4] * 100 + [4] * 16 + [1])
        vectors.prune(self.data, set())  # every row of session 0 goes: the segments are empty
        vectors.compact(self.data, 64)
        self.assertEqual(self.sizes(), [])

    def test_compact_and_prune_run_right_after_a_search(self):
        query = self.five_segments()
        vectors.scores(self.data, query)
        vectors.message_scores(self.data, query, 1)
        vectors.prune(self.data, {0, 1, 2})
        vectors.compact(self.data, 0)
        self.assertEqual(sorted(vectors.scores(self.data, query)), [0, 1, 2])


if __name__ == "__main__":
    unittest.main()
