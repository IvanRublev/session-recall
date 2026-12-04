"""Ticket 25: each vector segment keeps `chunks-NNN.owners.json`, so the startup prune loads ids only for stale segments."""

import json
import os
import subprocess
import sys
import unittest
from unittest import mock

import harness

harness.use_tantivy()
harness.use_fastembed()

import numpy  # noqa: E402

from session_recall.index import indexer, keyword  # noqa: E402
from session_recall.runtime import daemon  # noqa: E402
from session_recall.vector import vectors  # noqa: E402
from test_vector_store import StoreCase, unit  # noqa: E402


class Case(StoreCase):
    def folder(self):
        return self.data / "vectors"

    def owners(self, number):
        return json.loads((self.folder() / ("chunks-%03d.owners.json" % number)).read_text())

    def listed(self):
        return {p.name: p.read_bytes() for p in self.folder().iterdir()}

    def segment(self, *sessions):
        vectors.append(
            self.data,
            numpy.array([[s, 1, i + 1, 0] for i, s in enumerate(sessions)]),
            numpy.array([unit(i) for i in range(len(sessions))]),
        )

    def sixty_six(self):
        for idx in range(66):
            self.segment(idx)

    def no_load(self):
        return mock.patch.object(vectors, "_load_ids", side_effect=AssertionError("loaded an ids file"))

    def loads(self):
        """Patches the ids loader of `prune` and `_keep_rows` to count; `named(mocked)` lists the files it loaded."""
        return mock.patch.object(vectors, "_load_ids", wraps=vectors._load_ids)

    @staticmethod
    def named(mocked):
        return sorted(call.args[0].name for call in mocked.call_args_list)

    def crash(self, point, code):
        """Runs `code` in a process that exits with 9 at the crash seam `point`."""
        paths = [str(harness.REPO / "src"), str(harness._fastembed_dir())]
        killed = subprocess.run(
            [sys.executable, "-c", "import numpy\nfrom session_recall.vector import vectors\n" + code],
            env=dict(os.environ, PYTHONPATH=os.pathsep.join(paths), SESSION_RECALL_TEST_CRASH=point),
        )
        self.assertEqual(killed.returncode, 9)

    def rows(self):
        """Every id row of every segment, sorted."""
        stacked = [numpy.load(str(i)) for _, i in vectors._segments(self.data)]
        return sorted(map(tuple, numpy.concatenate(stacked).tolist())) if stacked else []


class PruneTest(Case):
    def test_prune_loads_no_ids_file_when_every_owner_is_wanted(self):
        self.sixty_six()
        with self.no_load():
            vectors.prune(self.data, set(range(66)))
        self.assertEqual(len(vectors._segments(self.data)), 66)

    def test_prune_rewrites_only_the_segments_that_held_the_removed_session(self):
        for sessions in ([0, 1], [2], [1, 1, 3], [3, 4], [1]):
            self.segment(*sessions)
        before = self.listed()
        vectors.prune(self.data, {0, 2, 3, 4})
        after = self.listed()
        changed = {n for n in before if before[n] != after.get(n)}
        self.assertEqual(
            changed,
            {"chunks-%03d%s" % (n, s) for n in (0, 2, 4) for s in (".npy", ".ids.npy")}
            | {"chunks-%03d.owners.json" % n for n in (0, 2, 4)},
        )
        self.assertEqual([self.owners(n) for n in range(5)], [[0], [2], [3], [3, 4], []])
        self.assertEqual([r[0] for r in self.rows()], [0, 2, 3, 3, 4])

    def test_a_deleted_owners_file_is_loaded_once_and_written_exact(self):
        self.segment(0, 1)
        self.segment(2)
        (self.folder() / "chunks-000.owners.json").unlink()
        with self.loads() as first:
            vectors.prune(self.data, {0, 1, 2})
        self.assertEqual(self.named(first), ["chunks-000.ids.npy"])
        self.assertEqual(self.owners(0), [0, 1])
        with self.no_load():
            vectors.prune(self.data, {0, 1, 2})

    def test_a_garbage_owners_file_is_healed_like_a_missing_one(self):
        for text in ("[1, 2", '[1, "2"]', '{"a": 1}', "[true]", "[1.5]"):
            with self.subTest(text=text):
                self.segment(0, 1)
                path = self.folder() / ("chunks-%03d.owners.json" % (len(vectors._segments(self.data)) - 1))
                path.write_text(text)
                with self.loads() as first:
                    vectors.prune(self.data, {0, 1})
                self.assertEqual(self.named(first), [path.name.replace("owners.json", "ids.npy")])
                self.assertEqual(json.loads(path.read_text()), [0, 1])
                with self.no_load():
                    vectors.prune(self.data, {0, 1})

    def test_a_larger_list_is_made_exact_without_rewriting_the_segment(self):
        self.segment(0, 1)
        (self.folder() / "chunks-000.owners.json").write_text("[0, 1, 7]")
        before = {n: b for n, b in self.listed().items() if not n.endswith(".owners.json")}
        vectors.prune(self.data, {0, 1})
        self.assertEqual(self.owners(0), [0, 1])
        self.assertEqual({n: b for n, b in self.listed().items() if not n.endswith(".owners.json")}, before)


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


class RemoveSessionTest(Case):
    def test_remove_session_loads_and_rewrites_only_the_segments_that_held_it(self):
        gone, kept = self.make("s1", ["alpha", "beta"]), self.make("s2", ["gamma", "delta"])
        self.segment(gone, kept)
        self.segment(gone)
        for _ in range(64):
            self.segment(kept)
        before = self.listed()
        with self.loads() as seen:
            indexer.remove_session("s1")
        self.assertEqual(self.named(seen), ["chunks-000.ids.npy", "chunks-001.ids.npy"])
        after = self.listed()
        self.assertEqual({n[:10] for n in before if before[n] != after.get(n)}, {"chunks-000", "chunks-001"})
        self.assertEqual((self.owners(0), self.owners(1)), ([kept], []))


class RecoverTest(Case):
    def test_recover_with_no_stale_session_reads_no_document_and_no_ids_file(self):
        idx = self.make("s1", ["alpha", "beta"])
        self.segment(idx)
        with self.no_load(), mock.patch.object(keyword, "_scan", side_effect=AssertionError("scanned every document")):
            daemon.recover()


if __name__ == "__main__":
    unittest.main()
