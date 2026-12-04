"""Ticket 25: the prune and the removal of a session load ids only for the segments that held it."""

import json
import unittest
from unittest import mock

import harness

harness.use_tantivy()
harness.use_fastembed()

from session_recall.index import indexer, keyword  # noqa: E402
from session_recall.runtime import daemon  # noqa: E402
from session_recall.vector import vectors  # noqa: E402
from owners_fixtures import Case  # noqa: E402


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
