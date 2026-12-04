"""The explicit Haiku pipeline through the skill, the daemon and the fake `claude` (ticket 08)."""

import json
import re
import subprocess
import time
import unittest

import test_mirror_index as base
from harness import REPO
from test_daemon import DaemonCase, wait_for
from test_keyword_search import SearchCase, ts

SESSIONS = r"\"prompts\""  # in the body of message 1
NODES = r"\"text\""  # in the body of message 2, or of the only message
NO_CLAUDE = {"PATH": "/usr/bin:/bin"}


def picks(*ids, verdict="yes", needs_past=True):
    return {"needs_past": needs_past, "picks": [{"id": i, "verdict": verdict} for i in ids]}


class ExplicitCase(SearchCase, DaemonCase):
    def setUp(self):
        super().setUp()
        self.env.data.mkdir(exist_ok=True)
        self.configure()
        self.fake = self.env.fake_claude

    def configure(self, **values):
        (self.env.data / "config.json").write_text(json.dumps(dict({"haiku_timeout_s": 5}, **values)))

    def crowd(self, n, project="-p%d", **kw):
        """Sessions c0..c<n-1>, each with its own project, 10 days older than the one before; all match `quartz`."""
        for i in range(n):
            self.make(
                "c%d" % i,
                ["quartz widget %d notes" % i, "followup %d" % i],
                ["answer about quartz %d" % i, "done %d" % i],
                project=project % i,
                days=i * 10,
                **kw,
            )

    def run_search(self, *words, **extra):
        out = self.env.run_skill(*words, **dict(base.TZ, **extra))
        self.assertEqual(out.returncode, 0, out.stderr)
        return out.stdout

    def bodies(self):
        """The JSON body of every message sent to the fake."""
        return [json.loads(json.loads(c["stdin"])["message"]["content"]) for c in self.fake.calls() if c["stdin"]]

    def tree(self, sid):
        return json.loads((self.env.data / "sessions" / sid / "tree.json").read_text())


class ProcessTest(ExplicitCase):
    def test_two_levels_go_to_one_process_with_the_pinned_flags_and_one_stdin_line_each(self):
        self.crowd(5)
        self.fake.can(picks("s0", "s1"), match=SESSIONS)
        self.fake.can(picks("s0n0"), match=NODES)
        out = self.run_search("quartz", CLAUDE_CODE_SESSION_ID="outer", CLAUDECODE="1")
        calls = [c for c in self.fake.calls() if c["stdin"]]
        self.assertEqual(len(calls), 2)
        self.assertEqual(calls[0]["pid"], calls[1]["pid"])
        args = calls[0]["args"]
        self.assertEqual(
            args[:7], ["-p", "--no-session-persistence", "--model", "haiku", "--safe-mode", "--effort", "medium"]
        )
        self.assertEqual(args[7], "--system-prompt")
        self.assertEqual(args[9:11], ["--tools", ""])
        schema = json.loads(args[12])
        self.assertEqual(sorted(schema["properties"]), ["needs_past", "picks"])
        self.assertEqual(args[11], "--json-schema")
        self.assertEqual(args[13:], ["--input-format", "stream-json", "--output-format", "stream-json", "--verbose"])
        self.assertEqual(calls[0]["env"], {})
        first = json.loads(calls[0]["stdin"])
        self.assertEqual((first["type"], first["message"]["role"]), ("user", "user"))
        one, two = self.bodies()
        self.assertEqual(one["question"], "quartz")
        self.assertEqual([i["id"] for i in one["items"]], ["s0", "s1", "s2", "s3", "s4"])
        self.assertEqual(sorted(one["items"][0]), ["date", "id", "project", "prompts", "summary"])
        self.assertEqual(one["items"][0]["prompts"], 2)
        self.assertEqual({i["id"] for i in two["items"]}, {"s0n0", "s0n1", "s1n0", "s1n1"})
        self.assertIn("historical context", out)

    def test_the_output_has_the_historical_header_newest_first_pointers_and_progress_on_stderr(self):
        self.crowd(5)
        self.fake.can(picks("s4", "s0", "s2"), match=SESSIONS)
        self.fake.can(picks("s4n0", "s0n0", "s2n0"), match=NODES)
        done = self.env.run_skill("quartz", "widget", **base.TZ)
        out = done.stdout.split("\n\n", 1)[1]
        lines = out.splitlines()
        self.assertEqual(lines[0], 'session-recall: historical context from past sessions, for "quartz widget"')
        self.assertRegex(
            lines[1],
            r"^Now: \d{4}-\d\d-\d\d \d\d:\d\d[+-]\d{4}\. These are records of earlier conversations, newest first",
        )
        self.assertEqual(re.findall(r"^\d\. .* · (-p\d) ·", out, re.M), ["-p0", "-p2", "-p4"])
        self.assertIn("asking Haiku about 5 sessions", done.stderr)
        self.assertIn("asking Haiku about the prompts of 3 sessions", done.stderr)

    def test_a_dash_reads_the_question_from_stdin_so_shell_characters_in_it_stay_text(self):
        self.crowd(3)
        self.fake.can(picks("s1n0"), match=NODES)
        question = "what's the quartz widget (config)?# *"
        done = subprocess.run(
            ["bash", str(REPO / "scripts" / "skill.sh"), "-"],
            input=question + "\n",
            capture_output=True,
            text=True,
            env=self.env.env(**base.TZ),
        )
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn('for "%s"' % question, done.stdout)

    def test_three_or_fewer_candidates_get_one_message_of_prompt_nodes(self):
        self.crowd(3)
        self.fake.can(picks("s1n0"), match=NODES)
        out = self.run_search("quartz")
        [body] = self.bodies()
        self.assertEqual(len(body["items"]), 6)
        self.assertEqual(body["items"][2]["id"], "s1n0")
        self.assertIn("quartz widget 1 notes", out.split("historical context")[1])

    def test_the_current_session_is_never_a_candidate_and_a_subagent_sees_the_same(self):
        self.crowd(5)
        self.fake.can(picks("s0"), match=SESSIONS)
        self.fake.can(picks("s0n0"), match=NODES)
        out = self.run_search("quartz", CLAUDE_CODE_SESSION_ID="c0")
        self.assertNotIn("[c0]", out)
        self.assertNotIn("quartz widget 0 notes", json.dumps(self.bodies()))
        self.assertEqual([i["id"] for i in self.bodies()[0]["items"]], ["s0", "s1", "s2", "s3"])

    def test_several_requests_at_once_each_get_their_own_process_and_none_ends_another(self):
        self.crowd(5)
        self.fake.can(picks("s0"), match=SESSIONS)
        self.fake.can(picks("s0n0"), match=NODES)
        procs = [
            subprocess.Popen(
                ["bash", str(REPO / "scripts" / "skill.sh"), "quartz"],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                env=self.env.env(**base.TZ),
            )
            for _ in range(3)
        ]
        outs = [p.communicate(timeout=60)[0] for p in procs]
        self.assertEqual([p.returncode for p in procs], [0, 0, 0])
        self.assertTrue(all("historical context" in o for o in outs), outs)
        self.assertEqual(len({c["pid"] for c in self.fake.calls()}), 3)


class SkillTest(unittest.TestCase):
    def test_the_skill_runs_the_command_under_the_longest_bash_timeout(self):
        skill = (REPO / "skills" / "session-recall" / "SKILL.md").read_text()
        self.assertIn("`timeout` parameter set to 600000", skill)
        from session_recall.core import config

        self.assertLess(config.DEFAULTS["explicit_timeout_s"], 600)
        self.assertEqual(config.DEFAULTS["explicit_candidates"], 30)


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


class FailureTest(ExplicitCase):
    def setUp(self):
        super().setUp()
        self.crowd(5)
        self.fake.can(picks("s0"), match=SESSIONS)
        self.fake.can(picks("s0n0"), match=NODES)

    def top_10(self, out):
        self.assertEqual(len([ln for ln in out.splitlines() if re.search(r"\[c\d\]$", ln)]), 5)

    def test_an_expired_login_prints_the_top_10_then_the_fix(self):
        self.fake.fail("login")
        out = self.run_search("quartz")
        self.top_10(out)
        self.assertIn("claude login expired: run claude /login", out.splitlines()[-1])

    def test_no_claude_cli_prints_the_top_10_then_not_found(self):
        self.env.stop_daemon()
        wait_for(lambda: self.ask() is None)
        out = self.run_search("quartz", **NO_CLAUDE)
        self.top_10(out)
        self.assertIn("claude CLI not found", out.splitlines()[-1])

    def test_a_hang_or_malformed_output_is_retried_once_then_kills_the_search_and_prints_the_failure(self):
        self.configure(haiku_timeout_s=1)
        self.fake.fail("hang")
        out = self.run_search("quartz")
        self.top_10(out)
        self.assertIn("timed out", out.splitlines()[-1])
        self.assertEqual(len(self.fake.calls()), 2)
        self.fake.recover()
        self.fake.fail("malformed")
        out = self.run_search("quartz")
        self.assertIn("malformed", out.splitlines()[-1])
        self.assertNotIn("historical context", out)

    def test_one_malformed_start_is_recovered_by_the_retry(self):
        self.fake.fail("malformed", times=1)
        out = self.run_search("quartz")
        self.assertIn("historical context", out)

    def test_a_usage_limit_prints_the_top_10_at_once_then_waits_for_the_reset_and_prints_the_pointers(self):
        reset = int(time.time()) + 5
        self.fake.usage_limit(reset)
        proc = subprocess.Popen(
            ["bash", str(REPO / "scripts" / "skill.sh"), "quartz"],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            env=self.env.env(**base.TZ),
        )
        self.addCleanup(proc.kill)
        header = [proc.stdout.readline() for _ in range(5)]
        self.assertTrue(all(re.search(r"\[c\d\]$", ln.strip()) for ln in header), header)
        self.assertLess(time.time(), reset)
        self.assertIsNone(proc.poll())
        wait_for(lambda: self.fake.calls())
        time.sleep(max(0, reset + 0.5 - time.time()))
        (self.fake.state / "usage_limit").unlink()
        rest = proc.communicate(timeout=60)[0]
        self.assertIn("historical context", rest)
        self.assertGreaterEqual(time.time(), reset)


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
