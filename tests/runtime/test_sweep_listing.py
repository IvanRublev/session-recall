"""Ticket 24: collecting the stopped sessions and requeueing the wanted ones follow the JSONL listing."""

import json
import os
import unittest
from unittest import mock

import harness
from sweep_fixtures import SweepCase, raising

harness.use_tantivy()

from session_recall.runtime import daemon  # noqa: E402
from session_recall.index import indexer  # noqa: E402


class StoppedTest(SweepCase):
    def test_collect_stopped_adds_what_a_full_check_adds_and_opens_nothing_of_a_session_written_before_setup(self):
        self.set_finished("2100-01-01T00:00:00+0000")  # setup finishes after every file below
        self.write("early", 2)
        self.d.sweep()
        self.assertEqual(self.d.stopped, {})
        self.set_finished("2000-01-01T00:00:00+0000")
        self.write("late", 2)
        self.d.sweep()
        old = self.data / "sessions" / "early"
        meta = json.loads((old / "meta.json").read_text())
        (old / "meta.json").write_text(json.dumps(dict(meta, last_prompt_time="1999-01-01T00:00:00.000Z")))
        os.utime(str(old / "meta.json"), (1, 1))  # written long before setup finished, its last prompt too
        reads = []
        real = indexer._read_json

        def counting(path, default):
            reads.append(str(path))
            return real(path, default)

        self.d.stopped.clear()
        with mock.patch.object(indexer, "_read_json", side_effect=counting):
            self.d.collect_stopped()
        full = [  # what a check of every session adds
            folder.name
            for folder in (self.data / "sessions").glob("*")
            if real(folder / "meta.json", {}).get("last_prompt_time", "") > "2000-01-01T00:00:00"
            and any("summary" not in n for n in real(folder / "tree.json", {}).get("structure", []))
        ]
        self.assertEqual(sorted(self.d.stopped), sorted(full))
        self.assertEqual(sorted(self.d.stopped), ["late"])
        self.assertEqual([r for r in reads if "/early/" in r], [])


class RequeueTest(SweepCase):
    def test_requeue_wanted_reads_the_wanted_map_and_lists_the_jsonl_files_once(self):
        sids = ["w%02d" % i for i in range(20)]
        for sid in sids:
            self.write(sid, 2)
        self.d.sweep()
        (self.data / "wanted.json").write_text(json.dumps({sid: {"vectors": True, "summaries": False} for sid in sids}))
        seen = []
        with (
            mock.patch.object(indexer, "read_wanted", wraps=indexer.read_wanted) as reads,
            mock.patch.object(indexer, "list_jsonl", wraps=indexer.list_jsonl) as listing,
            mock.patch.object(indexer, "find_jsonl", side_effect=raising),
            mock.patch.object(
                daemon.Daemon,
                "schedule",
                side_effect=lambda sid, front, wanted=False, path=None: seen.append((sid, path)),
            ),
        ):
            self.d.requeue_wanted()
        self.assertEqual((reads.call_count, listing.call_count), (1, 1))
        self.assertEqual(seen, [(sid, self.projects / (sid + ".jsonl")) for sid in sids])

    def test_requeue_wanted_leaves_a_wanted_session_with_no_jsonl_to_the_sweep(self):
        self.write("here", 2)
        self.d.sweep()
        (self.data / "wanted.json").write_text(json.dumps({s: {"vectors": True} for s in ("here", "gone")}))
        with mock.patch.object(daemon.Daemon, "schedule") as schedule:
            self.d.requeue_wanted()
        self.assertEqual([c.args[0] for c in schedule.call_args_list], ["here"])


if __name__ == "__main__":
    unittest.main()
