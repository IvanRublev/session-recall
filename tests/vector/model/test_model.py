"""The pinned model files and loading the model from the cache folder."""

import sys
import types
import unittest
from unittest import mock

from model_server import ModelCase

from session_recall.vector import model


class PinnedTest(unittest.TestCase):
    def test_the_five_files_and_their_pins_come_from_the_design(self):
        self.assertEqual(model.REVISION, "e9b6763023c676ca8431644204f50c2b100d9aab")
        self.assertEqual(
            {f["path"]: f["sha256"] for f in model.FILES},
            {
                "onnx/model.onnx": "147d5aa88c2101237358e17796cf3a227cead1ec304ec34b465bb08e9d952965",
                "tokenizer.json": "d241a60d5e8f04cc1b2b3e9ef7a4921b27bf526d9f6050ab90f9267a1f9e5c66",
                "tokenizer_config.json": "d7e0000bcc80134debd2222220427e6bf5fa20a669f40a0d0d1409cc18e0a9bc",
                "special_tokens_map.json": "5d5b662e421ea9fac075174bb0688ee0d9431699900b90662acd44b2a350503a",
                "config.json": "9ab00bd92cee80a569f708140b7b6c1661a65891ff3765b1519e181ba2f2c92b",
            },
        )
        self.assertEqual(sum(f["size"] for f in model.FILES), 548026095)


class LoadTest(ModelCase):
    def test_fastembed_loads_the_model_from_the_cache_folder_without_downloading(self):
        calls = []

        class TextEmbedding:
            def __init__(self, **kwargs):
                calls.append(kwargs)

        fake = types.ModuleType("fastembed")
        fake.TextEmbedding = TextEmbedding
        with mock.patch.dict(sys.modules, {"fastembed": fake}):
            model.load()
        self.assertEqual(
            calls, [{"model_name": model.REPO, "cache_dir": str(model.cache_dir()), "local_files_only": True}]
        )


if __name__ == "__main__":
    unittest.main()
