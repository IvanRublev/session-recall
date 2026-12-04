"""Ticket 21: a search reads one memory-mapped segment at a time."""

import unittest

import harness

harness.use_tantivy()
harness.use_fastembed()

import numpy  # noqa: E402

from session_recall.vector import vectors  # noqa: E402
from store_fixtures import MemoryMappedCase  # noqa: E402


class MemoryMappedSearchTest(MemoryMappedCase):
    def reference(self, query, session=None):
        """The result of the single stacked matrix."""
        rows = numpy.concatenate([numpy.load(str(v)) for v, _ in vectors._segments(self.data)])
        ids = numpy.concatenate([numpy.load(str(i)) for _, i in vectors._segments(self.data)])
        cosine = rows @ query
        if session is None:
            return {s: float(cosine[ids[:, 0] == s].max()) for s in set(ids[:, 0].tolist())}
        best = {}
        for (_, _, line, start), c in zip(ids[ids[:, 0] == session].tolist(), cosine[ids[:, 0] == session].tolist()):
            if line not in best or c > best[line][0]:
                best[line] = (c, start)
        return best

    def test_scores_and_message_scores_equal_the_stacked_matrix_over_segments_of_different_sizes(self):
        query = self.five_segments()
        found = vectors.scores(self.data, query)
        for session, want in self.reference(query).items():
            self.assertAlmostEqual(found[session], want, places=5)
        self.assertEqual(sorted(found), [0, 1, 2, 3])
        for session in (0, 1, 2, 3):
            want = self.reference(query, session)
            got = vectors.message_scores(self.data, query, session)
            self.assertEqual({k: v[1] for k, v in got.items()}, {k: v[1] for k, v in want.items()})
            for line in want:
                self.assertAlmostEqual(got[line][0], want[line][0], places=5)
        self.assertEqual(vectors.scores(self.data / "none", query), {})

    def test_no_search_stacks_the_segments(self):
        query = self.five_segments()
        real = numpy.concatenate

        def fail(*args, **kwargs):
            raise AssertionError("numpy.concatenate called")

        numpy.concatenate = fail
        try:
            vectors.scores(self.data, query)
            vectors.message_scores(self.data, query, 1)
        finally:
            numpy.concatenate = real

    def test_no_search_holds_more_than_one_segment(self):
        import gc
        import weakref

        query = self.five_segments()
        real, maps = numpy.load, []

        def load(path, *args, **kwargs):
            result = real(path, *args, **kwargs)
            if kwargs.get("mmap_mode") == "r":
                gc.collect()
                self.assertEqual([m() for m in maps if m() is not None], [], "an earlier map is still referenced")
                maps.append(weakref.ref(result))
            return result

        numpy.load = load
        try:
            for call in (lambda: vectors.scores(self.data, query), lambda: vectors.message_scores(self.data, query, 0)):
                maps.clear()
                call()
                self.assertEqual(len(maps), 5)
                gc.collect()
                self.assertEqual([m() for m in maps if m() is not None], [], "a map is left after the search")
        finally:
            numpy.load = real

    def test_an_older_oversized_segment_is_scored_in_slices_of_segment_rows(self):
        self.configure(segment_rows=1000)
        rows = self.rng.normal(size=(3500, 768)).astype("float32")
        ids = numpy.array([[i % 3, i, i, 0] for i in range(3500)])
        (self.data / "vectors").mkdir(parents=True)
        numpy.save(str(self.data / "vectors" / "chunks-000.npy"), rows)
        numpy.save(str(self.data / "vectors" / "chunks-000.ids.npy"), ids)
        query = self.rng.normal(size=768).astype("float32")
        seen, real = [], numpy.load

        class Spy:
            def __init__(self, array):
                self.array = array

            def __len__(self):
                return len(self.array)

            def __getitem__(self, key):
                part = self.array[key]
                seen.append(len(part))
                return part

        numpy.load = lambda path, *a, **k: (
            Spy(real(path, *a, **k)) if k.get("mmap_mode") == "r" else real(path, *a, **k)
        )
        try:
            found = vectors.scores(self.data, query)
            self.assertEqual((max(seen), sum(seen)), (1000, 3500))
            seen.clear()
            got = vectors.message_scores(self.data, query, 1)
            self.assertLessEqual(max(seen), 1000)
        finally:
            numpy.load = real
        for session, want in self.reference(query).items():
            self.assertAlmostEqual(found[session], want, places=5)
        self.assertEqual(len(got), len(self.reference(query, 1)))


if __name__ == "__main__":
    unittest.main()
