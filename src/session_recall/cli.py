"""The `/session-recall` skill commands. Called by scripts/skill.sh, which skills/session-recall/SKILL.md runs."""

import os
import sys
import time

from .runtime import ipc
from .stats import usage
from .core.paths import data_dir, index_marker, interactive_marker
from .core.progress import Status


MODES = {"--capped": "capped", "--full": "full"}


def interactive(argv):
    """`interactive [on|off|status]`: reads and writes the marker itself, no daemon."""
    marker = interactive_marker()
    if argv == ["off"]:
        marker.parent.mkdir(parents=True, exist_ok=True)
        marker.touch()
        pending = data_dir() / "pending"
        for pattern in ("*.json", "*.running"):
            for path in pending.glob(pattern):
                path.unlink(missing_ok=True)
        print(
            "session-recall: interactive recall is off. /session-recall <query> still searches earlier sessions. "
            "Turn it on with /session-recall interactive on."
        )
    elif argv == ["on"]:
        marker.unlink(missing_ok=True)
        print("session-recall: interactive recall is on.")
    elif argv in ([], ["status"]):
        print("session-recall: interactive recall is %s." % ("off" if marker.exists() else "on"))
    else:
        print("Usage: /session-recall interactive [on|off|status]")
        return 1
    return 0


def index_switch(word):
    """`index on|off`: the marker is the state; `off` also tells a running daemon to exit."""
    marker = index_marker()
    if word == "off":
        marker.parent.mkdir(parents=True, exist_ok=True)
        marker.touch()
        try:
            ipc.call("exit", timeout=2)
        except (OSError, ValueError):
            pass
        print(
            "session-recall: indexing is off and the daemon is stopped. Searches and indexing wait for "
            "/session-recall index on."
        )
    else:
        marker.unlink(missing_ok=True)
        print("session-recall: indexing is on.")
    return 0


def _local(argv):
    """The exit code of a command that needs no daemon (interactive, index on/off, stats); None for any other."""
    if argv[:1] == ["interactive"]:
        return interactive(argv[1:])
    if argv[:1] == ["index"] and argv[1:2] in (["on"], ["off"]):
        if len(argv) > 2:
            print("Usage: /session-recall index [on|off|status]")
            return 1
        return index_switch(argv[1])
    if argv[:1] == ["stats"] and len(argv) <= 2:  # reads the ledger itself: no tokens, no daemon
        text = usage.report(argv[1] if len(argv) > 1 else None)
        print(text if text else "session-recall: stats takes YYYY-MM or all.", end="" if text else "\n")
        return 0 if text else 1
    return None


def _index_request(options):
    """The daemon request of `index [--capped|--full] [period|session-id]`; None when the options do not fit."""
    flags = [a for a in options if a in MODES]
    rest = [a for a in options if a not in MODES]
    if len(flags) > 1 or len(rest) > 1:
        return None
    return "index", {
        "target": rest[0] if rest else None,
        "mode": MODES[flags[0]] if flags else "capped",
        "progress": True,
    }


def _request(argv):
    """The daemon's (op, args) for the command; an exit code instead when it is a usage error or has nothing to ask."""
    if argv and argv[0] == "index" and argv[1:] != ["status"]:
        request = _index_request(argv[1:])
        if request is None:
            print("Usage: /session-recall index [--capped|--full] [period|session-id]")
            return 1
        return request
    if argv in (["status"], ["index", "status"]):
        return "status", {}
    if argv:
        return "search", {"query": " ".join(argv), "sid": os.environ.get("CLAUDE_CODE_SESSION_ID")}
    print("session-recall: give a query, or index [period|session-id].")
    return 0


def _stream(op, args):
    """Prints the daemon's replies to `op` as they come and returns the exit code."""
    printed = passed = False
    begin = time.monotonic()
    status = Status(os.environ.get("SESSION_RECALL_INDEX_STATUS", ""))
    try:
        for reply in ipc.stream(op, timeout=None, **args):
            if reply.get("done"):  # an index pass: one part per session, as in setup's history pass
                passed = True
                from .install.setup import progress_line  # heavy imports, so only a pass loads them

                line = progress_line(reply["done"], reply["total"], reply["mtime"], time.monotonic() - begin)
                print(line, flush=True)
                status.progress(line)
            elif reply.get("progress"):
                print(reply["progress"], file=sys.stderr, flush=True)
            else:
                print(("\n" if printed else "") + (reply.get("output") or reply.get("error", "")), flush=True)
                printed = True
    except (OSError, ValueError):
        print("session-recall: the daemon stopped answering; see plugin.log in the data folder.")
        return 1
    code = 1 if "error" in reply else reply.get("code", 0)
    if passed and code == 0:
        banner = "Indexing finished. Search your earlier sessions now, for example: /session-recall where did we decide the retention period"
        print(banner, flush=True)
        status.step(banner)
    return code


def main(argv):
    code = _local(argv)
    if code is not None:
        return code
    request = _request(argv)
    if isinstance(request, int):
        return request
    if index_marker().exists():
        print("session-recall: indexing is off: run /session-recall index on.")
        return 0
    if not ipc.ensure(wait=True):
        print("session-recall: the daemon did not start; see plugin.log in the data folder.")
        return 1
    return _stream(*request)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
