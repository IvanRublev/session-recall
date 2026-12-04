"""A history pass of setup with the daemon replaced by a stub, and the patterns of its progress line."""

import os
import re
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import harness

harness.use_tantivy()

from session_recall.index import indexer  # noqa: E402
from session_recall.index.indexer import period  # noqa: E402
from session_recall.install import setup  # noqa: E402

BAR = r"[━]*╸[─]*"
LINE = re.compile(
    r"^(%s) (\d+)%% · ([\d,]+)/([\d,]+) sessions · reached (\d{4}-\d\d-\d\d) · completes in about (.+)$" % BAR
)
DAY = 86400


def seconds(text):
    """Seconds in a time left like `40s`, `5m 50s` or `1h 5m`."""
    parts = {unit: int(n) for n, unit in re.findall(r"(\d+)([hms])", text)}
    return parts.get("h", 0) * 3600 + parts.get("m", 0) * 60 + parts.get("s", 0)


class ProgressCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="session-recall-progress-")
        self.addCleanup(tmp.cleanup)
        self.projects = Path(tmp.name) / "projects"
        (self.projects / "-proj").mkdir(parents=True)
        os.environ["SESSION_RECALL_DATA"] = str(Path(tmp.name) / "data")
        self.addCleanup(os.environ.pop, "SESSION_RECALL_DATA")
        patch = mock.patch.object(period, "projects_dir", lambda: self.projects)
        patch.start()
        self.addCleanup(patch.stop)
        self.lines, self.calls, self.requests, self.now = [], [], [], [1000.0]

    def sessions(self, count):
        """`count` JSONL files one day apart, s0000 the newest."""
        base = 1_699_963_000  # midday, so a DST change in the span moves no date
        for i in range(count):
            path = self.projects / "-proj" / ("s%04d.jsonl" % i)
            path.write_text("{}\n")
            os.utime(str(path), (base - i * DAY, base - i * DAY))

    def call(self, op, timeout=None, **args):
        """The daemon's answer to the one full-speed request: a part per session, newest first, then the summary."""
        self.requests.append(args)
        for number, (mtime, sid) in enumerate(indexer.history(), 1):
            self.calls.append(sid)
            self.now[0] += 2.0  # every session takes 2 seconds of the faked clock
            if self.stop_at and len(self.calls) == self.stop_at:
                raise KeyboardInterrupt
            yield {"done": number, "mtime": mtime, "sid": sid, "status": "indexed", "error": None, "more": True}
        yield {"output": "indexed", "code": 0}

    stop_at = None

    def run_pass(self, tty=False):
        with mock.patch.object(setup.ipc, "stream", self.call):
            return setup.index_history(self.lines.append, tty=tty, clock=lambda: self.now[0])

    def progress(self):
        return [line for line in self.lines if "sessions · reached" in line]
