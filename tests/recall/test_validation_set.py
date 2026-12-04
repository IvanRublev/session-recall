"""The 22 labelled queries of docs/session-recall-validation-set.md through explicit search over the 15 fixture
sessions, with the fake `claude` replaying the recorded Haiku judgements (ticket 10)."""

import json
import os
import re
import shutil
import tempfile
import time
import unittest
from pathlib import Path

import haiku_replay
import test_mirror_index as base
from harness import REPO, Env

DOCS = REPO / "docs"
EXAMPLES = REPO / "tests" / "_fixtures" / "examples"
HAIKU = EXAMPLES / "haiku"
FIXTURE_ENV = dict(base.TZ, SESSION_RECALL_TEST_NO_BIRTHTIME="1")  # as when the committed vectors were made
LINES = re.compile(r"L(\d+)")


def rows():
    """[{"n", "query", "sid", "primary", "also"}] of the validation set's table; lines are JSONL line numbers."""
    found = []
    for line in (DOCS / "session-recall-validation-set.md").read_text(encoding="utf-8").splitlines():
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) == 10 and cells[0].isdigit():
            found.append(
                {
                    "n": int(cells[0]),
                    "query": cells[3],
                    "sid": cells[4].strip("`"),
                    "primary": int(LINES.search(cells[6]).group(1)),
                    "also": [int(n) for n in LINES.findall(cells[7])],
                }
            )
    return found


def project_folder(sid):
    """The folder under `projects` that Claude Code gives the session: its `cwd` with every non-alphanumeric as `-`."""
    for line in (EXAMPLES / (sid + ".jsonl")).read_text(encoding="utf-8").splitlines():
        cwd = json.loads(line).get("cwd")
        if cwd:
            return re.sub(r"[^A-Za-z0-9]", "-", cwd)
    raise AssertionError("no cwd in " + sid)


class ValidationSetTest(unittest.TestCase):
    maxDiff = None

    @staticmethod
    def _restore_tz(old):
        if old is None:
            os.environ.pop("TZ", None)
        else:
            os.environ["TZ"] = old
        time.tzset()

    @classmethod
    def setUpClass(cls):
        # fixtures() dates sessions in local time; the plugin ran under FIXTURE_ENV's TZ
        old = os.environ.get("TZ")
        os.environ["TZ"] = base.TZ["TZ"]
        time.tzset()
        cls.addClassCleanup(cls._restore_tz, old)
        cls.env = Env()
        cls.addClassCleanup(cls.env.close)
        cls.env.mark_set_up(tantivy=True, embed=True)
        data = cls.env.data
        (data / "setup.json").write_text(
            json.dumps({"finished": "2099-01-01T00:00:00+0000"})
        )  # no history to embed or summarize
        for path in sorted(EXAMPLES.glob("*.jsonl")):
            folder = cls.env.projects / project_folder(path.stem)
            folder.mkdir(exist_ok=True)
            shutil.copy(str(path), str(folder / path.name))
        shutil.copytree(
            str(EXAMPLES / "vectors"), str(data / "vectors"), ignore=shutil.ignore_patterns("sessions.json")
        )
        shutil.copy(str(EXAMPLES / "vectors" / "sessions.json"), str(data / "sessions.json"))
        out = cls.env.run_skill("index", **FIXTURE_ENV)
        assert out.returncode == 0 and "indexed 15" in out.stdout, out
        cls.env.stop_daemon()
        cls.snapshot = Path(tempfile.mkdtemp(prefix="session-recall-validation-")) / "data"
        cls.addClassCleanup(shutil.rmtree, str(cls.snapshot.parent), ignore_errors=True)
        shutil.copytree(
            str(data), str(cls.snapshot), symlinks=True, ignore=shutil.ignore_patterns("daemon.*", "*.sock")
        )
        cls.env.fake_claude.replay(data, HAIKU)
        cls.sessions = haiku_replay.fixtures(cls.snapshot)
        assert len(cls.sessions) == 15, len(cls.sessions)
        assert haiku_replay.duplicates(cls.sessions) == ([], []), haiku_replay.duplicates(cls.sessions)

    def test_the_replay_answers_a_summary_call_from_the_recorded_summaries(self):
        sid = "a0000001-0000-4000-8000-000000000000"
        recorded = json.loads((HAIKU / "summaries.json").read_text(encoding="utf-8"))[sid]
        nodes = self.sessions[sid]["nodes"][:2]
        body = {
            "project": self.sessions[sid]["project"],
            "previous_session_summary": "",
            "nodes": [
                {"id": "n%d" % k, "prompt": n["messages"][0][2], "replies": [], "files": []}
                for k, n in enumerate(nodes, 1)
            ],
        }
        out = self.env.run_claude(
            "-p", "--json-schema", json.dumps({"properties": {"node_summaries": {}}}), stdin=json.dumps(body)
        )
        self.assertEqual(
            json.loads(out.stdout)["structured_output"],
            {
                "node_summaries": {"n%d" % k: recorded["nodes"][str(n["line"])] for k, n in enumerate(nodes, 1)},
                "session_summary": recorded["session_summary"],
            },
        )

    def run_row(self, row):
        """The failures of one row, as strings."""
        env = self.env
        env.stop_daemon()
        shutil.rmtree(str(env.data))
        shutil.copytree(str(self.snapshot), str(env.data), symlinks=True)  # a fresh data folder for each row
        (env.fake_claude.state / "calls.jsonl").unlink(missing_ok=True)
        done = env.run_skill(row["query"], CLAUDE_CODE_SESSION_ID="not-a-fixture", **FIXTURE_ENV)
        if done.returncode != 0:
            return ["skill exited %d: %s" % (done.returncode, done.stderr)]
        top, _, pointers = done.stdout.partition("\n\n")
        sid, failures = row["sid"], []
        if sid not in re.findall(r"\[([^\]\s]+)\]$", top, re.M)[:10]:
            failures.append("the session is not in the top 10")
        node_lines = [row["primary"], *row["also"]]
        window = self.window(sid)
        if window is None:
            failures.append("message 1 has no best-message window for the session")
        elif not self.inside(sid, node_lines, window):
            failures.append("the best-message window %r is not from node(s) at L%s" % (window, node_lines))
        node = next(
            n
            for n in json.loads((self.snapshot / "sessions" / sid / "tree.json").read_text())["structure"]
            if n["jsonl_lines"][0] == row["primary"]
        )
        pointer = "   jsonl: %s (L%d-%d)" % (Path(row_path(env, sid)), *node["jsonl_lines"])
        if pointer not in pointers.splitlines():
            failures.append("no pointer %r in the output" % pointer)
        return failures

    def window(self, sid):
        """The best-message window in the stand-in of session `sid` in message 1, as the fake `claude` recorded it."""
        for call in self.env.fake_claude.calls():
            items = json.loads(json.loads(call["stdin"])["message"]["content"])["items"] if call["stdin"] else []
            for item in items:
                if "prompts" in item and haiku_replay.session_of(self.sessions, item) == sid:
                    prefix = self.sessions[sid]["prompts"] + " — "
                    return item["summary"][len(prefix) :] if item["summary"].startswith(prefix) else None
        return None

    def inside(self, sid, lines, window):
        """True when the window, without the ellipses `view` adds where it cuts, is part of a message of a node at `lines`."""
        pieces = {window, window[2:] if window.startswith("… ") else window}
        pieces |= {p[:-2] for p in pieces if p.endswith(" …")}
        for node in self.sessions[sid]["nodes"]:
            if node["line"] in lines:
                for _, _, text in node["messages"]:
                    if any(p and p in haiku_replay.flat(text) for p in pieces):
                        return True
        return False

    def test_each_query_finds_its_session_its_labelled_window_and_its_primary_node(self):
        failing = {}
        for row in rows():
            try:
                found = self.run_row(row)
            except (OSError, ValueError, LookupError, StopIteration) as error:  # a row that crashes fails on its own
                found = ["%s: %s" % (type(error).__name__, error)]
            if found:
                failing[row["n"]] = found
        self.assertEqual(len(rows()), 22)
        self.assertEqual(failing, {}, "failing rows: %s" % sorted(failing))


def row_path(env, sid):
    return next(env.projects.glob("*/%s.jsonl" % sid))


if __name__ == "__main__":
    unittest.main()
