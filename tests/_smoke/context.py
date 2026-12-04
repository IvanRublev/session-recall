"""Paths, process helpers and checks that every smoke phase shares."""

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

for stream in (sys.stdout, sys.stderr):  # setup prints the progress bar; a Windows pipe defaults to cp1252
    stream.reconfigure(encoding="utf-8", errors="replace")


REPO = Path(__file__).resolve().parents[2]
EXAMPLES = REPO / "tests" / "_fixtures" / "smoke"
TEMP = Path(os.environ.get("RUNNER_TEMP") or tempfile.gettempdir())
ROOT = Path(os.environ.get("SMOKE_DIR") or TEMP / "session-recall-smoke")
CACHE = Path(os.environ.get("SMOKE_MODEL_CACHE") or TEMP / "model-cache")
DATA, CONFIG, BIN, STATE, HAIKU = (ROOT / n for n in ("data", "claude", "bin", "fake-state", "haiku"))

QUESTION = "why do slow scenarios show up as ERROR in the claudezero test runner?"  # design section 7
SECTION_7 = {  # session id: (line of the node's typed prompt, JSONL range of the pointer)
    "11111111-1111-4111-8111-111111111111": (1, "L1-3"),
    "22222222-2222-4222-8222-222222222222": (1, "L1-3"),
}
CURRENT = "smoke-current-session"


def posix(path):
    return Path(path).as_posix()


def check(ok, what, detail=""):
    print(("ok   " if ok else "FAIL ") + what, flush=True)
    if not ok:
        print(detail, flush=True)
        sys.exit(1)


def wait_for(what, condition, seconds=90, fatal=True):
    deadline = time.time() + seconds
    while time.time() < deadline:
        value = condition()
        if value:
            return value
        time.sleep(0.2)
    if fatal:
        check(False, "within %d s: %s" % (seconds, what))


def bash_exe():
    """Git Bash on Windows: a bare `bash` would find the WSL launcher in System32 first."""
    if os.name == "nt":
        for root in (os.environ.get("ProgramFiles"), os.environ.get("ProgramW6432")):
            if root and (Path(root) / "Git" / "bin" / "bash.exe").exists():
                return str(Path(root) / "Git" / "bin" / "bash.exe")
    return shutil.which("bash") or "bash"


def env(**extra):
    base = {k: v for k, v in os.environ.items() if not k.startswith(("CLAUDE", "SESSION_RECALL"))}
    base.update(
        SESSION_RECALL_DATA=posix(DATA),
        CLAUDE_CONFIG_DIR=posix(CONFIG),
        CLAUDE_CODE_ENTRYPOINT="cli",
        CLAUDE_PLUGIN_ROOT=posix(REPO),
        FAKE_CLAUDE_SCRIPT=posix(REPO / "tests" / "_support" / "fake_claude.py"),
        FAKE_CLAUDE_STATE=posix(STATE),
        PATH=os.pathsep.join([str(BIN), base.get("PATH", "")]),
    )
    base.update(extra)
    return base


def run(cmd, stdin=None, timeout=300, **extra):
    return subprocess.run(
        cmd, input=stdin, capture_output=True, encoding="utf-8", errors="replace", env=env(**extra), timeout=timeout
    )


def shown(done):
    return "exit %d\nstdout:\n%s\nstderr:\n%s" % (done.returncode, done.stdout, done.stderr)


def skill(*args, **extra):
    return run([bash_exe(), posix(REPO / "scripts" / "skill.sh"), *args], **extra)


def hook_commands():
    """{event: [command, ...]} from hooks/hooks.json."""
    hooks = json.loads((REPO / "hooks" / "hooks.json").read_text(encoding="utf-8"))["hooks"]
    return {event: [h["command"] for group in groups for h in group["hooks"]] for event, groups in hooks.items()}


def hook(event, payload, nth=0, **extra):
    """Runs the hook command of hooks.json as Claude Code does: through bash, the payload on stdin."""
    body = dict({"hook_event_name": event, "session_id": CURRENT}, **payload)
    return run([bash_exe(), "-c", hook_commands()[event][nth]], stdin=json.dumps(body), **extra)


def venv_python():
    for name in ("bin/python", "Scripts/python.exe"):
        if (DATA / "venv" / name).exists():
            return str(DATA / "venv" / name)
    return None


def ask(op="version"):
    """The daemon's reply to `op`, or None when no daemon answers."""
    python = venv_python()
    if python is None:
        return None
    done = run(
        [
            python,
            "-E",
            "-s",
            "-c",
            "import sys; sys.path.insert(0, %r)\nimport json\nfrom session_recall.runtime import ipc\n"
            "print(json.dumps(ipc.call(%r)))" % (str(REPO / "src"), op),
        ]
    )
    return json.loads(done.stdout) if done.returncode == 0 and done.stdout.strip() else None


def stop_daemon():
    if ask() is not None:
        ask("exit")
    wait_for("the daemon is gone", lambda: ask() is None)


def project_folder(sid):
    """The folder under `projects` that Claude Code gives the session: its `cwd` with every non-alphanumeric as `-`."""
    for line in (EXAMPLES / (sid + ".jsonl")).read_text(encoding="utf-8").splitlines():
        cwd = json.loads(line).get("cwd")
        if cwd:
            return re.sub(r"[^A-Za-z0-9]", "-", cwd)
    raise SystemExit("no cwd in " + sid)
