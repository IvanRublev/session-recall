"""The pointers the explicit search prints: their excerpts, description and size (ticket 08)."""

import re
import unittest

import test_mirror_index as base
from explicit_case import NODES, ExplicitCase, picks
from test_keyword_search import ts


class PointerTest(ExplicitCase):
    def talk(self, prompt, replies, project="-pp"):
        records = [base.user("u0", prompt, ts(0, 0))]
        for i, text in enumerate(replies):
            records.append(base.reply(text, ts(0, i + 1)))
        records += [base.user("u1", "closing prompt", ts(0, 8)), base.reply("bye", ts(0, 9))]
        self.write("t1", records, project=project)
        self.index("t1")

    def pointer(self, *words, node="s0n0"):
        self.fake.can(picks(node), match=NODES)
        out = self.run_search(*words)
        return next(b for b in out.split("\n\n") if "-pp ·" in b)

    def excerpts(self, block):
        return re.findall(r"^   - \d{4}-\d\d-\d\d \d\d:\d\d (\w+) \(jsonl L(\d+)\): (.*)$", block, re.M)

    def test_a_hit_on_a_short_reply_gives_asked_hit_and_longest_in_conversation_order(self):
        self.talk("deploy question", ["checking the zq7term first", "x" * 300 + " the long closing answer"])
        got = self.excerpts(self.pointer("zq7term"))
        self.assertEqual([g[0] for g in got], ["asked", "hit", "longest"])
        self.assertEqual([int(g[1]) for g in got], [1, 2, 3])
        self.assertIn("zq7term", got[1][2])

    def test_a_hit_on_a_reply_that_comes_after_the_longest_keeps_conversation_order(self):
        self.talk("deploy question", ["y" * 300 + " the long answer", "then zq7term follow-up"])
        got = self.excerpts(self.pointer("zq7term"))
        self.assertEqual([(g[0], int(g[1])) for g in got], [("asked", 1), ("longest", 2), ("hit", 3)])

    def test_a_hit_on_the_longest_reply_gives_no_separate_hit_line(self):
        self.talk("deploy question", ["short status", "the zq7term answer " + "z" * 300])
        got = self.excerpts(self.pointer("zq7term"))
        self.assertEqual([g[0] for g in got], ["asked", "longest"])
        self.assertEqual(int(got[1][1]), 3)

    def test_a_hit_on_the_prompt_gives_asked_and_longest(self):
        self.talk("deploy zq7term question", ["status", "the long answer " + "z" * 300])
        got = self.excerpts(self.pointer("zq7term"))
        self.assertEqual([(g[0], int(g[1])) for g in got], [("asked", 1), ("longest", 3)])

    def test_a_node_with_no_keyword_hit_takes_its_prompt_as_the_hit(self):
        self.talk("deploy zq7term question", ["status", "the long answer " + "z" * 300])
        got = self.excerpts(self.pointer("zq7term", node="s0n1"))
        self.assertEqual([(g[0], int(g[1])) for g in got], [("asked", 4), ("longest", 5)])

    def test_each_pointer_has_one_line_description_both_paths_with_ranges_and_the_first_prompt(self):
        self.talk("deploy question", ["checking the zq7term first", "the long closing answer"])
        block = self.pointer("zq7term")
        lines = block.splitlines()
        self.assertRegex(lines[0], r'^\d+\. \d{4}-\d\d-\d\d \d\d:\d\d[+-]\d{4} · .*-pp · session "deploy question"$')
        self.assertRegex(lines[1], r"^   jsonl: %s/-pp/t1\.jsonl \(L1-3\)$" % re.escape(str(self.env.projects)))
        self.assertRegex(lines[2], r"^   mirror: %s/sessions/t1/mirror\.md \(L1-\d+\)$" % re.escape(str(self.env.data)))
        self.assertNotIn("\n\n", block)
        self.assertTrue(lines[3].startswith("   ") and not lines[3].startswith("   -"))

    def test_the_output_stays_under_10000_characters_trimming_excerpts_first(self):
        for i in range(3):
            self.make(
                "big%d" % i,
                ["quartz big %d" % k + " p" * 400 for k in range(4)],
                ["quartz reply %d " % k + "word " * 600 for k in range(4)],
                project="-big%d" % i,
                days=i,
            )
        self.fake.can(picks(*["s%dn%d" % (i, k) for i in range(3) for k in range(3)]), match=NODES)
        out = self.run_search("quartz")
        pointers = out.split("historical context")[1]
        self.assertLess(len(pointers), 10000)
        self.assertEqual(len(re.findall(r"^\d+\. ", pointers, re.M)), 9)
        self.assertTrue(re.search(r"asked \(jsonl L\d+\): \"quartz big", pointers))
        longest = max(len(m) for m in re.findall(r'\(jsonl L\d+\): "(.*)"$', pointers, re.M))
        self.assertLess(longest, 400)


if __name__ == "__main__":
    unittest.main()
