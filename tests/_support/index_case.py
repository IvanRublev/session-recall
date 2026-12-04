import json
import unittest

from harness import REPO, Env

EXAMPLES = REPO / "tests" / "_fixtures" / "examples"
TZ = {"TZ": "Europe/Berlin"}


def user(uuid, text, ts, **extra):
    content = text if isinstance(text, list) else [{"type": "text", "text": text}]
    return dict(
        {"type": "user", "uuid": uuid, "timestamp": ts, "message": {"role": "user", "content": content}}, **extra
    )


def reply(text, ts, **extra):
    return dict(
        {
            "type": "assistant",
            "timestamp": ts,
            "message": {"role": "assistant", "content": [{"type": "text", "text": text}]},
        },
        **extra,
    )


def tool(name, args, ts):
    return {
        "type": "assistant",
        "timestamp": ts,
        "message": {"role": "assistant", "content": [{"type": "tool_use", "name": name, "input": args}]},
    }


def tool_result(ts):
    return user("r-" + ts, [{"type": "tool_result", "tool_use_id": "t", "content": "out"}], ts)


def at(minute):
    return "2026-03-01T10:%02d:00.000Z" % minute


class IndexCase(unittest.TestCase):
    def setUp(self):
        self.env = Env()
        self.addCleanup(self.env.close)
        self.env.mark_set_up(tantivy=True)

    def write(self, sid, records, project="-proj"):
        path = self.env.projects / project / (sid + ".jsonl")
        path.parent.mkdir(exist_ok=True)
        path.write_text("".join(json.dumps(r) + "\n" for r in records))
        return path

    def index(self, sid, **env):
        out = self.env.run_skill("index", sid, **dict(TZ, **env))
        self.assertEqual(out.returncode, 0, out.stderr)
        return out.stdout.strip()

    def session(self, sid, name):
        text = (self.env.data / "sessions" / sid / name).read_text()
        return text if name.endswith(".md") else json.loads(text)

    def titles(self, sid):
        return [n["title"] for n in self.session(sid, "tree.json")["structure"]]

    def indexed(self, sid):
        return (self.env.data / "sessions" / sid / "meta.json").exists()
