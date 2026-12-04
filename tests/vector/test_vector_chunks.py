"""Splitting messages into 512-token chunks with a 64-token overlap, and cutting queries (ticket 06)."""

import os
import unittest
from unittest import mock

import harness

harness.use_fastembed()

from tokenizers import Tokenizer  # noqa: E402

from session_recall.vector import chunker  # noqa: E402
from session_recall.vector import model  # noqa: E402

TOKENIZER = Tokenizer.from_file(
    str(
        harness.model_cache()
        / "models"
        / "models--nomic-ai--nomic-embed-text-v1.5"
        / "snapshots"
        / model.REVISION
        / "tokenizer.json"
    )
)


def count(text):
    return len(TOKENIZER.encode(text, add_special_tokens=False).ids)


def words(n):
    return " ".join("word%d" % i for i in range(n))


class ChunkTest(unittest.TestCase):
    def setUp(self):
        patch = mock.patch.dict(os.environ, {"SESSION_RECALL_DATA": str(harness.model_cache())})
        patch.start()
        self.addCleanup(patch.stop)

    def test_a_short_message_is_one_chunk_from_its_start(self):
        self.assertEqual(chunker.chunks("hello there"), [(0, "hello there")])

    def test_a_long_message_is_cut_in_512_token_windows_that_overlap_by_64(self):
        text = words(1500)
        found = chunker.chunks(text)
        self.assertGreater(len(found), 2)
        sizes = [count(chunk) for _, chunk in found]
        self.assertEqual(sizes[0], 512)
        self.assertTrue(all(size <= 512 for size in sizes))
        for (start, chunk), (next_start, _next_chunk) in zip(found, found[1:]):
            self.assertEqual(text[start : start + len(chunk)], chunk)
            shared = text[next_start : start + len(chunk)]  # what the two chunks have in common
            self.assertEqual(count(shared), 64)
        last_start, last = found[-1]
        self.assertEqual(last_start + len(last), len(text))

    def test_no_chunk_is_made_for_an_empty_message(self):
        self.assertEqual(chunker.chunks(""), [])

    def test_a_query_over_2048_tokens_is_cut_to_2048_and_a_shorter_one_is_kept(self):
        self.assertEqual(chunker.cut_query("find the deploy"), "find the deploy")
        self.assertEqual(count(chunker.cut_query(words(3000))), 2048)


if __name__ == "__main__":
    unittest.main()
