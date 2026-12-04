"""The best message inside a session or node, and the text window of a stand-in (ticket 08, design section 6.1)."""

import os
import tempfile
import unittest
from pathlib import Path

import harness

harness.use_tantivy()
harness.use_fastembed()

import numpy  # noqa: E402

import json  # noqa: E402

from session_recall.recall import explicit, scope  # noqa: E402
from session_recall.index import mirror  # noqa: E402
from session_recall.vector import vectors  # noqa: E402


def unit(*row):
    row = numpy.array(row, dtype="float32")
    return row / numpy.linalg.norm(row)


class Query:
    def __init__(self, hits, vector=None, text="query"):
        self.hits, self.vector, self.text = {"sa": hits}, vector, text


class ScopeCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.old = os.environ.get("SESSION_RECALL_DATA")
        os.environ["SESSION_RECALL_DATA"] = self.tmp.name
        self.addCleanup(
            lambda: (
                os.environ.pop("SESSION_RECALL_DATA")
                if self.old is None
                else os.environ.update(SESSION_RECALL_DATA=self.old)
            )
        )
        (Path(self.tmp.name) / "sessions.json").write_text('{"0": "sa"}')

    def session(self, cosines, vectors_flag=True, starts=None):
        """Session `sa` whose messages, JSONL line -> chunk cosine to the query vector unit(1, 0)."""
        if cosines:
            rows = numpy.array([unit(c, (1 - c * c) ** 0.5) for c in cosines.values()])
            ids = numpy.array([[0, 1, line, (starts or {}).get(line, 0)] for line in cosines])
            vectors.append(Path(self.tmp.name), ids, rows)
        return scope.Session("sa", {"vectors": vectors_flag, "project": "p", "jsonl": "x"})

    def best(self, hits, cosines, lines, **kw):
        found = scope.best_message(Query(hits, unit(1, 0)), self.session(cosines, **kw), set(lines))
        return found[0] if found else None


class BestMessageTest(ScopeCase):
    def test_a_message_ranked_first_by_both_lists_wins(self):
        self.assertEqual(self.best([(5, 9.0), (6, 3.0)], {5: 0.9, 6: 0.5, 7: 0.1}, [5, 6, 7]), 5)

    def test_second_in_both_beats_first_by_cosine_but_missing_from_the_keyword_hits(self):
        self.assertEqual(self.best([(9, 9.0), (2, 3.0)], {1: 0.9, 2: 0.8, 3: 0.1}, [1, 2, 3, 9]), 2)

    def test_a_session_without_vectors_picks_its_top_keyword_message(self):
        self.assertEqual(self.best([(4, 9.0), (2, 3.0)], {2: 0.99, 4: 0.1}, [2, 4], vectors_flag=False), 4)

    def test_a_scope_without_keyword_hits_uses_the_vector_list_alone(self):
        self.assertEqual(self.best([], {2: 0.3, 4: 0.8}, [2, 4]), 4)

    def test_equal_fused_scores_resolve_to_the_earlier_message(self):
        self.assertEqual(self.best([(4, 9.0), (3, 3.0)], {3: 0.9, 4: 0.8}, [3, 4]), 3)

    def test_only_the_messages_of_the_scope_take_part(self):
        self.assertEqual(self.best([(1, 9.0), (6, 3.0)], {1: 0.9, 6: 0.5}, [6]), 6)

    def test_a_scope_with_no_hit_and_no_vector_has_no_best_message(self):
        self.assertIsNone(self.best([(1, 9.0)], {1: 0.9}, [6]))

    def test_the_best_chunks_char_start_comes_with_the_message(self):
        found = scope.best_message(Query([], unit(1, 0)), self.session({3: 0.2}, starts={3: 1200}), {3})
        self.assertEqual(found, (3, 1200))


class StandInTest(ScopeCase):
    def test_a_long_message_whose_third_chunk_matches_shows_that_chunks_text_within_600_characters(self):
        reply = (
            "".join("filler sentence %03d. " % i for i in range(70)) + "THIRDCHUNK holds the answer. " + "tail " * 100
        )
        stamp = "2026-03-01T10:0%d:00.000Z"
        nodes = [
            {
                "uuid": "u%d" % i,
                "line": 1 + i * 2,
                "time": stamp % i,
                "text": "prompt number %d" % i,
                "replies": [(2 + i * 2, stamp % i, reply if i == 1 else "short")],
                "files": [],
                "end": 2 + i * 2,
            }
            for i in range(2)
        ]
        text, tree = mirror.render(nodes)
        folder = Path(self.tmp.name) / "sessions" / "sa"
        folder.mkdir(parents=True)
        (folder / "mirror.md").write_text(text)
        (folder / "tree.json").write_text(json.dumps({"structure": tree}))
        third = reply.index("THIRDCHUNK") - 40
        session = self.session({4: 0.9}, starts={4: third})
        session.meta.update(first_ts=stamp % 0)
        session = scope.Session("sa", dict(session.meta))
        found = explicit._stand_in(Query([], unit(1, 0)), session)
        self.assertLessEqual(len(found), 600)
        self.assertIn("THIRDCHUNK", found)
        self.assertTrue(found.startswith("prompt number 0 | prompt number 1 — "))


class ViewTest(unittest.TestCase):
    TEXT = "".join("sentence number %03d goes here. " % i for i in range(60))

    def test_with_no_query_term_the_cut_starts_at_the_best_chunk_or_the_message_start(self):
        start = self.TEXT.index("sentence number 040")
        self.assertTrue(scope.view(self.TEXT, "zzz", start, 100).startswith("… sentence number 040"))
        self.assertTrue(scope.view(self.TEXT, "zzz", None, 100).startswith("sentence number 000"))
        self.assertTrue(scope.view(self.TEXT, "zzz", None, 100).endswith(" …"))

    def test_the_cut_is_centred_on_the_first_query_term_after_stemming(self):
        text = "x " * 300 + "the deployed pipelines failed " + "y " * 300
        shown = scope.view(text, "deploy the pipeline", None, 100)
        self.assertLessEqual(len(shown), 104)
        self.assertIn("deployed", shown)
        self.assertTrue(shown.startswith("… ") and shown.endswith(" …"))


if __name__ == "__main__":
    unittest.main()
