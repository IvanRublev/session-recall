"""One long-lived `claude -p` process that answers one user message per `ask` (design section 6.2)."""

import json
import queue
import shutil
import subprocess
import tempfile
import threading
import time

from .. import config, ledger
from .cli import HaikuError, argv, env, failure


def _record(call, envelope, failed, retry):
    """Makes the message a record in the usage ledger, when it has a `call`."""
    if call:
        ledger.call(call, envelope, failed, retry)


def _parse(raw, seen):
    """The JSON object of an output line; None for any other line, which goes to `seen` when it is not JSON."""
    try:
        event = json.loads(raw)
    except ValueError:
        seen.append(raw.decode("utf-8", "replace"))
        return None
    return event if isinstance(event, dict) else None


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
                argv(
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
                env=env(),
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
                _record(call, reported, True, retry)
                raise HaikuError("timeout") from None
            if raw is None:
                _record(call, reported, True, retry)  # killed, or ended on its own
                raise self._ended(seen)
            event = _parse(raw, seen)
            if event is None:
                continue
            if event.get("type") != "result":
                inner = event.get("message")
                if isinstance(inner, dict) and isinstance(inner.get("usage"), dict):
                    reported = {"usage": inner["usage"]}
                continue
            return self._answer(event, call, retry)

    def _ended(self, seen):
        """The error for a process whose output ended without an answer; the process is closed."""
        self.errors.seek(0)
        problem = "".join(seen) + "\n" + self.errors.read().decode("utf-8", "replace")
        self.close()
        return failure(problem)

    def _answer(self, event, call, retry):
        """The `structured_output` of a `result` event. Raises the HaikuError of an error result."""
        found = event.get("structured_output")
        if not event.get("is_error") and isinstance(found, dict):
            _record(call, event, False, retry)
            return found
        _record(call, event, True, retry)
        reply = event.get("result")
        error = failure(reply if isinstance(reply, str) else "")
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
