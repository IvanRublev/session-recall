import json
import unittest

from search_case import SearchCase, ts
from index_case import user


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
        self.write("current", [user("c1", "x", ts(0)), user("c2", "y", ts(0, 1))], project="-here")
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


if __name__ == "__main__":
    unittest.main()
