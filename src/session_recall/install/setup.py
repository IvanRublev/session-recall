"""Setup steps that run inside the venv (design section 8, Setup)."""

import os
import shutil
import signal
import sys
import time
from datetime import datetime

from ..index import indexer
from ..runtime import ipc
from ..vector import model
from ..core.progress import Status, bar, left
from ..core.paths import data_dir
from .settings import hooks, retention


def _day(mtime):
    return datetime.fromtimestamp(mtime).strftime("%Y-%m-%d")


def progress_line(done, total, mtime, elapsed):
    """The bar, the percent, the sessions done, the date reached and, from 5% on, the estimated time left."""
    fraction = done / total
    line = "%s %d%% · %s/%s sessions · reached %s" % (
        bar(fraction),
        100 * done // total,
        format(done, ","),
        format(total, ","),
        _day(mtime),
    )
    if fraction >= 0.05:
        line += " · completes in about " + left(elapsed / fraction - elapsed)
    return line


def start_daemon(out):
    """Starts the daemon the history pass talks to; False (the finish record stays unwritten) when it does not answer."""
    if ipc.ensure(wait=True):
        return True
    out("Keyword index: the daemon did not start; see plugin.log in %s." % data_dir())
    return False


def _stopped(signum, frame):
    raise KeyboardInterrupt


class _Redraw:
    """The one terminal line a pass redraws in place, so that any other output starts on a row of its own."""

    def __init__(self):
        self.drawn, self.width = False, 0

    def draw(self, line):
        line = line[: shutil.get_terminal_size().columns - 1]  # a wrapped line would leave a row per redraw
        self.width = max(self.width, len(line))  # a shorter line must cover the longer one before it
        print("\r" + line.ljust(self.width), end="", flush=True)
        self.drawn = True

    def end(self):
        if self.drawn:
            print(flush=True)
            self.drawn = False


def _announce(out, short, total):
    for line in (
        "Now the plugin indexes the previous %s sessions, newest first." % format(total, ","),
        "Stop whenever the reach is good enough, because search would work on what is indexed so far. "
        "Run /session-recall index later to index the rest.",
    ):
        out(line)
        short.step(line)


def _summary(out, counts, total):
    """(indexed, already indexed, skipped) once the pass is over, or None when the daemon failed on every session."""
    if total and counts["failed"] == total:
        out(
            "Keyword index: the daemon failed on every session. Fix that (see plugin.log in %s). Run setup again after fixing it."
            % data_dir()
        )
        return None
    result = (counts["indexed"], counts["unchanged"], counts["skipped"] + counts["failed"])
    out("Keyword index done: %d indexed, %d already indexed, %d skipped" % result)
    return result


def index_history(out, tty=False, clock=time.monotonic, short=None):
    """Indexes every session through the daemon, newest first: keywords only, no embedding, no Haiku call.

    Prints a progress line at every 5%, or one line redrawn in place when `tty`. A stop (SIGINT or SIGTERM) prints how far it got.
    Returns (indexed, already indexed, skipped), or None when stopped, when the daemon stops answering or fails on every session.
    """
    found = indexer.history()
    total = len(found)
    short = short or Status()
    if total:
        _announce(out, short, total)
    counts = {"indexed": 0, "unchanged": 0, "skipped": 0, "failed": 0}
    begin, done, step, redraw = clock(), 0, 0, _Redraw()
    try:
        # one request: the daemon parses on every logical CPU, commits newest first and answers once per session
        for part in ipc.stream("index", timeout=None, mode="full", progress=True) if total else ():
            if not part.get("done"):
                break
            if part["status"] == "failed":
                redraw.end()
                out("  failed on session %s: %s" % (part["sid"], part["error"]))
            counts[part["status"]] += 1
            done = part["done"]
            line = progress_line(done, total, part["mtime"], clock() - begin)
            if tty:
                redraw.draw(line)
            elif 20 * done // total > step:
                step = 20 * done // total
                out(line)
                short.progress(line)
        if done < total:
            raise OSError("the daemon ended the pass early")
    except (OSError, ValueError):
        redraw.end()
        out(
            "Keyword index: the daemon stopped answering after %d sessions; see plugin.log in %s. "
            "Run setup again: it continues where it stopped." % (done, data_dir())
        )
        return None
    except KeyboardInterrupt:
        redraw.end()
        reached = (", reached " + _day(found[done - 1][0])) if done else ""
        message = (
            "Setup stopped: %s of %s sessions indexed%s. Run /session-recall setup or /session-recall index to continue."
            % (format(done, ","), format(total, ","), reached)
        )
        out(message)
        short.step(message)
        return None
    redraw.end()
    return _summary(out, counts, total)


def finish():
    """Writes the finish record unless an earlier run wrote it, so `finished` stays the time setup first finished."""
    path = data_dir() / "setup.json"
    if not path.exists():
        indexer._write_json(path, {"finished": datetime.now().astimezone().isoformat(timespec="seconds")})


def _run(out, status):
    def step(text):
        out(text)
        status.step(text)

    def download_line(line):
        out(line)
        if line.startswith(("━", "╸")):  # the bar lines; the file and checksum lines stay in the log
            status.progress(line)

    step("Step 2/5: download embedding model")
    try:
        model.download(download_line)
    except model.ModelError as e:
        step("Setup stopped: %s" % e)
        return 1
    step("Step 3/5: raise retention")
    if not retention(out):
        return 1
    step("Step 4/5: add hooks")
    if not hooks(out):
        return 1
    step("Step 5/5: index sessions by keyword")
    if not start_daemon(out):
        return 1
    finish()  # from here on the plugin is on and searches what is indexed; the history pass below may be stopped
    signal.signal(signal.SIGINT, signal.default_int_handler)
    signal.signal(signal.SIGTERM, _stopped)
    if index_history(out, tty=sys.stdout.isatty(), short=status) is None:
        return 1
    step(
        "Setup finished. Search your earlier sessions now, for example: /session-recall where did we decide the retention period"
    )
    return 0


def main():
    status = Status(os.environ.get("SESSION_RECALL_SETUP_STATUS", ""))
    code = _run(lambda line: print(line, flush=True), status)
    if code and not any(line.startswith("Setup ") for line in status.lines):  # a failure the log explains
        status.step("Setup stopped. See the full log for the reason.")
    return code


if __name__ == "__main__":
    sys.exit(main())
