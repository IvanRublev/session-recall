import os
from pathlib import Path


def data_dir():
    """`SESSION_RECALL_DATA` replaces `~/.claude/session-recall` everywhere."""
    return Path(os.environ.get("SESSION_RECALL_DATA") or Path.home() / ".claude" / "session-recall")


def claude_dir():
    """Claude Code's folder; `CLAUDE_CONFIG_DIR` replaces `~/.claude`."""
    return Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")


def projects_dir():
    """Claude Code's session folders."""
    return claude_dir() / "projects"


def settings_path():
    """The user settings file."""
    return claude_dir() / "settings.json"


def interactive_marker():
    """Present means interactive recall is off; the marker is the only state."""
    return data_dir() / "interactive.off"


def index_marker():
    """Present means the daemon is stopped and nothing starts it; the marker is the only state."""
    return data_dir() / "index.off"
