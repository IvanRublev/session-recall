import json
import unittest

from search_case import SearchCase, ts
from index_case import reply, tool_result, user


class KeywordIndexTest(SearchCase):
    def test_every_prompt_and_claude_text_message_is_one_document_and_rewrites_add_none(self):
        self.write(
            "s1",
            [
                user("u1", "first", ts(0)),
                reply("answer", ts(0, 1)),
                tool_result(ts(0, 2)),
                user("u2", "second", ts(0, 3)),
                reply("answer two", ts(0, 4)),
            ],
        )
        self.index("s1")
        self.assertEqual(self.doc_count(), 4)
        self.py("from session_recall.index.indexer import index_session; index_session('s1', force=True)")
        self.assertEqual(self.doc_count(), 4)

    def test_a_growing_session_only_adds_documents(self):
        self.make("s1", ["first", "second"], ["answer", "answer two"])
        self.assertEqual(self.doc_count(), 4)
        path = self.env.projects / "-proj" / "s1.jsonl"
        with open(path, "a") as f:
            f.write(json.dumps(user("u3", "third", ts(0, 8))) + "\n")
        self.index("s1")
        self.assertEqual(self.doc_count(), 5)

    def test_deleting_a_session_deletes_its_documents_by_sid(self):
        self.make("s1", ["first", "second"], ["answer", "answer two"])
        self.make("s2", ["third", "fourth"])
        self.py("from session_recall.index import keyword; keyword.delete_session('s1')")
        self.assertEqual(self.doc_count(), 2)
        self.assertEqual(self.found("third"), ["s2"])

    def test_documents_carry_sid_and_the_jsonl_line(self):
        self.make("s1", ["first", "second"], ["the needle reply", "ok"])
        hits = json.loads(
            self.py(
                "import json; from session_recall.index import keyword; "
                "print(json.dumps([h[:2] for h in keyword.search('needle')]))"
            )
        )
        self.assertEqual(hits, [["s1", 2]])

    def test_body_is_cut_at_4000_characters(self):
        self.make("s1", ["first", "second"], ["pad " * 975 + "needlea", "pad " * 1050 + "needleb"])
        self.assertEqual(self.found("needlea"), ["s1"])
        self.assertIn("no matches", self.search("needleb"))


if __name__ == "__main__":
    unittest.main()
