"""The fixture of the explicit-search tests: sessions, the fake `claude` and the skill run."""

import json

import test_mirror_index as base
from test_daemon import DaemonCase
from test_keyword_search import SearchCase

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
