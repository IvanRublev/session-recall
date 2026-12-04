"""Ticket 24: the sweep's cost follows the number of JSONL files, not sessions times project folders."""

import json
import os
import shutil
import unittest
from unittest import mock

import harness
import test_skipped_sessions as base

harness.use_tantivy()

from session_recall.runtime import daemon, workers  # noqa: E402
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


class ListingTest(SweepCase):
    def test_a_sweep_lists_the_jsonl_files_once_however_many_sessions_it_holds(self):
        self.indexed_all(10)
        few = self.counted_sweep()
        self.indexed_all(50)
        many = self.counted_sweep()
        self.assertEqual((few, many), (1, 1))

    def test_a_sweep_over_unchanged_sessions_indexes_none_and_writes_no_meta_json(self):
        self.indexed_all(5)
        before = {sid: (self.data / "sessions" / sid / "meta.json").stat().st_mtime_ns for sid in self.folders()}
        with mock.patch.object(workers.Pool, "prepare", side_effect=AssertionError("parsed")):
            self.counted_sweep()
        after = {sid: (self.data / "sessions" / sid / "meta.json").stat().st_mtime_ns for sid in self.folders()}
        self.assertEqual(after, before)

    def test_deciding_which_sessions_are_gone_opens_no_meta_json(self):
        self.indexed_all(5)
        reads = []
        real = indexer._read_json

        def counting(path, default):
            reads.append(path.name)
            return real(path, default)

        with (
            mock.patch.object(indexer, "unchanged", return_value=True),
            mock.patch.object(daemon.Daemon, "collect_stopped"),
            mock.patch.object(indexer, "_read_json", side_effect=counting),
        ):
            self.d.sweep()
        self.assertEqual(reads.count("meta.json"), 0)

    def test_a_jsonl_that_gained_a_line_before_its_turn_is_indexed_by_that_sweep(self):
        self.indexed_all(3)
        path = self.projects / "s01.jsonl"
        before = self.meta("s01")["size"]
        self.write("s01", 4)
        self.counted_sweep()
        self.assertGreater(self.meta("s01")["size"], before)
        self.assertEqual(self.meta("s01")["size"], path.stat().st_size)

    def test_a_jsonl_created_after_the_listing_waits_for_the_next_sweep(self):
        self.indexed_all(2)
        real = indexer.list_jsonl

        def listing():
            found = real()
            self.write("late", 2)
            return found

        with mock.patch.object(indexer, "list_jsonl", side_effect=listing):
            self.d.sweep()
        self.assertEqual(self.folders(), ["s00", "s01"])
        self.d.sweep()
        self.assertEqual(self.folders(), ["late", "s00", "s01"])

    def test_a_jsonl_deleted_after_the_listing_is_skipped_without_a_traceback_and_removed_by_the_next_sweep(self):
        self.indexed_all(3)
        real = indexer.list_jsonl

        def listing():
            found = real()
            (self.projects / "s01.jsonl").unlink()
            return found

        with (
            mock.patch.object(indexer, "list_jsonl", side_effect=listing),
            mock.patch("traceback.print_exc") as printed,
            mock.patch("traceback.print_exception") as printed_exception,
        ):
            self.d.sweep()
        self.assertEqual((printed.call_count, printed_exception.call_count), (0, 0))
        self.assertEqual(self.folders(), ["s00", "s01", "s02"])
        self.d.sweep()
        self.assertEqual(self.folders(), ["s00", "s02"])

    def test_a_deleted_jsonl_removes_its_session_with_documents_and_skip_record(self):
        self.indexed_all(3)
        self.write("one0", 1)
        self.d.sweep()
        self.assertEqual(self.recorded(), ["one0"])
        (self.projects / "s00.jsonl").unlink()
        (self.projects / "one0.jsonl").unlink()
        self.d.sweep()
        self.assertEqual((self.folders(), self.recorded()), (["s01", "s02"], []))
        sessions = json.loads((self.data / "sessions.json").read_text())
        self.assertEqual(sorted(sessions.values()), ["s01", "s02"])


class GoneTest(SweepCase):
    def test_a_session_indexed_after_the_sweep_began_and_before_its_locked_listing_is_not_removed(self):
        self.indexed_all(1)
        real = daemon.projects_dir
        calls = []

        def projects_dir():
            if not calls:  # the sweep's first look, before it takes the writing lock
                calls.append(1)
                self.write("hooked", 2)
                indexer.index_session("hooked")
            return real()

        with mock.patch.object(daemon, "projects_dir", side_effect=projects_dir):
            self.d.sweep()
        self.assertEqual(self.folders(), ["hooked", "s00"])

    def test_a_session_folder_with_no_meta_json_and_no_jsonl_stays(self):
        self.indexed_all(2)
        (self.data / "sessions" / "orphan").mkdir()
        self.d.sweep()
        self.assertEqual(self.folders(), ["orphan", "s00", "s01"])

    def test_a_jsonl_moved_to_another_project_folder_is_kept_and_indexed_from_the_new_path(self):
        self.indexed_all(2)
        old = self.meta("s01")
        shutil.move(str(self.projects / "s01.jsonl"), str(self.other / "s01.jsonl"))
        self.d.sweep()
        self.assertEqual(self.folders(), ["s00", "s01"])
        meta = self.meta("s01")
        self.assertEqual((meta["jsonl"], old["jsonl"] != meta["jsonl"]), (str(self.other / "s01.jsonl"), True))
        self.assertEqual(json.loads((self.data / "sessions.json").read_text()), {"0": "s00", "1": "s01"})
        self.d.collect_stopped()  # stats the new path without error

    def test_two_jsonls_with_one_stem_index_the_one_find_jsonl_returns_and_the_next_sweep_changes_nothing(self):
        self.write("dup", 2)
        shutil.copy(str(self.projects / "dup.jsonl"), str(self.other / "dup.jsonl"))
        self.d.sweep()
        self.assertEqual(self.meta("dup")["jsonl"], str(indexer.find_jsonl("dup")))
        stamp = (self.data / "sessions" / "dup" / "meta.json").stat().st_mtime_ns
        with mock.patch.object(workers.Pool, "prepare", side_effect=AssertionError("parsed")):
            self.d.sweep()
        self.assertEqual((self.data / "sessions" / "dup" / "meta.json").stat().st_mtime_ns, stamp)

    def test_a_missing_projects_folder_removes_no_session(self):
        self.indexed_all(2)
        shutil.rmtree(str(self.projects.parent))
        self.d.sweep()
        self.assertEqual(self.folders(), ["s00", "s01"])

    def test_the_sweep_leaves_the_same_state_as_before_on_indexed_skipped_deleted_and_new_sessions(self):
        self.corpus()
        self.d.sweep()
        self.assertEqual(self.folders(), ["ok0", "ok1", "ok2"])
        self.assertEqual(self.recorded(), ["head0", "head1", "one0", "one1", "one2", "one3"])
        (self.projects / "ok1.jsonl").unlink()
        (self.projects / "one2.jsonl").unlink()
        self.write("fresh", 2)
        self.d.sweep()
        self.assertEqual(self.folders(), ["fresh", "ok0", "ok2"])
        self.assertEqual(self.recorded(), ["head0", "head1", "one0", "one1", "one3"])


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
