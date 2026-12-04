"""Black-box seam: runs hook commands and the skill command in an isolated environment."""

import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import venv
from pathlib import Path

from fake_claude_control import FakeClaude
from packages import _fastembed_dir, _tantivy_dir, model_cache, use_fastembed, use_tantivy  # noqa: F401

REPO = Path(__file__).resolve().parents[2]
NOTICE = (
    "session-recall: not set up yet. Run /reload-plugins, then /session-recall setup "
    "(downloads a 547 MB model from Hugging Face and indexes your past sessions by keyword)."
)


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
        self._stop_strays()

    def _stop_strays(self):
        """A daemon a hook started after the pid file was read is still booting: end whatever runs from this data folder."""
        pattern = str(self.data)
        subprocess.run(["pkill", "-f", pattern], check=False)
        for _ in range(100):
            if subprocess.run(["pgrep", "-f", pattern], capture_output=True).returncode:
                return
            time.sleep(0.1)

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
