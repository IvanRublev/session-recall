"""Setup steps that run inside the venv (design section 8, Setup)."""

import json
import os
import re
import shutil
import signal
import sys
import time
from datetime import datetime
from pathlib import Path

from ..index import indexer
from ..runtime import ipc
from ..vector import model
from ..core.progress import Status, bar, left
from ..core.paths import data_dir, settings_path

RETENTION_DAYS = 9999
HOOK_MARKER = "# session-recall"
ROOT = Path(__file__).resolve().parents[3]  # the folder holding scripts/ and hooks/


def _read_settings(path):
    """The settings object at `path` ({} when the file is missing), or None when it is not a readable JSON object."""
    try:
        settings = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError):
        return None
    return settings if isinstance(settings, dict) else None


def _write_settings(path, settings):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    mode = path.stat().st_mode & 0o7777 if path.exists() else 0o666  # settings.json may hold tokens in `env`
    handle = os.fdopen(os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, mode), "w", encoding="utf-8")
    with handle:
        os.chmod(str(tmp), mode)  # a leftover temp file keeps its own mode through O_TRUNC
        handle.write(json.dumps(settings, indent=2, ensure_ascii=False) + "\n")
    os.replace(str(tmp), str(path))


def retention(out):
    """Raises `cleanupPeriodDays` in the user settings to at least 9999 and prints the old and new value.

    Returns False, leaving the file alone, when it exists but is not a JSON object.
    """
    path = settings_path().resolve()  # a symlinked settings file stays a symlink
    settings = _read_settings(path)
    if settings is None:
        out(
            "Retention: %s is not a readable JSON object, so cleanupPeriodDays stays as it is. Fix the file and run setup again."
            % path
        )
        return False
    old = settings.get("cleanupPeriodDays")
    number = isinstance(old, (int, float)) and not isinstance(old, bool)
    new = max(old, RETENTION_DAYS) if number else RETENTION_DAYS
    out("Retention: cleanupPeriodDays: %s -> %s in %s" % (old if number else "not set", new, path))
    if not number or new != old:
        settings["cleanupPeriodDays"] = new
        _write_settings(path, settings)
    return True


def _ours(hook):
    return isinstance(hook, dict) and HOOK_MARKER in str(hook.get("command"))


def _without_ours(group):
    """`group` minus our entries; None when that leaves nothing in it."""
    if not (isinstance(group, dict) and isinstance(group.get("hooks"), list)):
        return group
    kept = [h for h in group["hooks"] if not _ours(h)]
    if len(kept) == len(group["hooks"]):
        return group
    return dict(group, hooks=kept) if kept else None


def _quoted(path):
    """`path` as the inside of a double-quoted shell string."""
    return re.sub(r'([\\"$`])', r"\\\1", path)


def _wanted():
    return json.loads((ROOT / "hooks" / "hooks.json").read_text(encoding="utf-8"))["hooks"]


def hooks(out):
    """Writes the plugin's hooks into the `hooks` block of the user settings for an `npx skills add` install.

    Its entries carry the `session-recall` marker, so a rerun replaces them and leaves every other entry and key alone.
    Returns False, leaving the file alone, when the settings are not a readable JSON object with a `hooks` object.
    """
    path = settings_path().resolve()
    if os.environ.get("CLAUDE_PLUGIN_ROOT"):
        out("Hooks: the plugin install registers them, so none are written to %s." % path)
        return True
    settings = _read_settings(path)
    block = settings.get("hooks", {}) if settings is not None else None
    if not isinstance(block, dict) or not all(isinstance(block.get(e, []), list) for e in _wanted()):
        out("Hooks: %s is not a readable JSON object with a hooks object. Fix the file and run setup again." % path)
        return False
    before = json.dumps(settings, sort_keys=True)
    for event, groups in list(block.items()):  # drop the entries of an earlier run
        if isinstance(groups, list):
            kept = [g for g in (_without_ours(g) for g in groups) if g is not None]
            if kept or not groups:
                block[event] = kept
            else:
                del block[event]
    root = _quoted(ROOT.as_posix())
    for event, groups in _wanted().items():
        for group in groups:
            for hook in group["hooks"]:
                hook["command"] = hook["command"].replace('"${CLAUDE_PLUGIN_ROOT}"', '"%s"' % root) + " " + HOOK_MARKER
                out("Hooks: adding %s: %s" % (event, hook["command"]))
            block.setdefault(event, []).append(group)
    settings["hooks"] = block
    if json.dumps(settings, sort_keys=True) != before:
        _write_settings(path, settings)
    return True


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


def index_history(out, tty=False, clock=time.monotonic, short=None):
    """Indexes every session through the daemon, newest first: keywords only, no embedding, no Haiku call.

    Prints a progress line at every 5%, or one line redrawn in place when `tty`. A stop (SIGINT or SIGTERM) prints how far it got.
    Returns (indexed, already indexed, skipped), or None when stopped, when the daemon stops answering or fails on every session.
    """
    found = indexer.history()
    total = len(found)
    short = short or Status()
    if total:
        for line in (
            "Now the plugin indexes the previous %s sessions, newest first." % format(total, ","),
            "Stop whenever the reach is good enough, because search would work on what is indexed so far. "
            "Run /session-recall index later to index the rest.",
        ):
            out(line)
            short.step(line)
    counts = {"indexed": 0, "unchanged": 0, "skipped": 0, "failed": 0}
    begin, done, step, redrawn, width = clock(), 0, 0, False, 0
    try:
        # one request: the daemon parses on every logical CPU, commits newest first and answers once per session
        for part in ipc.stream("index", timeout=None, mode="full", progress=True) if total else ():
            if not part.get("done"):
                break
            if part["status"] == "failed":
                if redrawn:
                    print(flush=True)
                    redrawn = False
                out("  failed on session %s: %s" % (part["sid"], part["error"]))
            counts[part["status"]] += 1
            done = part["done"]
            line = progress_line(done, total, part["mtime"], clock() - begin)
            if tty:
                line = line[: shutil.get_terminal_size().columns - 1]  # a wrapped line would leave a row per redraw
                width = max(width, len(line))  # a shorter line must cover the longer one before it
                print("\r" + line.ljust(width), end="", flush=True)
                redrawn = True
            elif 20 * done // total > step:
                step = 20 * done // total
                out(line)
                short.progress(line)
        if done < total:
            raise OSError("the daemon ended the pass early")
    except (OSError, ValueError):
        if redrawn:
            print(flush=True)
        out(
            "Keyword index: the daemon stopped answering after %d sessions; see plugin.log in %s. "
            "Run setup again: it continues where it stopped." % (done, data_dir())
        )
        return None
    except KeyboardInterrupt:
        if redrawn:
            print(flush=True)
        reached = (", reached " + _day(found[done - 1][0])) if done else ""
        message = (
            "Setup stopped: %s of %s sessions indexed%s. Run /session-recall setup or /session-recall index to continue."
            % (format(done, ","), format(total, ","), reached)
        )
        out(message)
        short.step(message)
        return None
    if redrawn:
        print(flush=True)
    if found and counts["failed"] == total:
        out(
            "Keyword index: the daemon failed on every session. Fix that (see plugin.log in %s). Run setup again after fixing it."
            % data_dir()
        )
        return None
    result = (counts["indexed"], counts["unchanged"], counts["skipped"] + counts["failed"])
    out("Keyword index done: %d indexed, %d already indexed, %d skipped" % result)
    return result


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
