import json
import os
import re
import subprocess
import time
import unittest
from datetime import datetime, timedelta, timezone

import test_mirror_index as base
from harness import REPO

DAY = 86400


def ts(days, step=0):
    """A record time `days` ago; a larger `step` is a little later, all within the last 10 minutes."""
    moment = datetime.now(timezone.utc) - timedelta(days=days, minutes=10 - step)
    return moment.strftime("%Y-%m-%dT%H:%M:%S.000Z")


class SearchCase(base.IndexCase):
    def make(self, sid, prompts, replies=(), project="-proj", days=0):
        """Writes and indexes a session: prompts[i] is followed by replies[i] when there is one."""
        records = []
        for i, text in enumerate(prompts):
            records.append(base.user("%s-u%d" % (sid, i), text, ts(days, i * 2)))
            if i < len(replies):
                records.append(base.reply(replies[i], ts(days, i * 2 + 1)))
        self.write(sid, records, project=project)
        self.index(sid)

    def search(self, *words, current=None):
        extra = {"CLAUDE_CODE_SESSION_ID": current} if current else {}
        out = self.env.run_skill(*words, **extra)
        self.assertEqual(out.returncode, 0, out.stderr)
        return out.stdout

    def found(self, *words, **kw):
        return re.findall(r"\[([^\]\s]+)\]$", self.search(*words, **kw), re.M)

    def py(self, code):
        """Runs `code` in the venv with the plugin's source on the path; returns stdout."""
        out = subprocess.run(
            [str(self.env.venv_python), "-c", "import sys; sys.path.insert(0, %r)\n%s" % (str(REPO / "src"), code)],
            capture_output=True,
            text=True,
            env=self.env.env(),
        )
        self.assertEqual(out.returncode, 0, out.stderr)
        return out.stdout.strip()

    def doc_count(self):
        return int(self.py("from session_recall.index import keyword; print(keyword.doc_count())"))


class RankTest(SearchCase):
    def test_session_found_only_by_an_exact_identifier_reaches_the_top_10(self):
        for i in range(12):
            self.make(
                "crowd-%02d" % i, ["deploy the build pipeline", "deploy again"], ["deploy done", "deploy finished"]
            )
        self.make("target", ["tidy up", "one more thing"], ["it is the zq7_flange_handler call", "ok"])
        self.assertLess(self.found("deploy", "zq7_flange_handler").index("target"), 10)

    def test_project_boost_reorders_two_otherwise_equal_sessions(self):
        self.make("aaa-other", ["quartz widget notes", "more"], project="-other")
        self.make("zzz-here", ["quartz widget notes", "more"], project="-here")
        self.write("current", [base.user("c1", "x", ts(0)), base.user("c2", "y", ts(0, 1))], project="-here")
        self.assertEqual(self.found("quartz"), ["aaa-other", "zzz-here"])
        self.assertEqual(self.found("quartz", current="current"), ["zzz-here", "aaa-other"])

    def test_recency_decay_reorders_two_otherwise_equal_sessions(self):
        self.make("old-s", ["quartz widget notes", "more"], days=180)
        self.make("new-s", ["quartz widget notes", "more"], days=0)
        self.assertEqual(self.found("quartz"), ["new-s", "old-s"])

    def test_final_score_follows_the_decay_formula_and_its_config(self):
        self.make("s90", ["quartz widget notes", "more"], days=90)
        self.assertIn("0.0138", self.search("quartz"))
        (self.env.data / "config.json").write_text(json.dumps({"decay_floor": 0.5}))
        self.assertIn("0.0123", self.search("quartz"))
        (self.env.data / "config.json").write_text(json.dumps({"decay_half_life_days": 30}))
        self.assertIn("0.0118", self.search("quartz"))

    def test_current_session_is_left_out(self):
        self.make("sa", ["quartz widget notes", "more"])
        self.make("sb", ["quartz widget notes", "more"])
        self.assertEqual(self.found("quartz", current="sa"), ["sb"])

    def test_current_session_does_not_use_up_the_top_500(self):
        self.make("cur", ["quartz " * 5, "more"], ["quartz " * 5] * 2)
        self.make("other", ["quartz widget notes", "more"])
        self.py(
            "from session_recall.index import keyword; keyword.TOP_MESSAGES = 1\n"
            "assert [h[0] for h in keyword.search('quartz', 'cur')] == ['other']"
        )

    def test_out_of_range_period_is_a_missing_session_not_a_traceback(self):
        out = self.env.run_skill("index", "9999-12")
        self.assertEqual((out.returncode, out.stderr), (1, ""))

    def test_query_punctuation_cannot_break_the_search(self):
        self.make("s1", ["deploy the pipeline", "more"])
        for words in (['"deploy:'], ["[pipeline]", "(AND"], ["deploy", "OR", "NOT", "-pipeline*"]):
            self.assertEqual(self.found(*words), ["s1"])
        self.assertEqual(self.found("foo:bar", "\\"), [])
        self.assertIn("no matches", self.search("::", "()"))

    def test_prints_top_10_with_date_project_first_prompt_and_score(self):
        for i in range(12):
            self.make("s%02d" % i, ["quartz widget notes", "more"], project="-proj-x")
        lines = [ln for ln in self.search("quartz").splitlines() if ln.strip()]
        self.assertEqual(len(lines), 11)  # the fake claude has no canned answer: the Haiku stage ends with its failure
        self.assertTrue(lines.pop().startswith("session-recall: claude"))
        self.assertRegex(lines[0], r"^1\. \d{4}-\d{2}-\d{2}  -proj-x  quartz widget notes  0\.0\d{3}  \[s\d\d\]$")

    def test_empty_index_and_no_match_give_messages_not_errors(self):
        self.assertIn("nothing indexed", self.search("quartz"))
        self.make("s1", ["deploy the pipeline", "more"])
        self.assertIn("no matches", self.search("quartz"))


class KeywordIndexTest(SearchCase):
    def test_every_prompt_and_claude_text_message_is_one_document_and_rewrites_add_none(self):
        self.write(
            "s1",
            [
                base.user("u1", "first", ts(0)),
                base.reply("answer", ts(0, 1)),
                base.tool_result(ts(0, 2)),
                base.user("u2", "second", ts(0, 3)),
                base.reply("answer two", ts(0, 4)),
            ],
        )
        self.index("s1")
        self.assertEqual(self.doc_count(), 4)
        self.py("from session_recall.index.indexer import index_session; index_session('s1', force=True)")
        self.assertEqual(self.doc_count(), 4)

    def test_a_growing_session_only_adds_documents(self):
        self.make("s1", ["first", "second"], ["answer", "answer two"])
        self.assertEqual(self.doc_count(), 4)
        path = self.env.projects / "-proj" / "s1.jsonl"
        with open(path, "a") as f:
            f.write(json.dumps(base.user("u3", "third", ts(0, 8))) + "\n")
        self.index("s1")
        self.assertEqual(self.doc_count(), 5)

    def test_deleting_a_session_deletes_its_documents_by_sid(self):
        self.make("s1", ["first", "second"], ["answer", "answer two"])
        self.make("s2", ["third", "fourth"])
        self.py("from session_recall.index import keyword; keyword.delete_session('s1')")
        self.assertEqual(self.doc_count(), 2)
        self.assertEqual(self.found("third"), ["s2"])

    def test_documents_carry_sid_and_the_jsonl_line(self):
        self.make("s1", ["first", "second"], ["the needle reply", "ok"])
        hits = json.loads(
            self.py(
                "import json; from session_recall.index import keyword; "
                "print(json.dumps([h[:2] for h in keyword.search('needle')]))"
            )
        )
        self.assertEqual(hits, [["s1", 2]])

    def test_body_is_cut_at_4000_characters(self):
        self.make("s1", ["first", "second"], ["pad " * 975 + "needlea", "pad " * 1050 + "needleb"])
        self.assertEqual(self.found("needlea"), ["s1"])
        self.assertIn("no matches", self.search("needleb"))


class IndexCommandTest(SearchCase):
    def file(self, sid, mtime):
        self.write(sid, [base.user(sid + "-1", "one", ts(0)), base.user(sid + "-2", "two", ts(0, 1))])
        path = self.env.projects / "-proj" / (sid + ".jsonl")
        os.utime(str(path), (mtime, mtime))

    def run_index(self, *args):
        out = self.env.run_skill("index", *args, **base.TZ)
        self.assertEqual(out.returncode, 0, out.stderr)
        return out.stdout

    def check(self, arg, ages_in_days, inside):
        now = time.time()
        for sid, age in ages_in_days.items():
            self.file(sid, now - age * DAY)
        self.run_index(arg)
        self.assertEqual({s for s in ages_in_days if self.indexed(s)}, set(inside))

    def test_relative_days(self):
        self.check("30d", {"a": 5, "b": 20, "c": 45, "d": 400}, ["a", "b"])

    def test_relative_weeks(self):
        self.check("12w", {"a": 70, "b": 100}, ["a"])

    def test_relative_months(self):
        self.check("6m", {"a": 150, "b": 220}, ["a"])

    def test_month(self):
        def stamp(y, m, d):
            return datetime(y, m, d, 12).timestamp()

        for sid, when in {"a": stamp(2026, 3, 15), "b": stamp(2026, 2, 15), "c": stamp(2026, 4, 15)}.items():
            self.file(sid, when)
        self.run_index("2026-03")
        self.assertEqual([s for s in "abc" if self.indexed(s)], ["a"])

    def test_no_argument_indexes_every_session_not_yet_indexed_without_vectors_or_haiku(self):
        now = time.time()
        for sid, age in {"a": 5, "b": 400, "c": 900}.items():
            self.file(sid, now - age * DAY)
        self.assertIn("indexed 3, unchanged 0", self.run_index())
        self.assertIn("indexed 0, unchanged 3", self.run_index())
        self.assertEqual(self.doc_count(), 6)
        self.assertEqual(self.env.fake_claude.calls(), [])
        self.assertFalse((self.env.data / "vectors").exists())

    def test_single_session_id_still_prints_its_status_line(self):
        self.file("a", time.time())
        self.assertEqual(self.run_index("a").strip(), "a indexed: 2 nodes")


if __name__ == "__main__":
    unittest.main()
