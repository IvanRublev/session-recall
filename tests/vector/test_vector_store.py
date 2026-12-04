"""Vector segments, the `vectors` flag and the fusion of vector and keyword ranks (ticket 06)."""

import json
import os
import shutil
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

import harness

harness.use_tantivy()
harness.use_fastembed()

import numpy  # noqa: E402

from session_recall.index import indexer  # noqa: E402
from session_recall.recall import search  # noqa: E402
from session_recall.vector import vectors  # noqa: E402
from test_mirror_index import user  # noqa: E402


def now_ts(minutes=0):
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:") + "%02d.000Z" % minutes


def unit(i):
    row = numpy.zeros(768, dtype="float32")
    row[i] = 1
    return row


class StoreCase(unittest.TestCase):
    def setUp(self):
        root = Path(tempfile.mkdtemp(prefix="session-recall-vectors-"))
        self.addCleanup(shutil.rmtree, str(root), ignore_errors=True)
        for key, value in {
            "SESSION_RECALL_DATA": root / "data",
            "CLAUDE_CONFIG_DIR": root / "claude",
            "SESSION_RECALL_TEST_NO_BIRTHTIME": "1",
        }.items():
            os.environ[key] = str(value)
            self.addCleanup(os.environ.pop, key)
        self.data = root / "data"
        self.projects = root / "claude" / "projects"
        indexer._held.clear()

    def make(self, sid, prompts, project="-proj"):
        """Writes and indexes a session of typed prompts; returns its index number."""
        (self.projects / project).mkdir(parents=True, exist_ok=True)
        records = [user("%s-u%d" % (sid, i), text, now_ts(i)) for i, text in enumerate(prompts)]
        (self.projects / project / (sid + ".jsonl")).write_text("".join(json.dumps(r) + "\n" for r in records))
        indexer.index_session(sid)
        return next(int(i) for i, s in json.loads((self.data / "sessions.json").read_text()).items() if s == sid)

    def meta(self, sid):
        return json.loads((self.data / "sessions" / sid / "meta.json").read_text())

    def give_vectors(self, idx, rows, line=1):
        vectors.append(self.data, numpy.array([[idx, line, line, 0]] * len(rows)), numpy.array(rows))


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


class MemoryMappedSearchTest(StoreCase):
    """Ticket 21: a search reads one memory-mapped segment at a time; `segment_rows` sizes the segments."""

    def setUp(self):
        super().setUp()
        self.rng = numpy.random.default_rng(7)

    def configure(self, **values):
        self.data.mkdir(parents=True, exist_ok=True)
        (self.data / "config.json").write_text(json.dumps(values))

    def segment(self, sessions, lines=None):
        """Appends one segment whose rows belong to `sessions` (one random unit row each); returns its rows and ids."""
        rows = self.rng.normal(size=(len(sessions), 768)).astype("float32")
        rows /= numpy.linalg.norm(rows, axis=1, keepdims=True)
        lines = lines or list(range(1, len(sessions) + 1))
        ids = numpy.array([[s, line, line, 7 * line] for s, line in zip(sessions, lines)])
        vectors.append(self.data, ids, rows)
        return rows, ids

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

    def five_segments(self):
        for sessions in ([0, 1, 1], [1], [2, 0, 0, 3, 1], [3, 3], [0, 2, 2, 2]):
            self.segment(sessions, lines=[1, 2, 3, 4, 5][: len(sessions)])
        return self.rng.normal(size=768).astype("float32")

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


class FusionTest(StoreCase):
    def rank(self, query, query_vector, current="current"):
        (self.projects / "-proj").mkdir(parents=True, exist_ok=True)
        (self.projects / "-proj" / "current.jsonl").write_text("")
        return [sid for _, sid, _ in search.rank(query, current, embed=lambda text: query_vector)]

    def test_the_vector_boost_of_the_current_project_reorders_two_otherwise_equal_sessions(self):
        for sid, project in (("aaa", "-other"), ("bbb", "-proj")):
            idx = self.make(sid, ["same words", "same again"], project)
            self.give_vectors(idx, [unit(0)])
            indexer.index_session(sid, force=True)
        self.assertEqual(self.rank("nomatch", unit(0)), ["bbb", "aaa"])
        self.assertEqual([s for _, s, _ in search.rank("nomatch", None, embed=lambda t: unit(0))], ["aaa", "bbb"])

    def test_a_session_that_only_keyword_search_finds_still_reaches_the_candidates(self):
        for i in range(12):
            idx = self.make("vec%02d" % i, ["crowd %d" % i, "crowd again"])
            self.give_vectors(idx, [unit(0) * (1 - i / 100.0) + unit(1) * (i / 100.0)])
            indexer.index_session("vec%02d" % i, force=True)
        self.make("exact", ["zq7_flange_handler call", "something else"])
        found = self.rank("zq7_flange_handler", unit(0))
        self.assertIn("exact", found)
        self.assertEqual(len(found), 10)

    def test_a_session_found_by_both_lists_ranks_above_one_found_by_one(self):
        both = self.make("both", ["flange handler", "other"])
        self.give_vectors(both, [unit(0)])
        indexer.index_session("both", force=True)
        self.make("kw", ["flange handler", "other"])
        vector_only = self.make("vec", ["unrelated", "other"])
        self.give_vectors(vector_only, [unit(0)])
        indexer.index_session("vec", force=True)
        self.assertEqual(self.rank("flange handler", unit(0))[0], "both")

    def test_sessions_whose_vectors_flag_is_unset_have_no_vector_rank(self):
        idx = self.make("s1", ["alpha", "beta"])
        self.give_vectors(idx, [unit(0)])  # rows in the store but the session was not indexed since
        self.assertEqual(self.rank("nomatch", unit(0)), [])


if __name__ == "__main__":
    unittest.main()
