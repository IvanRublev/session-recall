import json

from harness import Env
from index_case import at, reply, user
from test_daemon import DaemonCase

WAIT = 1.2  # summary_wait_minutes 0.02
OLD = "2025-12-01T10:%02d:00.000Z"  # before setup finished (2026-01-01)
NO_CLAUDE = {"PATH": "/usr/bin:/bin"}


def answer(*ids, session="the session summary"):
    return {"node_summaries": {"n%d" % k: "summary of node %d" % k for k in ids}, "session_summary": session}


class SummaryCase(DaemonCase):
    def setUp(self):
        self.env = Env()
        self.addCleanup(self.env.close)
        self.env.mark_set_up(tantivy=True)
        self.env.data.mkdir(exist_ok=True)
        self.configure()

    def configure(self, **values):
        config = {"summary_wait_minutes": WAIT / 60, "haiku_timeout_s": 1, "haiku_retry_minutes": 0.02}
        config.update(values)
        (self.env.data / "config.json").write_text(json.dumps(config))

    def talk(self, prompts, stamp=at, sid="s1"):
        records = []
        for i, text in enumerate(prompts):
            records += [
                user("%s-u%d" % (sid, i), text, stamp(i * 2)),
                reply("answer to " + text, stamp(i * 2 + 1)),
            ]
        return records

    def stop(self, sid="s1", **extra):
        out = self.env.run_hook("Stop", {"session_id": sid}, nth=0, **extra)
        self.assertEqual((out.returncode, out.stdout), (0, ""))

    def tree(self, sid="s1"):
        return json.loads((self.env.data / "sessions" / sid / "tree.json").read_text())

    def meta(self, sid="s1"):
        return json.loads((self.env.data / "sessions" / sid / "meta.json").read_text())

    def summarized(self, sid="s1"):
        try:
            return self.meta(sid)["summarized"]
        except OSError:
            return False

    def status(self, **extra):
        return self.env.run_skill("status", **extra).stdout

    def notice(self, **extra):
        out = self.env.run_hook("SessionStart", {}, **extra)
        self.assertEqual(out.returncode, 0)
        return out.stdout

    def stdin(self, call):
        return json.loads(call["stdin"])

    def two_prompts(self, **start):
        self.write("s1", self.talk(["alpha prompt", "beta prompt"]))
        self.start(**start)
        self.stop(**start)
