import re
import subprocess
from datetime import datetime, timedelta, timezone

from harness import REPO
from index_case import IndexCase, reply, user


def ts(days, step=0):
    """A record time `days` ago; a larger `step` is a little later, all within the last 10 minutes."""
    moment = datetime.now(timezone.utc) - timedelta(days=days, minutes=10 - step)
    return moment.strftime("%Y-%m-%dT%H:%M:%S.000Z")


class SearchCase(IndexCase):
    def make(self, sid, prompts, replies=(), project="-proj", days=0):
        """Writes and indexes a session: prompts[i] is followed by replies[i] when there is one."""
        records = []
        for i, text in enumerate(prompts):
            records.append(user("%s-u%d" % (sid, i), text, ts(days, i * 2)))
            if i < len(replies):
                records.append(reply(replies[i], ts(days, i * 2 + 1)))
        self.write(sid, records, project=project)
        self.index(sid)

    def search(self, *words, current=None):
        extra = {"CLAUDE_CODE_SESSION_ID": current} if current else {}
        out = self.env.run_skill(*words, **extra)
        self.assertEqual(out.returncode, 0, out.stderr)
        return out.stdout

    def found(self, *words, **kw):
        return re.findall(r"\[([^\]\s]+)\]$", self.search(*words, **kw), re.M)

    def py(self, code):
        """Runs `code` in the venv with the plugin's source on the path; returns stdout."""
        out = subprocess.run(
            [str(self.env.venv_python), "-c", "import sys; sys.path.insert(0, %r)\n%s" % (str(REPO / "src"), code)],
            capture_output=True,
            text=True,
            env=self.env.env(),
        )
        self.assertEqual(out.returncode, 0, out.stderr)
        return out.stdout.strip()

    def doc_count(self):
        return int(self.py("from session_recall.index import keyword; print(keyword.doc_count())"))
