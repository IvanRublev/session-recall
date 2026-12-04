"""The Haiku runner: one `claude -p` call per request, its failures sorted into kinds (design section 3.1),
and the pause record `haiku.json` in the data folder, which only the daemon writes."""

import json
import shutil
import subprocess

from .. import config, ledger
from .cli import HaikuError, argv, env, failure
from .pause import describe, notice, pause, paused, resume, waiting
from .stream import Stream

__all__ = ["HaikuError", "Stream", "describe", "notice", "pause", "paused", "resume", "run", "waiting"]


def _found(done, envelope):
    """The `structured_output` dict of a finished `claude -p` call. Raises HaikuError."""
    if done.returncode == 0 and isinstance(envelope, dict) and not envelope.get("is_error"):
        found = envelope.get("structured_output")
        if isinstance(found, dict):
            return found
        raise HaikuError("malformed")
    reply = envelope.get("result") if isinstance(envelope, dict) else None
    raise failure("%s\n%s" % (reply if isinstance(reply, str) else done.stdout, done.stderr))


def run(system_prompt, schema, text, call=None, retry=False):
    """The `structured_output` dict of one call that gets `text` on stdin. Raises HaikuError. `call` (purpose, task,
    mode, sessions) makes the call a record in the usage ledger; `retry` marks it as the retry of a failed one."""
    exe = shutil.which("claude")
    if exe is None:
        raise HaikuError("missing") from None
    try:
        done = subprocess.run(
            argv(exe, system_prompt, schema, "--output-format", "json"),
            input=text,
            capture_output=True,
            text=True,
            encoding="utf-8",
            env=env(),
            timeout=float(config.get("haiku_timeout_s")),
        )  # a timeout kills the child
    except subprocess.TimeoutExpired:
        if call:
            ledger.call(call, None, True, retry)
        raise HaikuError("timeout") from None
    except FileNotFoundError:
        raise HaikuError("missing") from None
    try:
        envelope = json.loads(done.stdout)
    except ValueError:
        envelope = None
    try:
        found = _found(done, envelope)
    except HaikuError:
        if call:
            ledger.call(call, envelope, True, retry)
        raise
    if call:
        ledger.call(call, envelope, False, retry)
    return found
