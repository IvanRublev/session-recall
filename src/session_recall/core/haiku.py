"""The Haiku runner: one `claude -p` call per request, its failures sorted into kinds (design section 3.1),
and the pause record `haiku.json` in the data folder, which only the daemon writes."""

import json
import os
import queue
import re
import shutil
import subprocess
import tempfile
import threading
import time

from . import config, ledger
from .paths import data_dir

LIMIT_FALLBACK = 300  # shortcut: a limit message without a reset time pauses 5 minutes, then the next call finds out
_LIMIT = re.compile(r"usage limit reached\|(\d+)|(?:usage|rate) limit", re.I)
_LOGIN = re.compile(r"/login|OAuth|\b401\b|invalid api key|not logged in", re.I)


class HaikuError(Exception):
    """`kind`: `limit` (`until`: reset epoch), `login`, `missing`, `timeout`, `malformed` or `cancelled` (explicit.py)."""

    def __init__(self, kind, until=None):
        super().__init__(kind)
        self.kind, self.until = kind, until


def _argv(exe, system_prompt, schema, *output):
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


def _env():
    return {k: v for k, v in os.environ.items() if k not in ("CLAUDECODE", "CLAUDE_CODE_SESSION_ID")}


def _failure(problem):
    """The HaikuError for the text a failed call printed: a limit with its reset, an expired login, else malformed."""
    limit = _LIMIT.search(problem)
    if limit:
        return HaikuError("limit", int(limit.group(1)) if limit.group(1) else time.time() + LIMIT_FALLBACK)
    if _LOGIN.search(problem):
        return HaikuError("login")
    return HaikuError("malformed")


def _found(done, envelope):
    """The `structured_output` dict of a finished `claude -p` call. Raises HaikuError."""
    if done.returncode == 0 and isinstance(envelope, dict) and not envelope.get("is_error"):
        found = envelope.get("structured_output")
        if isinstance(found, dict):
            return found
        raise HaikuError("malformed")
    reply = envelope.get("result") if isinstance(envelope, dict) else None
    raise _failure("%s\n%s" % (reply if isinstance(reply, str) else done.stdout, done.stderr))


def run(system_prompt, schema, text, call=None, retry=False):
    """The `structured_output` dict of one call that gets `text` on stdin. Raises HaikuError. `call` (purpose, task,
    mode, sessions) makes the call a record in the usage ledger; `retry` marks it as the retry of a failed one."""
    exe = shutil.which("claude")
    if exe is None:
        raise HaikuError("missing") from None
    try:
        done = subprocess.run(
            _argv(exe, system_prompt, schema, "--output-format", "json"),
            input=text,
            capture_output=True,
            text=True,
            encoding="utf-8",
            env=_env(),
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


class Stream:
    """One `claude -p` process that answers one user message per `ask` (design section 6.2). It starts on the first
    `ask`, starts again after a failure killed it, and `close` ends it; processes of other Streams are never touched."""

    def __init__(self, system_prompt, schema):
        self.system_prompt, self.schema = system_prompt, schema
        self.proc = None

    def _start(self):
        exe = shutil.which("claude")
        if exe is None:
            raise HaikuError("missing") from None
        self.errors = tempfile.TemporaryFile()
        try:
            self.proc = subprocess.Popen(
                _argv(
                    exe,
                    self.system_prompt,
                    self.schema,
                    "--input-format",
                    "stream-json",
                    "--output-format",
                    "stream-json",
                    "--verbose",
                ),
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=self.errors,
                env=_env(),
            )
        except FileNotFoundError:
            raise HaikuError("missing") from None
        self.lines = queue.Queue()
        threading.Thread(target=self._read, args=(self.proc, self.lines), daemon=True).start()

    @staticmethod
    def _read(proc, lines):
        for raw in proc.stdout:
            lines.put(raw)
        lines.put(None)

    def ask(self, body, call=None, retry=False):
        """The `structured_output` dict answering `body` (a string). Raises HaikuError; the process is gone after it.
        `call` and `retry` make the message a record in the usage ledger, as for `run`."""
        if self.proc is None:
            self._start()
        message = {"type": "user", "message": {"role": "user", "content": body}}
        try:
            self.proc.stdin.write((json.dumps(message) + "\n").encode("utf-8"))
            self.proc.stdin.flush()
        except OSError:
            pass  # the process ended: its output tells why
        deadline = time.monotonic() + float(config.get("haiku_timeout_s"))
        seen, reported = [], None  # unparsed output lines; the usage of the latest event that carried some
        while True:
            try:
                raw = self.lines.get(timeout=max(0.0, deadline - time.monotonic()))
            except queue.Empty:
                self.close()
                if call:
                    ledger.call(call, reported, True, retry)
                raise HaikuError("timeout") from None
            if raw is None:
                if call:
                    ledger.call(call, reported, True, retry)  # killed, or ended on its own
                self.errors.seek(0)
                problem = "".join(seen) + "\n" + self.errors.read().decode("utf-8", "replace")
                self.close()
                raise _failure(problem)
            try:
                event = json.loads(raw)
            except ValueError:
                seen.append(raw.decode("utf-8", "replace"))
                continue
            if not isinstance(event, dict):
                continue
            if event.get("type") != "result":
                inner = event.get("message")
                if isinstance(inner, dict) and isinstance(inner.get("usage"), dict):
                    reported = {"usage": inner["usage"]}
                continue
            found = event.get("structured_output")
            if not event.get("is_error") and isinstance(found, dict):
                if call:
                    ledger.call(call, event, False, retry)
                return found
            if call:
                ledger.call(call, event, True, retry)
            reply = event.get("result")
            error = _failure(reply if isinstance(reply, str) else "")
            if error.kind != "malformed":
                self.close()
            raise error

    def finish(self):
        """Ends the process after the last answer: closes its stdin and lets it exit."""
        proc, self.proc = self.proc, None
        if proc is not None:
            proc.stdin.close()
            try:
                proc.wait(5)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()
            self.errors.close()

    def close(self):
        """Kills the process (a failure, or a search that ended early)."""
        proc, self.proc = self.proc, None
        if proc is not None:
            proc.kill()
            proc.wait()
            proc.stdin.close()
            self.errors.close()


def _record():
    return data_dir() / "haiku.json"


def paused():
    """The pause record `{"kind", "until"}`, or None. A limit that has reset and a found CLI are no pause."""
    try:
        state = json.loads(_record().read_text(encoding="utf-8"))
        kind, until = state["kind"], float(state["until"])
    except (OSError, ValueError, KeyError, TypeError):
        return None
    if kind == "missing" and shutil.which("claude"):
        return None
    if kind == "limit" and until <= time.time():
        return None
    return {"kind": kind, "until": until}


def waiting():
    """True while Haiku work must not start: before the reset of a limit, before the next try after a login failure,
    while the CLI is missing."""
    state = paused()
    return bool(state) and (state["kind"] == "missing" or state["until"] > time.time())


def pause(kind, until):
    tmp = _record().with_name("haiku.json.tmp")
    tmp.write_text(json.dumps({"kind": kind, "until": until}), encoding="utf-8")
    os.replace(str(tmp), str(_record()))


def resume():
    try:
        _record().unlink()
    except FileNotFoundError:
        pass


def describe():
    """One line for status, or None."""
    state = paused()
    if not state:
        return None
    if state["kind"] == "limit":
        return "Haiku paused by the usage limit until %s." % time.strftime(
            "%Y-%m-%d %H:%M", time.localtime(state["until"])
        )
    if state["kind"] == "login":
        return "claude login expired: run claude /login. Haiku summaries are paused."
    return "claude CLI not found. Haiku summaries are paused."


def notice():
    """The one-line SessionStart notice: only a lasting cause (login, CLI), not a limit that resets by itself."""
    state = paused()
    return describe() if state and state["kind"] in ("login", "missing") else None
