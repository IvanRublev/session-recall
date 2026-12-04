"""Vectors on the go through the daemon: the Stop hook, the capped child, the sweep and status (ticket 06)."""

import json
import os
import signal
import subprocess
import sys
import unittest

import test_mirror_index as base
from harness import Env
from test_daemon import DaemonCase, wait_for

FAKE = {"SESSION_RECALL_TEST_FAKE_EMBED": "1"}
OLD = "2025-12-01T10:%02d:00.000Z"  # before setup finished (2026-01-01)
NEW = base.at  # after


def old(minute):
    return OLD % minute


class VectorCase(DaemonCase):
    def setUp(self):
        self.env = Env()
        self.addCleanup(self.env.close)
        self.env.mark_set_up(embed=True)

    def stop(self, sid, **extra):
        out = self.env.run_hook("Stop", {"session_id": sid}, nth=0, **dict(FAKE, **extra))
        self.assertEqual((out.returncode, out.stdout), (0, ""))

    def meta(self, sid):
        return json.loads((self.env.data / "sessions" / sid / "meta.json").read_text())

    def meta_vectors(self, sid):
        try:
            return self.meta(sid)["vectors"]
        except OSError:
            return False

    def segment_lines(self):
        """{segment file name: sorted JSONL lines}"""
        out = self.run_py(
            """
import json
from pathlib import Path
import numpy
root = Path(%r) / "vectors"
print(json.dumps({p.name: sorted(numpy.load(str(p))[:, 2].tolist()) for p in sorted(root.glob("*.ids.npy"))}))
"""
            % str(self.env.data)
        )
        return json.loads(out.stdout)

    def found(self, *words):
        return self.env.run_skill(*words, **FAKE).stdout

    def talk(self, prompts, stamp=NEW, sid="s1"):
        """A session of prompts with a reply after each: JSONL lines 1, 2, 3, 4, ..."""
        records = []
        for i, text in enumerate(prompts):
            records += [
                base.user("%s-u%d" % (sid, i), text, stamp(i * 2)),
                base.reply("answer to " + text, stamp(i * 2 + 1)),
            ]
        return records


class StopHookTest(VectorCase):
    def test_new_text_of_the_current_session_becomes_searchable_after_its_stop_hook(self):
        self.write("s1", self.talk(["first plain prompt", "second plain prompt"]))
        self.start(**FAKE)
        self.assertNotIn("[s1]", self.found("quokka"))
        self.write("s1", self.talk(["first plain prompt", "second plain prompt", "now the quokka appears"]))
        self.stop("s1")
        wait_for(lambda: "[s1]" in self.found("quokka"))

    def test_a_session_with_a_prompt_after_setup_gets_vectors_for_every_message_and_grows_by_new_segments(self):
        self.write("s1", self.talk(["alpha", "beta"]))
        self.stop("s1")
        wait_for(lambda: self.meta_vectors("s1"))
        first = self.segment_lines()
        self.assertEqual(first, {"chunks-000.ids.npy": [1, 2, 3, 4]})
        self.write("s1", self.talk(["alpha", "beta", "gamma"]))
        self.stop("s1")
        wait_for(lambda: len(self.segment_lines()) == 2)
        self.assertEqual(self.segment_lines(), {"chunks-000.ids.npy": [1, 2, 3, 4], "chunks-001.ids.npy": [5, 6]})

    def test_a_resumed_old_session_gets_vectors_for_all_its_messages_not_only_the_new_ones(self):
        records = self.talk(["old one", "old two"], stamp=old)
        self.write("s1", records)
        self.stop("s1")
        wait_for(lambda: "[s1]" in self.found("old"))
        self.assertFalse((self.env.data / "vectors").exists())  # keyword-only: no typed prompt after setup
        self.assertFalse(self.meta("s1")["vectors"])
        self.write("s1", records + self.talk(["new three"], stamp=lambda m: NEW(m + 4))[:2])
        self.stop("s1")
        wait_for(lambda: self.meta_vectors("s1"))
        self.assertEqual(self.segment_lines(), {"chunks-000.ids.npy": [1, 2, 3, 4, 5, 6]})

    def test_the_history_pass_gives_vectors_only_to_a_session_with_a_prompt_after_the_finish_record(self):
        self.write("hist", self.talk(["history alpha", "history beta"], stamp=old, sid="hist"))
        self.write("live", self.talk(["live alpha", "live beta"], sid="live"))
        self.start(**FAKE)
        self.assertIn("indexed", self.index("hist"))  # what setup's history pass asks of the daemon, session by session
        self.assertIn("indexed", self.index("live"))
        wait_for(lambda: self.meta_vectors("live"))
        self.assertFalse(self.meta("hist")["vectors"])
        self.assertEqual(self.segment_lines(), {"chunks-000.ids.npy": [1, 2, 3, 4]})

    def test_a_session_the_stop_hook_indexed_during_the_history_pass_counts_as_unchanged_there(self):
        self.write("live", self.talk(["live alpha", "live beta"], sid="live"))
        self.stop("live")
        wait_for(lambda: self.meta_vectors("live"))
        self.assertIn("unchanged", self.index("live"))  # what setup's pass gets for it: no second indexing

    def test_the_status_command_counts_indexed_sessions_with_vectors_and_summarized(self):
        self.write("s1", self.talk(["alpha", "beta"]))
        self.write("s2", self.talk(["gamma", "delta"], stamp=old, sid="s2"))
        self.stop("s1")
        self.stop("s2")
        wait_for(lambda: self.meta_vectors("s1") and self.indexed("s2"))
        out = self.env.run_skill("status", **FAKE)
        self.assertEqual(
            out.stdout.strip(),
            "sessions indexed: 2, with vectors: 1, summarized: 0\nindexing: on\ninteractive recall: on",
        )


class MeaningTest(VectorCase):
    def test_the_daemon_embeds_the_query_with_the_real_model_and_a_vector_match_without_shared_words_ranks_first(self):
        self.write(
            "deploy",
            self.talk(
                [
                    "we ship the web application to production servers every friday",
                    "rollout to the live cluster needs a smoke test",
                ],
                sid="deploy",
            ),
        )
        self.write(
            "bread",
            self.talk(
                ["my sourdough loaf came out dense and sour", "proofing the dough overnight in the fridge helps"],
                sid="bread",
            ),
        )
        self.start()
        for sid in ("deploy", "bread"):
            self.stop(sid, SESSION_RECALL_TEST_FAKE_EMBED=None)
        wait_for(lambda: self.meta_vectors("deploy") and self.meta_vectors("bread"), 120)
        out = self.env.run_skill("how", "do", "we", "release", "software", "to", "customers")
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertRegex(out.stdout.splitlines()[0], r"\[deploy\]$")


class SweepTest(VectorCase):
    def setUp(self):
        super().setUp()
        self.env.data.mkdir(exist_ok=True)
        (self.env.data / "config.json").write_text(json.dumps({"sweep_minutes": 0.02, "max_segments": 2}))

    def vector_files(self):
        return (
            sorted(p.name for p in (self.env.data / "vectors").glob("*.ids.npy"))
            if (self.env.data / "vectors").exists()
            else []
        )

    def test_the_sweep_indexes_and_embeds_a_session_whose_stop_hook_never_ran(self):
        self.start(**FAKE)
        self.write("s1", self.talk(["a sweep only quokka", "second"]))
        wait_for(lambda: "[s1]" in self.found("quokka"))
        wait_for(lambda: self.vector_files())

    def test_a_deleted_jsonl_leaves_the_results_after_the_sweep_with_everything_of_the_session(self):
        path = self.write("s1", self.talk(["a quokka prompt", "second"]))
        self.write("s2", self.talk(["another quokka", "second"], sid="s2"))
        self.start(**FAKE)
        for sid in ("s1", "s2"):
            self.stop(sid)
        wait_for(lambda: self.meta_vectors("s1") and self.meta_vectors("s2"))
        path.unlink()
        wait_for(lambda: "[s1]" not in self.found("quokka"))
        self.assertIn("[s2]", self.found("quokka"))
        self.assertFalse((self.env.data / "sessions" / "s1").exists())
        self.assertEqual(json.loads((self.env.data / "sessions.json").read_text()), {"1": "s2"})
        self.assertEqual(
            self.segment_lines(), {"chunks-%03d.ids.npy" % n: [1, 2, 3, 4] for n in [self.segment_number()]}
        )
        out = self.run_py("from session_recall.index import keyword; print(keyword.search('quokka'))")
        self.assertNotIn("s1", out.stdout)

    def segment_number(self):
        return int(self.vector_files()[0][7:10])

    def test_the_sweep_merges_the_segments_into_one_when_they_pass_max_segments(self):
        self.start(**FAKE)
        for n in range(2, 5):
            self.write("s1", self.talk(["prompt %d" % i for i in range(n)]))
            self.stop("s1")
            wait_for(lambda: len(self.segment_lines()) >= 1 and sum(map(len, self.segment_lines().values())) == 2 * n)  # noqa: B023 (runs within this iteration)
        wait_for(lambda: len(self.vector_files()) == 1)
        self.assertEqual(sorted(sum(self.segment_lines().values(), [])), [1, 2, 3, 4, 5, 6, 7, 8])


class ChildTest(VectorCase):
    def children(self):
        listing = subprocess.run(["ps", "-axo", "pid,ppid,nice,command"], capture_output=True, text=True).stdout
        return [line.split(None, 3) for line in listing.splitlines() if "session_recall.vector.embedder" in line]

    def test_embedding_runs_in_one_low_priority_child_that_ends_when_the_daemon_is_killed(self):
        self.write("s1", self.talk(["alpha", "beta"]))
        daemon = self.start(**FAKE)
        self.stop("s1")
        kids = wait_for(lambda: [k for k in self.children() if int(k[1]) == daemon["pid"]])
        self.assertEqual(len(kids), 1)
        if sys.platform != "win32":
            self.assertGreaterEqual(int(kids[0][2]), 19)
        pid = int(kids[0][0])
        os.kill(daemon["pid"], signal.SIGKILL)

        def gone():
            try:
                os.kill(pid, 0)
            except OSError:
                return True

        wait_for(gone, 30)


if __name__ == "__main__":
    unittest.main()
