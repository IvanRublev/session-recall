"""Vectors on the go through the daemon: the sweep (ticket 06)."""

import json
import unittest

from daemon_fixtures import wait_for
from vector_fixtures import FAKE, VectorCase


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


if __name__ == "__main__":
    unittest.main()
