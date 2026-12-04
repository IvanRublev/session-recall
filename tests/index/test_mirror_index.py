import shutil
import unittest

# other test files build on these helpers through this module
from index_case import EXAMPLES, TZ, IndexCase, at, reply, tool, tool_result, user  # noqa: F401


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


if __name__ == "__main__":
    unittest.main()
