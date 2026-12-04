"""Ticket 20: index workers, the full-speed and capped modes and the index flags."""

import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

import harness
from test_mirror_index import at, user

harness.use_tantivy()

from session_recall import cli  # noqa: E402
from session_recall.runtime import workers  # noqa: E402
from session_recall.runtime import daemon  # noqa: E402
from session_recall.vector import embedder  # noqa: E402
from session_recall.index import indexer, keyword  # noqa: E402

EXAMPLES = harness.REPO / "tests" / "_fixtures" / "examples"


class Case(unittest.TestCase):
    def setUp(self):
        root = Path(tempfile.mkdtemp(prefix="session-recall-workers-"))
        self.addCleanup(shutil.rmtree, str(root), ignore_errors=True)
        self.root = root
        os.environ["CLAUDE_CONFIG_DIR"] = str(root / "claude")
        self.addCleanup(os.environ.pop, "CLAUDE_CONFIG_DIR")
        self.projects = root / "claude" / "projects" / "-proj"
        self.projects.mkdir(parents=True)
        self.use_data("a")
        indexer._held.clear()
        self.addCleanup(indexer._held.clear)

    def use_data(self, name):
        os.environ["SESSION_RECALL_DATA"] = str(self.root / name)
        self.addCleanup(os.environ.pop, "SESSION_RECALL_DATA", None)
        indexer._held.clear()
        return self.root / name

    def corpus(self):
        for path in sorted(EXAMPLES.glob("*.jsonl")):
            shutil.copy2(str(path), str(self.projects / path.name))
        return len(list(self.projects.glob("*.jsonl")))

    def snapshot(self, data):
        return {
            str(p.relative_to(data)): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(data.rglob("*"))
            if p.is_file() and "keyword" not in p.parts and p.name != "usage.jsonl"
        }  # the ledger holds times


class WorkerCountTest(unittest.TestCase):
    def test_one_worker_per_logical_cpu_limited_to_the_sessions_left(self):
        for cpus, sessions, want in ((8, 100, 8), (8, 3, 3), (1, 100, 1), (None, 100, 1), (3, 100, 3)):
            with mock.patch("os.cpu_count", return_value=cpus):
                self.assertEqual(workers.count(sessions), want, (cpus, sessions))


class OrderTest(Case):
    def test_results_come_in_order_though_the_first_session_finishes_last(self):
        pool = workers.Pool(4)
        finished = []

        def prepare(sid, force=False):
            time.sleep(0.5 if sid == "s0" else 0)
            finished.append(sid)
            return sid

        pool.prepare = prepare
        got = [sid for sid, _ in pool.ordered(["s%d" % i for i in range(8)])]
        self.assertEqual(got, ["s%d" % i for i in range(8)])
        self.assertEqual(finished[-1], "s0")

    def test_closing_the_stream_ends_every_worker(self):
        self.corpus()
        pool = workers.Pool(3)
        pool.start()
        children = list(pool.children)
        self.assertEqual(len(children), 3)
        stream = pool.ordered([p.stem for p in self.projects.glob("*.jsonl")])
        next(stream)
        stream.close()
        self.assertTrue(all(child.poll() is not None for child in children))


class SpawnTest(unittest.TestCase):
    def run_spawn(self, platform, low):
        with (
            mock.patch.object(sys, "platform", platform),
            mock.patch("shutil.which", return_value="/bin/x"),
            mock.patch("subprocess.Popen") as popen,
        ):
            embedder.spawn("session_recall.runtime.workers", low)
        return popen.call_args

    def test_low_priority_per_platform(self):
        self.assertEqual(self.run_spawn("darwin", True)[0][0][:5], ["nice", "-n", "19", "taskpolicy", "-b"])
        self.assertEqual(self.run_spawn("win32", True)[1]["creationflags"], 0x40)
        self.assertEqual(self.run_spawn("darwin", False)[0][0][0], sys.executable)
        self.assertNotIn("creationflags", self.run_spawn("win32", False)[1])


class ModeTest(Case):
    def run_range(self, full, send=None):
        d = daemon.Daemon()
        return d.index_range(None, full, send)

    def test_the_parallel_pass_writes_what_the_serial_pass_writes(self):
        self.assert_parallel_equals_serial()

    def test_the_grouped_pass_writes_what_the_serial_pass_writes_with_groups_of_more_than_one(self):
        with mock.patch.object(workers.Pool, "ready", return_value=True):  # every group closes full
            self.assert_parallel_equals_serial()

    def assert_parallel_equals_serial(self):
        self.corpus()
        parallel = self.use_data("parallel")
        with mock.patch("os.cpu_count", return_value=8):
            self.run_range(True)
        queries = ["the", "test", "fix", "session", "index"]
        found = [self.ranked(q) for q in queries]
        serial = self.use_data("serial")
        for _, sid in indexer.history():
            indexer.index_session(sid)
        self.maxDiff = None
        self.assertEqual(set(self.snapshot(parallel)), set(self.snapshot(serial)))
        self.assertEqual([k for k, v in self.snapshot(parallel).items() if self.snapshot(serial)[k] != v], [])
        self.assertEqual(found, [self.ranked(q) for q in queries])

    def ranked(self, query):
        """The hits with scores rounded and ties in a fixed order: a tie breaks by position in the segments, which differ
        when a pass commits in groups."""
        return sorted(
            ((sid, line, round(score, 5)) for sid, line, score in keyword.search(query)),
            key=lambda hit: (-hit[2], hit[0], hit[1]),
        )

    def test_full_speed_starts_the_worker_count_and_capped_one_low_priority_worker(self):
        count = self.corpus()
        made = []
        real = workers.Pool

        def spy(size, low=False):
            made.append((size, low))
            return real(size, low)

        with mock.patch.object(workers, "Pool", spy), mock.patch("os.cpu_count", return_value=8):
            self.run_range(True)
            self.use_data("b")
            self.run_range(False)
        self.assertEqual(made, [(min(8, count), False), (1, True)])

    def test_progress_parts_count_up_and_a_lost_client_ends_the_workers(self):
        self.corpus()
        parts = []
        self.run_range(True, parts.append)
        self.assertEqual([p["done"] for p in parts], list(range(1, len(parts) + 1)))
        self.assertEqual([p["mtime"] for p in parts], sorted((p["mtime"] for p in parts), reverse=True))
        self.use_data("b")
        made = []
        real = workers.Pool
        with mock.patch.object(workers, "Pool", lambda *a, **k: made.append(real(*a, **k)) or made[-1]):

            def gone(part):
                raise ConnectionError

            with self.assertRaises(ConnectionError):
                self.run_range(True, gone)
        self.assertTrue(all(child.poll() is not None for pool in made for child in pool.children))
        self.assertTrue(all(not p.name.endswith(".tmp") for p in (self.root / "b").rglob("*")))

    def test_a_rerun_after_a_stop_indexes_only_the_rest(self):
        self.corpus()
        data = self.use_data("c")
        seen = []

        def stop(part):
            seen.append(part)
            if len(seen) == 5:
                raise ConnectionError

        with self.assertRaises(ConnectionError):
            self.run_range(True, stop)
        before = {p.name for p in (data / "sessions").glob("*")}
        again = []
        self.run_range(True, again.append)
        self.assertEqual(sum(p["status"] == "unchanged" for p in again) >= len(before) - 1, True)
        self.assertEqual(len(list((data / "sessions").glob("*"))) >= len(before), True)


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


class LowPriorityTest(Case):
    def spy(self):
        made = []
        real = workers.Pool
        patch = mock.patch.object(workers, "Pool", lambda *a, **k: made.append((a, k)) or real(*a, **k))
        patch.start()
        self.addCleanup(patch.stop)
        return made

    def test_the_stop_hook_the_sweep_and_a_single_session_parse_in_one_low_priority_worker(self):
        self.corpus()
        data = self.use_data("s")
        data.mkdir()
        (data / "setup.json").write_text('{"finished": "2000-01-01T00:00:00+0000"}')
        made = self.spy()
        patch = mock.patch.object(daemon.Daemon, "queue")  # no embedding model in a unit test
        patch.start()
        self.addCleanup(patch.stop)
        sid = sorted(p.stem for p in self.projects.glob("*.jsonl"))[0]
        d = daemon.Daemon()
        self.assertEqual(d.stop_hook(sid), {"ok": True})
        d.sweep()
        self.assertEqual(d.index(sid)["code"], 0)
        self.assertEqual(made, [((1,), {"low": True})] * 3)
        self.assertGreater(len(list((data / "sessions").glob("*"))), 1)


class FlagTest(unittest.TestCase):
    def setUp(self):  # cli.main reads the markers of the data folder: keep the real one out of it
        data = tempfile.mkdtemp(prefix="session-recall-flags-")
        self.addCleanup(shutil.rmtree, data, ignore_errors=True)
        env = mock.patch.dict(os.environ, {"SESSION_RECALL_DATA": data})
        env.start()
        self.addCleanup(env.stop)

    def run_cli(self, *argv):
        sent = []

        def stream(op, timeout=None, **args):
            sent.append((op, args))
            yield {"output": "ok", "code": 0}

        with (
            mock.patch.object(cli.ipc, "ensure", return_value=True),
            mock.patch.object(cli.ipc, "stream", stream),
            mock.patch("builtins.print"),
        ):
            code = cli.main(list(argv))
        return code, sent

    def test_flags_set_the_mode_and_capped_is_the_default(self):
        self.assertEqual(self.run_cli("index")[1], [("index", {"target": None, "mode": "capped", "progress": True})])
        self.assertEqual(
            self.run_cli("index", "--full", "30d")[1], [("index", {"target": "30d", "mode": "full", "progress": True})]
        )
        self.assertEqual(
            self.run_cli("index", "2026-11", "--capped")[1],
            [("index", {"target": "2026-11", "mode": "capped", "progress": True})],
        )
        self.assertEqual(
            self.run_cli("index", "abc-123")[1], [("index", {"target": "abc-123", "mode": "capped", "progress": True})]
        )

    def test_progress_parts_print_a_line_and_fill_the_status_file(self):
        parts = [
            {"done": 1, "total": 4, "mtime": 1.7e9, "sid": "a", "status": "indexed", "error": None, "more": True},
            {"done": 4, "total": 4, "mtime": 1.6e9, "sid": "b", "status": "unchanged", "error": None, "more": True},
            {"output": "indexed 1, unchanged 3, skipped 0", "code": 0},
        ]
        status = Path(tempfile.mkdtemp(prefix="session-recall-status-")) / "index.status"
        self.addCleanup(shutil.rmtree, str(status.parent), ignore_errors=True)
        printed, midway = [], []

        def stream(*a, **k):
            for part in parts:
                if "output" in part:
                    midway.append(status.read_text())
                yield part

        with (
            mock.patch.object(cli.ipc, "ensure", return_value=True),
            mock.patch.object(cli.ipc, "stream", stream),
            mock.patch.dict(os.environ, {"SESSION_RECALL_INDEX_STATUS": str(status)}),
            mock.patch("builtins.print", lambda *a, **k: printed.append(a[0] if a else "")),
        ):
            self.assertEqual(cli.main(["index", "--full"]), 0)
        self.assertEqual([p for p in printed if "sessions ·" in p].__len__(), 2)
        self.assertIn("4/4 sessions", midway[0])
        self.assertIn("indexed 1, unchanged 3, skipped 0", printed[-2])
        self.assertTrue(printed[-1].startswith("Indexing finished. Search your earlier sessions now"))
        self.assertIn("Indexing finished.", status.read_text())

    def test_two_flags_are_refused(self):
        code, sent = self.run_cli("index", "--full", "--capped")
        self.assertEqual((code, sent), (1, []))


class SkillTest(unittest.TestCase):
    def test_the_skill_asks_the_load_then_whether_to_monitor(self):
        text = (harness.REPO / "skills" / "session-recall" / "SKILL.md").read_text()
        step = text[text.index("For `index` with") :]
        for want in (
            "`30% load`",
            "`100% load`",
            "--capped",
            "--full",
            "SESSION_RECALL_INDEX_STATUS",
            "Monitor",
            "run_in_background",
            "session id",
        ):
            self.assertIn(want, step)
        for gone in ("--measure", "`1x`", "speed"):
            self.assertNotIn(gone, step)


if __name__ == "__main__":
    unittest.main()
