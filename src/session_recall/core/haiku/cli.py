"""The `claude -p` command line and environment of a Haiku call, and the sorting of its failures into kinds (design section 3.1)."""

import json
import os
import re
import time

LIMIT_FALLBACK = 300  # shortcut: a limit message without a reset time pauses 5 minutes, then the next call finds out
_LIMIT = re.compile(r"usage limit reached\|(\d+)|(?:usage|rate) limit", re.I)
_LOGIN = re.compile(r"/login|OAuth|\b401\b|invalid api key|not logged in", re.I)


class HaikuError(Exception):
    """`kind`: `limit` (`until`: reset epoch), `login`, `missing`, `timeout`, `malformed` or `cancelled` (explicit.py)."""

    def __init__(self, kind, until=None):
        super().__init__(kind)
        self.kind, self.until = kind, until


def argv(exe, system_prompt, schema, *output):
    return [
        exe,
        "-p",
        "--no-session-persistence",
        "--model",
        "haiku",
        "--safe-mode",
        "--effort",
        "medium",
        "--system-prompt",
        system_prompt,
        "--tools",
        "",
        "--json-schema",
        json.dumps(schema),
        *output,
    ]


def env():
    return {k: v for k, v in os.environ.items() if k not in ("CLAUDECODE", "CLAUDE_CODE_SESSION_ID")}


def failure(problem):
    """The HaikuError for the text a failed call printed: a limit with its reset, an expired login, else malformed."""
    limit = _LIMIT.search(problem)
    if limit:
        return HaikuError("limit", int(limit.group(1)) if limit.group(1) else time.time() + LIMIT_FALLBACK)
    if _LOGIN.search(problem):
        return HaikuError("login")
    return HaikuError("malformed")
