"""Black-box seam: runs hook commands and the skill command in an isolated environment."""

import json
import os
import shutil
import stat
import signal
import subprocess
import sys
import tempfile
import time
import venv
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
NOTICE = (
    "session-recall: not set up yet. Run /reload-plugins first if /session-recall is unknown, then /session-recall setup "
    "(downloads a 547 MB model from Hugging Face and indexes your past sessions by keyword)."
)


def _tantivy_dir():
    path = Path(tempfile.gettempdir()) / "session-recall-test-tantivy-0.25.1"
    if not (path / "tantivy").exists():
        subprocess.run(
            [
                sys.executable,
                "-m",
                "pip",
                "install",
                "-q",
                "--only-binary=:all:",
                "--target",
                str(path),
                "tantivy==0.25.1",
            ],
            check=True,
        )
    return path


def _fastembed_dir():
    path = Path(tempfile.gettempdir()) / "session-recall-test-fastembed-0.7.4"
    if not (path / "fastembed").exists():
        subprocess.run(
            [
                sys.executable,
                "-m",
                "pip",
                "install",
                "-q",
                "--only-binary=:all:",
                "--target",
                str(path),
                "fastembed==0.7.4",
            ],
            check=True,
        )
    return path


def model_cache():
    """The data folder of the shared test cache of the embedding model (its `models` folder holds it), filled once
    per machine by the plugin's own downloader and checked by sha256; no test downloads it again."""
    data = Path(tempfile.gettempdir()) / "session-recall-test-model"
    done = data / "downloaded"
    if not done.exists():
        from session_recall.vector import model

        old = os.environ.get("SESSION_RECALL_DATA")
        os.environ["SESSION_RECALL_DATA"] = str(data)
        try:
            model.download(out=lambda line: None)
        finally:
            os.environ.pop("SESSION_RECALL_DATA") if old is None else os.environ.update(SESSION_RECALL_DATA=old)
        done.write_text("ok")
    return data


def use_fastembed():
    """Lets this process import `session_recall` modules that need numpy, tokenizers or fastembed."""
    sys.path.insert(0, str(_fastembed_dir()))


def use_tantivy():
    """Lets this process import `session_recall` modules that need tantivy."""
    sys.path.insert(0, str(_tantivy_dir()))


class FakeClaude:
    """A `claude` stub: canned structured output per rule, records args and stdin."""

    def __init__(self, folder):
        self.bin = Path(folder) / "bin"
        self.state = Path(folder) / "state"
        self.bin.mkdir(parents=True)
        self.state.mkdir()
        script = self.bin / "claude"
        shutil.copy(Path(__file__).with_name("fake_claude.py"), script)
        script.chmod(script.stat().st_mode | stat.S_IXUSR)
        self.rules = []

    def can(self, structured_output, match="", usage=None, cost=0):
        """Reply with `structured_output` when `match` occurs in the call's args or stdin, with the envelope's
        `usage` (the four token counts) and `total_cost_usd`."""
        self.rules.append(
            {"match": match, "structured_output": structured_output, "usage": usage, "total_cost_usd": cost}
        )
        (self.state / "rules.json").write_text(json.dumps(self.rules))

    def replay(self, data, haiku):
        """Answer every call from the Haiku recordings in the folder `haiku`, mapping the ids of the plugin's messages
        back to the sessions and nodes indexed in the data folder `data` (tests/_support/haiku_replay.py)."""
        (self.state / "replay.json").write_text(
            json.dumps({"tests": str(Path(__file__).parent), "data": str(data), "haiku": str(haiku)})
        )

    def usage_limit(self, reset_epoch):
        (self.state / "usage_limit").write_text(str(reset_epoch))

    def fail(self, mode, times=None, usage=None, cost=0):
        """The next `times` calls (all when None) end as `mode`: `login` (expired login), `hang` or `malformed`.
        A `login` envelope carries `usage` and `cost`; a `hang` reports `usage` before it hangs."""
        (self.state / "fail.json").write_text(
            json.dumps({"mode": mode, "times": times, "usage": usage, "total_cost_usd": cost})
        )

    def recover(self):
        (self.state / "fail.json").unlink(missing_ok=True)

    def calls(self):
        log = self.state / "calls.jsonl"
        return [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []


class Env:
    def __init__(self, entrypoint="cli"):
        self._tmp = tempfile.TemporaryDirectory(prefix="session-recall-test-")
        root = Path(self._tmp.name)
        self.home = root / "home"
        self.claude_dir = root / "claude"
        self.projects = self.claude_dir / "projects"
        self.settings = self.claude_dir / "settings.json"
        self.data = root / "data"
        self.home.mkdir()
        self.projects.mkdir(parents=True)
        self.settings.write_text("{}")
        self.fake_claude = FakeClaude(root / "fake")
        self.entrypoint = entrypoint

    def close(self):
        self.stop_daemon()
        self._tmp.cleanup()

    def stop_daemon(self):
        """Ends the daemon the test started, if any, and waits until it is gone."""
        try:
            pid = int((self.data / "daemon.pid").read_text())
            os.kill(pid, signal.SIGTERM)
            for _ in range(100):
                os.kill(pid, 0)
                time.sleep(0.1)
        except (OSError, ValueError):
            pass

    def env(self, **extra):
        base = {k: v for k, v in os.environ.items() if not k.startswith(("CLAUDE", "SESSION_RECALL"))}
        base.update(
            HOME=str(self.home),
            CLAUDE_CONFIG_DIR=str(self.claude_dir),
            SESSION_RECALL_DATA=str(self.data),
            CLAUDE_CODE_ENTRYPOINT=self.entrypoint,
            CLAUDE_PLUGIN_ROOT=str(REPO),
            PATH=os.pathsep.join([str(self.fake_claude.bin), base.get("PATH", "")]),
        )
        base.update(extra)
        return {k: v for k, v in base.items() if v is not None}

    @property
    def venv_python(self):
        return self.data / "venv" / "bin" / "python"

    def mark_set_up(self, install_requirements=False, tantivy=False, embed=False):
        """Make the data folder count as set up: a venv and the finish record.
        `tantivy` makes the venv see a copy of the pinned package installed once per machine;
        `embed` adds fastembed and the shared model cache."""
        venv.create(self.data / "venv", with_pip=install_requirements)
        if tantivy or embed:
            site = next((self.data / "venv" / "lib").glob("python*/site-packages"))
            (site / "tantivy.pth").write_text(str(_tantivy_dir()) + "\n")
        if embed:
            (site / "fastembed.pth").write_text(str(_fastembed_dir()) + "\n")
            (self.data / "models").symlink_to(model_cache() / "models")
        if install_requirements:
            subprocess.run(
                [
                    str(self.venv_python),
                    "-m",
                    "pip",
                    "install",
                    "--only-binary=:all:",
                    "-r",
                    str(REPO / "requirements.txt"),
                ],
                check=True,
            )
        (self.data / "setup.json").write_text(json.dumps({"finished": "2026-01-01T00:00:00+0000"}))

    def hook_commands(self):
        """{event: [(command, is_async), ...]} from hooks/hooks.json."""
        hooks = json.loads((REPO / "hooks" / "hooks.json").read_text())["hooks"]
        return {
            event: [(h["command"], h.get("async", False)) for group in groups for h in group["hooks"]]
            for event, groups in hooks.items()
        }

    def run_hook(self, event, payload=None, nth=0, **extra_env):
        command = self.hook_commands()[event][nth][0]
        return subprocess.run(
            ["/bin/sh", "-c", command],
            input=json.dumps(payload or {}),
            capture_output=True,
            text=True,
            env=self.env(**extra_env),
        )

    def run_skill(self, *args, **extra_env):
        return subprocess.run(
            ["bash", str(REPO / "scripts" / "skill.sh"), *args],
            capture_output=True,
            text=True,
            env=self.env(**extra_env),
        )

    def run_claude(self, *args, stdin="", **extra_env):
        env = self.env(**extra_env)
        return subprocess.run(
            ["claude", *args],
            input=stdin,
            capture_output=True,
            text=True,
            env=env,
            executable=shutil.which("claude", path=env["PATH"]),
        )


sys.path.insert(0, str(REPO / "src"))
