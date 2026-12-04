import json
import shutil
import sys
import time
import unittest

from harness import REPO, Env

EXAMPLES = REPO / "tests" / "_fixtures" / "examples"
TZ = {"TZ": "Europe/Berlin"}


def user(uuid, text, ts, **extra):
    content = text if isinstance(text, list) else [{"type": "text", "text": text}]
    return dict(
        {"type": "user", "uuid": uuid, "timestamp": ts, "message": {"role": "user", "content": content}}, **extra
    )


def reply(text, ts, **extra):
    return dict(
        {
            "type": "assistant",
            "timestamp": ts,
            "message": {"role": "assistant", "content": [{"type": "text", "text": text}]},
        },
        **extra,
    )


def tool(name, args, ts):
    return {
        "type": "assistant",
        "timestamp": ts,
        "message": {"role": "assistant", "content": [{"type": "tool_use", "name": name, "input": args}]},
    }


def tool_result(ts):
    return user("r-" + ts, [{"type": "tool_result", "tool_use_id": "t", "content": "out"}], ts)


def at(minute):
    return "2026-03-01T10:%02d:00.000Z" % minute


class IndexCase(unittest.TestCase):
    def setUp(self):
        self.env = Env()
        self.addCleanup(self.env.close)
        self.env.mark_set_up(tantivy=True)

    def write(self, sid, records, project="-proj"):
        path = self.env.projects / project / (sid + ".jsonl")
        path.parent.mkdir(exist_ok=True)
        path.write_text("".join(json.dumps(r) + "\n" for r in records))
        return path

    def index(self, sid, **env):
        out = self.env.run_skill("index", sid, **dict(TZ, **env))
        self.assertEqual(out.returncode, 0, out.stderr)
        return out.stdout.strip()

    def session(self, sid, name):
        text = (self.env.data / "sessions" / sid / name).read_text()
        return text if name.endswith(".md") else json.loads(text)

    def titles(self, sid):
        return [n["title"] for n in self.session(sid, "tree.json")["structure"]]

    def indexed(self, sid):
        return (self.env.data / "sessions" / sid / "meta.json").exists()


class ExamplesTest(IndexCase):
    def test_builder_reproduces_the_committed_mirrors(self):
        for sid in ["a0000001-0000-4000-8000-000000000000", "a0000004-0000-4000-8000-000000000000"]:
            folder = self.env.projects / "-proj-x"
            folder.mkdir(exist_ok=True)
            shutil.copy(EXAMPLES / (sid + ".jsonl"), folder / (sid + ".jsonl"))
            self.assertIn("indexed", self.index(sid))
            self.assertEqual(self.session(sid, "mirror.md"), (EXAMPLES / (sid + ".md")).read_text())


class TypedPromptTest(IndexCase):
    def test_fixture_with_every_record_kind_yields_exactly_the_expected_nodes(self):
        ide = {"type": "text", "text": "<ide_opened_file>The user opened a.py</ide_opened_file>"}
        records = [
            user("u1", [ide, {"type": "text", "text": "first prompt"}], at(0)),
            reply("answer one", at(1)),
            tool_result(at(2)),
            user("m", "meta text", at(3), isMeta=True),
            user("s", "side text", at(3), isSidechain=True),
            user("c", "compaction summary", at(3), isCompactSummary=True),
            user("n", "<task-notification>done</task-notification>", at(4)),
            reply("reply after notification", at(5)),
            user("o", "<local-command-stdout>x</local-command-stdout>", at(6)),
            user("p", "<local-command-caveat>x</local-command-caveat>", at(6)),
            user("q", "<command-name>/clear</command-name>\n<command-args></command-args>", at(6)),
            user("i", "[Request interrupted by user]", at(6)),
            user("b1", "<bash-input>ls</bash-input>", at(6)),
            user("b2", "<bash-stdout>x</bash-stdout>", at(6)),
            user("h", "Stop hook feedback: no", at(6)),
            user("a", "<agent-message>back</agent-message>", at(6)),
            user(
                "u2",
                "<command-message>go</command-message>\n<command-name>/go</command-name>\n"
                "<command-args>now fast</command-args>",
                at(7),
            ),
            reply("answer two", at(8)),
            user("u3", "third prompt", at(9)),
        ]
        self.write("s1", records)
        self.index("s1")
        self.assertEqual(self.titles("s1"), ["first prompt", "/go now fast", "third prompt"])
        mirror = self.session("s1", "mirror.md")
        self.assertIn("reply after notification", mirror.split("# /go now fast")[0])
        self.assertNotIn("meta text", mirror)
        self.assertEqual([n["node_id"] for n in self.session("s1", "tree.json")["structure"]], ["u1", "u2", "u3"])

    def test_files_line_has_tool_paths_and_tool_results_are_dropped(self):
        self.write(
            "s1",
            [
                user("u1", "go", at(0)),
                tool("Read", {"file_path": "/a/b.py"}, at(1)),
                tool("Grep", {"pattern": "x", "path": "/c/d"}, at(1)),
                tool("Bash", {"command": "cd /e/f && cat x 2>/dev/null; ls /a/b.py"}, at(1)),
                tool_result(at(2)),
                reply("done", at(3)),
                user("u2", "again", at(4)),
            ],
        )
        self.index("s1")
        mirror = self.session("s1", "mirror.md")
        self.assertIn("Files: /a/b.py, /c/d, /e/f\n", mirror)
        self.assertNotIn("out", mirror.replace("Files", ""))


class TreeTest(IndexCase):
    def test_headings_bold_lines_and_open_fence_in_replies_do_not_change_nodes(self):
        self.write(
            "s1",
            [
                user("u1", "# not a heading\nsecond line", at(0)),
                reply("# Big\n**Bold only**\n```\nunclosed fence\n## Inner", at(1)),
                user("u2", "next", at(2)),
                reply("   ### Indented\ntext", at(3)),
                user("u3", "last", at(4)),
            ],
        )
        self.index("s1")
        self.assertEqual(self.titles("s1"), ["\\# not a heading", "next", "last"])
        mirror = self.session("s1", "mirror.md")
        self.assertIn("\\# Big", mirror)
        self.assertEqual(sum(1 for ln in mirror.splitlines() if ln.startswith("# ")), 3)

    def test_every_mirror_range_maps_to_its_jsonl_range(self):
        sid = "a0000001-0000-4000-8000-000000000000"
        (self.env.projects / "-p").mkdir()
        shutil.copy(EXAMPLES / (sid + ".jsonl"), self.env.projects / "-p" / (sid + ".jsonl"))
        self.index(sid)
        lines = self.session(sid, "mirror.md").splitlines()
        nodes = self.session(sid, "tree.json")["structure"]
        for node in nodes:
            start, end = node["mirror_lines"]
            self.assertEqual(lines[start - 1], "# " + node["title"])
            a, b = node["jsonl_lines"]
            self.assertIn("jsonl L%d-%d" % (a, b), lines[start])
        self.assertEqual(nodes[0]["mirror_lines"][0], 1)
        self.assertEqual(nodes[-1]["mirror_lines"][1], len(lines))
        self.assertEqual([n["mirror_lines"][0] for n in nodes[1:]], [n["mirror_lines"][1] + 1 for n in nodes[:-1]])
        self.assertEqual(nodes[-1]["jsonl_lines"][1], len((EXAMPLES / (sid + ".jsonl")).read_text().splitlines()))
        self.assertEqual(set(nodes[0]), {"node_id", "title", "mirror_lines", "jsonl_lines", "message_uuids"})

    def test_node_id_survives_added_and_removed_nodes(self):
        base = [user("u1", "one", at(0)), user("u2", "two", at(1)), user("u3", "three", at(2))]
        self.write("s1", base)
        self.index("s1")
        before = {n["title"]: n["node_id"] for n in self.session("s1", "tree.json")["structure"]}
        self.write("s1", [user("u0", "zero", at(0))] + base[1:] + [user("u4", "four", at(3))])
        self.index("s1")
        after = {n["title"]: n["node_id"] for n in self.session("s1", "tree.json")["structure"]}
        self.assertEqual((after["two"], after["three"]), (before["two"], before["three"]))
        self.assertNotIn("one", after)


class OddInputTest(IndexCase):
    def test_odd_records_do_not_stop_indexing(self):
        self.write(
            "s1",
            [
                user("u1", "a", at(0)),
                {"type": "assistant", "message": {"content": ["bare", {"type": "text", "text": 5}]}},
                {"type": "assistant", "message": "x", "timestamp": "garbage"},
                tool("Bash", {"command": 7}, at(1)),
                {"type": "user", "uuid": "nots", "message": {"content": "no timestamp"}},
            ],
        )
        self.index("s1")
        self.assertEqual(self.titles("s1"), ["a", "no timestamp"])


class SkipTest(IndexCase):
    def test_headless_subagent_and_single_prompt_sessions_are_skipped(self):
        two = [user("u1", "a", at(0)), user("u2", "b", at(1))]
        self.write("h", [dict(r, entrypoint="sdk-cli") for r in two])
        self.write("sub", [dict(r, isSidechain=True) for r in two])
        self.write("one", [user("u1", "a", at(0)), reply("x", at(1))])
        for sid in ["h", "sub", "one"]:
            self.assertIn("skipped", self.index(sid))
            self.assertFalse((self.env.data / "sessions" / sid).exists())

    def test_session_enters_with_its_second_typed_prompt(self):
        path = self.write("s1", [user("u1", "a", at(0))])
        self.assertIn("skipped", self.index("s1"))
        with open(path, "a") as f:
            f.write(json.dumps(user("u2", "b", at(1))) + "\n")
        self.assertIn("indexed", self.index("s1"))

    def test_unknown_session_reports_it(self):
        out = self.env.run_skill("index", "nope")
        self.assertEqual(out.returncode, 1)
        self.assertIn("no session nope", out.stdout)


class MetaTest(IndexCase):
    def test_meta_fields_unchanged_noop_and_rebuild_keeps_summaries(self):
        path = self.write("s1", [user("u1", "a", at(0)), user("u2", "b", at(1))])
        self.index("s1")
        meta = self.session("s1", "meta.json")
        st = path.stat()
        self.assertEqual(
            (meta["jsonl"], meta["project"], meta["mtime"], meta["size"]),
            (str(path), "-proj", st.st_mtime_ns, st.st_size),
        )
        self.assertEqual((meta["last_prompt_time"], meta["vectors"], meta["summarized"]), (at(1), False, False))
        self.assertEqual(json.loads((self.env.data / "sessions.json").read_text()), {"0": "s1"})

        tree = self.session("s1", "tree.json")
        tree["structure"][0]["summary"] = "kept"
        tree["session_summary"] = "whole"
        tree_path = self.env.data / "sessions" / "s1" / "tree.json"
        tree_path.write_text(json.dumps(tree))
        stamp = tree_path.stat().st_mtime_ns
        self.assertEqual(self.index("s1"), "s1 unchanged")
        self.assertEqual(tree_path.stat().st_mtime_ns, stamp)

        with open(path, "a") as f:
            f.write(json.dumps(user("u3", "c", at(2))) + "\n")
        self.index("s1")
        rebuilt = self.session("s1", "tree.json")
        self.assertEqual([n.get("summary") for n in rebuilt["structure"]], ["kept", None, None])
        self.assertEqual(rebuilt["session_summary"], "whole")


class ForkTest(IndexCase):
    def pair(self, original, fork, fork_ts=None):
        shared = [user("p1", "shared one", at(0)), reply("r1", at(1)), user("p2", "shared two", at(2))]
        self.write(original, shared)
        self.write(
            fork,
            [dict(r, **({"timestamp": fork_ts} if fork_ts and i == 0 else {})) for i, r in enumerate(shared)]
            + [user("p3", "fork only", at(5))],
        )

    def node_ids(self, sid):
        return [n["node_id"] for n in self.session(sid, "tree.json")["structure"]]

    def test_tie_without_birth_time_goes_to_the_lower_session_id(self):
        self.pair("aaa", "bbb")
        self.index("bbb", SESSION_RECALL_TEST_NO_BIRTHTIME="1")
        self.assertEqual(self.node_ids("bbb"), ["p1", "p2", "p3"])
        self.index("aaa", SESSION_RECALL_TEST_NO_BIRTHTIME="1")
        self.assertEqual((self.node_ids("aaa"), self.node_ids("bbb")), (["p1", "p2"], ["p3"]))
        self.assertEqual(self.session("bbb", "meta.json")["forked_from"], ["aaa"])
        self.assertEqual(self.session("aaa", "meta.json")["forked_from"], [])

    def test_fork_indexed_second_leaves_shared_nodes_with_the_original(self):
        self.pair("aaa", "bbb")
        self.index("aaa", SESSION_RECALL_TEST_NO_BIRTHTIME="1")
        self.index("bbb", SESSION_RECALL_TEST_NO_BIRTHTIME="1")
        self.assertEqual((self.node_ids("aaa"), self.node_ids("bbb")), (["p1", "p2"], ["p3"]))
        self.assertNotIn("shared", self.session("bbb", "mirror.md"))

    def test_earlier_first_record_wins_over_a_lower_session_id(self):
        self.pair("aaa", "bbb", fork_ts="2026-03-01T09:00:00.000Z")
        for sid in ["aaa", "bbb"]:
            self.index(sid, SESSION_RECALL_TEST_NO_BIRTHTIME="1")
        self.assertEqual((self.node_ids("aaa"), self.node_ids("bbb")), ([], ["p1", "p2", "p3"]))
        self.assertEqual(self.session("aaa", "meta.json")["forked_from"], ["bbb"])

    def test_original_indexed_after_fork_takes_nodes_and_summaries(self):
        self.pair("aaa", "bbb")
        self.index("bbb", SESSION_RECALL_TEST_NO_BIRTHTIME="1")
        tree_path = self.env.data / "sessions" / "bbb" / "tree.json"
        tree = json.loads(tree_path.read_text())
        tree["structure"][1]["summary"] = "summary of p2"
        tree_path.write_text(json.dumps(tree))
        self.index("aaa", SESSION_RECALL_TEST_NO_BIRTHTIME="1")
        aaa = {n["node_id"]: n for n in self.session("aaa", "tree.json")["structure"]}
        self.assertEqual(aaa["p2"]["summary"], "summary of p2")
        self.assertEqual(self.node_ids("bbb"), ["p3"])
        self.assertEqual(self.session("bbb", "meta.json")["forked_from"], ["aaa"])
        self.assertEqual(self.session("bbb", "tree.json")["structure"][0]["mirror_lines"][0], 1)
        self.assertEqual(self.index("bbb"), "bbb unchanged")

    @unittest.skipUnless(sys.platform in ("darwin", "win32"), "needs file birth time")
    def test_older_jsonl_by_birth_time_wins_a_tie(self):
        shared = [user("p1", "shared one", at(0)), reply("r1", at(1)), user("p2", "shared two", at(2))]
        self.write("bbb", shared + [user("p3", "fork only", at(5))])
        time.sleep(0.05)
        self.write("aaa", shared)
        self.index("aaa")
        self.index("bbb")
        self.assertEqual((self.node_ids("aaa"), self.node_ids("bbb")), ([], ["p1", "p2", "p3"]))


if __name__ == "__main__":
    unittest.main()
