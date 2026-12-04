import json
import unittest

from index_case import IndexCase, at, reply, user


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


if __name__ == "__main__":
    unittest.main()
