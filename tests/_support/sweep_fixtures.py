import json
from unittest import mock

import harness
import test_skipped_sessions as base

harness.use_tantivy()

from session_recall.index import indexer  # noqa: E402


def raising(*_, **__):
    raise AssertionError("indexer.find_jsonl reached")


class SweepCase(base.Case):
    def setUp(self):
        super().setUp()
        self.other = self.projects.parent / "-other"
        self.other.mkdir()

    def indexed_all(self, count, prompts=2):
        for i in range(count):
            self.write("s%02d" % i, prompts)
        self.d.sweep()

    def meta(self, sid):
        return json.loads((self.data / "sessions" / sid / "meta.json").read_text())

    def folders(self):
        return sorted(p.name for p in (self.data / "sessions").glob("*"))

    def counted_sweep(self):
        with mock.patch.object(indexer, "list_jsonl", wraps=indexer.list_jsonl) as listing:
            with mock.patch.object(indexer, "find_jsonl", side_effect=raising):
                self.d.sweep()
        return listing.call_count
