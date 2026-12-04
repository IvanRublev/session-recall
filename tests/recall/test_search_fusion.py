"""The fusion of vector and keyword ranks (ticket 06)."""

import unittest

import harness

harness.use_tantivy()
harness.use_fastembed()

from session_recall.index import indexer  # noqa: E402
from session_recall.recall import search  # noqa: E402
from store_fixtures import StoreCase, unit  # noqa: E402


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
