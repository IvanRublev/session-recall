"""Vectors on the go through the daemon: the Stop hook and the capped child (ticket 06)."""

import os
import signal
import subprocess
import sys
import unittest

from daemon_fixtures import wait_for
from vector_fixtures import FAKE, NEW, VectorCase, old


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
        wait_for(
            lambda: "embedding 0" in self.env.run_skill("status", **FAKE).stdout
        )  # the job leaves the queue after its store
        out = self.env.run_skill("status", **FAKE)
        self.assertEqual(
            out.stdout.strip(),
            "sessions indexed: 2, with vectors: 1, summarized: 0\nindex queue: 2 sessions waiting (embedding 0, summary 2)\nindexing: on\ninteractive recall: on",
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
