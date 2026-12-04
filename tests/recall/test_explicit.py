"""The explicit Haiku pipeline: the session level and the node level (ticket 08)."""

import json
import re
import unittest

from explicit_case import NODES, SESSIONS, ExplicitCase, picks


class SessionLevelTest(ExplicitCase):
    def test_a_session_without_a_summary_gets_its_first_3_prompts_and_its_best_message_in_at_most_600_characters(self):
        self.make(
            "only",
            ["first prompt here", "second prompt here", "third prompt here", "fourth prompt", "fifth prompt"],
            ["a", "b", "c", "d", "the zq7flange handler is in " + "filler " * 80 + "the fix"],
            project="-only",
        )
        self.crowd(4)
        self.fake.can(picks(), match=SESSIONS)
        out = self.run_search("zq7flange", "quartz")
        item = next(i for i in self.bodies()[0]["items"] if i["project"] == "-only")
        self.assertLessEqual(len(item["summary"]), 600)
        for text in ("first prompt here", "second prompt here", "third prompt here"):
            self.assertIn(text, item["summary"])
        self.assertNotIn("fourth prompt", item["summary"])
        self.assertIn("zq7flange", item["summary"])
        self.assertIn("no sessions", out.splitlines()[-1])

    def test_a_summarized_session_sends_its_session_summary(self):
        self.crowd(5)
        path = self.env.data / "sessions" / "c2" / "tree.json"
        tree = json.loads(path.read_text())
        path.write_text(json.dumps(dict(tree, session_summary="what c2 found out")))
        self.fake.can(picks(), match=SESSIONS)
        self.run_search("quartz")
        item = next(i for i in self.bodies()[0]["items"] if i["project"] == "-p2")
        self.assertEqual(item["summary"], "what c2 found out")

    def test_haiku_keeping_no_session_ends_the_search_with_no_result_after_the_top_10(self):
        self.crowd(5)
        self.fake.can(picks(), match=SESSIONS)
        out = self.run_search("quartz")
        self.assertEqual(len(self.bodies()), 2)  # the empty reply has no known id: retried once
        self.assertEqual(len([ln for ln in out.splitlines() if ln.endswith("]")]), 5)
        self.assertNotIn("historical context", out)
        self.assertIn("no sessions", out)


class NodeLevelTest(ExplicitCase):
    def test_message_2_lists_the_nodes_of_the_yes_and_maybe_sessions_with_prompt_and_summary_or_longest_reply(self):
        self.crowd(5)
        path = self.env.data / "sessions" / "c1" / "tree.json"
        tree = json.loads(path.read_text())
        tree["structure"][0]["summary"] = "node summary of c1"
        path.write_text(json.dumps(tree))
        self.fake.can(picks("s0", "s1"), match=SESSIONS)
        self.fake.can(picks("s1n0"), match=NODES)
        self.run_search("quartz")
        items = {i["id"]: i["text"] for i in self.bodies()[1]["items"]}
        self.assertEqual(items["s1n0"], "quartz widget 1 notes -> node summary of c1")
        self.assertEqual(items["s0n0"], "quartz widget 0 notes -> answer about quartz 0")

    def test_over_the_token_limit_maybe_sessions_go_first_then_the_lowest_score(self):
        self.crowd(5)
        self.fake.can(
            {
                "needs_past": True,
                "picks": [
                    {"id": "s0", "verdict": "yes"},
                    {"id": "s1", "verdict": "maybe"},
                    {"id": "s2", "verdict": "yes"},
                    {"id": "s3", "verdict": "maybe"},
                ],
            },
            match=SESSIONS,
        )
        self.fake.can(picks("s0n0"), match=NODES)

        def sessions_sent(**config):
            self.configure(**config)
            (self.fake.state / "calls.jsonl").unlink(missing_ok=True)
            self.run_search("quartz")
            return {i["id"][:2] for i in self.bodies()[1]["items"]}, len(json.dumps(self.bodies()[1]))

        full, size = sessions_sent()
        self.assertEqual(full, {"s0", "s1", "s2", "s3"})
        self.assertEqual(sessions_sent(explicit_max_tokens=int(size * 0.6 / 4))[0], {"s0", "s2"})
        self.assertEqual(sessions_sent(explicit_max_tokens=int(size * 0.35 / 4))[0], {"s0"})

    def test_yes_nodes_become_pointers_capped_at_5_sessions_and_3_each_with_unknown_ids_dropped(self):
        for i in range(7):
            self.make(
                "c%d" % i,
                ["quartz %d" % k for k in range(5)],
                ["answer %d" % k for k in range(5)],
                project="-p%d" % i,
                days=i,
            )
        self.fake.can(picks(*["s%d" % i for i in range(7)]), match=SESSIONS)
        wanted = ["s%dn%d" % (i, k) for i in range(7) for k in (4, 3, 2, 1)] + ["s9n0", "bogus"]
        self.fake.can(picks(*wanted), match=NODES)
        out = self.run_search("quartz")
        shown = re.findall(r"^\d+\. .* · (-p\d) ·", out, re.M)
        self.assertEqual(len(shown), 15)
        self.assertEqual(sorted(set(shown)), ["-p0", "-p1", "-p2", "-p3", "-p4"])
        self.assertEqual({shown.count(p) for p in set(shown)}, {3})
        blocks = [b for b in out.split("\n\n") if " · -p0 ·" in b]
        self.assertEqual(
            {re.search(r'asked \(jsonl L\d+\): "(quartz \d)"', b).group(1) for b in blocks},
            {"quartz 4", "quartz 3", "quartz 2"},
        )

    def test_with_no_yes_one_maybe_node_per_session_is_a_possible_pointer(self):
        self.crowd(5)
        self.fake.can(picks("s0", "s1"), match=SESSIONS)
        self.fake.can(picks("s0n1", "s0n0", "s1n1", verdict="maybe"), match=NODES)
        out = self.run_search("quartz")
        items = re.findall(r"^\d+\. .*$", out.split("historical context")[1], re.M)
        self.assertEqual(len(items), 2)
        self.assertTrue(all("possible" in i for i in items), items)
        self.assertIn("followup 0", out)

    def test_a_reply_with_no_known_id_is_retried_once(self):
        self.crowd(5)
        self.fake.can(picks("s0"), match=SESSIONS)
        self.fake.can(picks("s9n9"), match=NODES)
        out = self.run_search("quartz")
        self.assertEqual(len(self.bodies()), 3)
        self.assertIn("no ", out.splitlines()[-1])


if __name__ == "__main__":
    unittest.main()
