"""Ticket 20: the keyword commits of an index pass in groups."""

import json
import os
import subprocess
import sys
import unittest
from unittest import mock

import harness
from test_mirror_index import at, user
from worker_fixtures import Case

harness.use_tantivy()

from session_recall.runtime import daemon, workers  # noqa: E402
from session_recall.index import indexer, keyword  # noqa: E402


class CountingWriter:
    def __init__(self, writer, commits):
        self.writer, self.commits = writer, commits

    def commit(self):
        self.commits.append(1)
        return self.writer.commit()

    def __getattr__(self, name):
        return getattr(self.writer, name)


class GroupTest(Case):
    def sessions(self, n):
        for i in range(n):
            (self.projects / ("s%02d.jsonl" % i)).write_text(
                "".join(
                    json.dumps(r) + "\n"
                    for r in [
                        user("a%d" % i, "first prompt %d" % i, at(0)),
                        user("b%d" % i, "second prompt %d" % i, at(1)),
                    ]
                )
            )

    def commits_of(self, ready):
        commits = []
        real = keyword._index

        def counted():
            index = real()
            return mock.Mock(writer=lambda *a, **k: CountingWriter(index.writer(*a, **k), commits))

        with (
            mock.patch.object(keyword, "_index", counted),
            mock.patch.object(workers.Pool, "ready", return_value=ready),
        ):
            daemon.Daemon().index_range(None, True, None)
        return len(commits)

    def test_40_sessions_commit_the_keywords_in_groups_of_16_16_8(self):
        self.sessions(40)
        self.assertEqual(self.commits_of(True), 3)

    def test_one_session_is_one_commit(self):
        self.sessions(1)
        self.assertEqual(self.commits_of(True), 1)

    def test_a_group_closes_early_when_no_finished_session_waits(self):
        self.sessions(5)
        self.assertEqual(self.commits_of(False), 5)

    def test_a_fork_indexed_in_the_same_group_as_its_original_gives_the_serial_result(self):
        shared = [user("p1", "shared one", at(1)), user("p2", "shared two", at(2))]

        def write(sid, records):
            (self.projects / (sid + ".jsonl")).write_text("".join(json.dumps(r) + "\n" for r in records))

        write("aaa", shared)
        write("bbb", [user("p0", "lead", at(0))] + shared + [user("b3", "only b", at(5))])
        trees = {}
        for name, grouped in (("serial", False), ("grouped", True)):
            self.use_data(name)
            for sid in ("bbb", "aaa"):
                if grouped:
                    continue
                indexer.index_session(sid)
            if grouped:
                indexer.index_group([(sid, indexer.prepare(sid)) for sid in ("bbb", "aaa")])
            trees[name] = {
                sid: [
                    n["node_id"]
                    for n in json.loads((self.root / name / "sessions" / sid / "tree.json").read_text())["structure"]
                ]
                for sid in ("aaa", "bbb")
            }
        self.assertEqual(trees["grouped"], trees["serial"])
        self.assertNotEqual(trees["serial"]["aaa"] + trees["serial"]["bbb"], [])

    def test_a_kill_after_the_group_keyword_commit_then_a_rerun_leaves_one_document_per_message(self):
        self.sessions(3)
        code = (
            "from session_recall.runtime import daemon, workers; workers.Pool.ready = lambda self: True; "
            "daemon.Daemon().index_range(None, True, None)"
        )
        paths = [str(harness.REPO / "src"), str(harness._tantivy_dir()), str(harness._fastembed_dir())]
        killed = subprocess.run(
            [sys.executable, "-c", code],
            env=dict(os.environ, PYTHONPATH=os.pathsep.join(paths), SESSION_RECALL_TEST_CRASH="before-meta"),
        )
        self.assertEqual(killed.returncode, 9)
        data = self.root / "a"
        self.assertEqual(list(data.glob("sessions/*/meta.json")), [])
        self.assertEqual(keyword.doc_count(), 6)  # the group's commit landed, no meta
        daemon.recover()
        daemon.Daemon().index_range(None, True, None)
        self.assertEqual(len(list(data.glob("sessions/*/meta.json"))), 3)
        self.assertEqual(keyword.doc_count(), 6)

    def test_progress_advances_per_group_after_its_meta_writes_and_never_goes_back(self):
        self.sessions(20)
        seen = []

        def send(part):
            seen.append((part["done"], part["mtime"], len(list((self.root / "a").glob("sessions/*/meta.json")))))

        with mock.patch.object(workers.Pool, "ready", return_value=True):
            daemon.Daemon().index_range(None, True, send)
        self.assertEqual([d for d, _, _ in seen], list(range(1, 21)))
        self.assertTrue(all(metas >= done for done, _, metas in seen))
        self.assertEqual([m for _, m, _ in seen], sorted((m for _, m, _ in seen), reverse=True))
        self.assertEqual(seen[0][2], 16)  # nothing is reported before the first group's meta files exist


if __name__ == "__main__":
    unittest.main()
