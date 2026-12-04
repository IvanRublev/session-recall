import json

import test_mirror_index as base
from daemon_fixtures import DaemonCase
from harness import Env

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
