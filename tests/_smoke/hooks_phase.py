"""Phase hooks: the daemon, the interactive delivery and stats."""

import json
import os
import signal
import time

from _smoke.context import CURRENT, DATA, QUESTION, ask, check, hook, shown, skill, stop_daemon, wait_for


def start_daemon():
    """Runs the SessionStart wrapper until a daemon answers: one that is still shutting down can hold the lock for a moment."""
    for _ in range(6):
        started = hook("SessionStart", {"source": "startup"})
        check((started.returncode, started.stdout) == (0, ""), "SessionStart prints nothing", shown(started))
        reply = wait_for("a daemon answers", ask, seconds=10, fatal=False)
        if reply:
            return reply
    check(False, "SessionStart starts the daemon")


def phase_hooks():
    """Scenario: hooks as Claude Code runs them (bash wrapper, JSON on stdin), against a real daemon.
    - SessionStart starts one daemon and writes its pid. Catches: no daemon, or a pid file that is wrong. How: ask the daemon for its pid and compare with daemon.pid.
    - A second SessionStart starts no second daemon. Catches: two daemons on one data folder. How: wait 3 s, the pid must be the same.
    - After a SIGKILL the next SessionStart starts a new daemon. Catches: a stale lock or pid file blocking the restart. How: kill, wait until no answer, run the hook, the pid must differ.
    - UserPromptSubmit returns at once with no output. Catches: the hook blocking the prompt. How: time it under 15 s; the pending file then appears through the fake claude.
    - PreToolUse delivers the result once. Catches: no delivery, or a second delivery of the same result. How: the first call prints additionalContext, the file moves to delivered/, the second call prints nothing.
    - Stats prints the Recall and Indexing blocks. Catches: a crash in the stats command. How: run `stats` and read the headings.
    """
    stop_daemon()
    first = start_daemon()
    print("     SessionStart started the daemon, pid %d" % first["pid"])
    check((DATA / "daemon.pid").read_text().strip() == str(first["pid"]), "daemon.pid holds the pid of the daemon")

    hook("SessionStart", {"source": "resume"})
    time.sleep(3)  # nothing may happen for a moment: a second daemon would show as another pid
    same = ask()
    check(
        same and same["pid"] == first["pid"] and (DATA / "daemon.pid").read_text().strip() == str(first["pid"]),
        "a second SessionStart gives no second daemon",
        "first %s, now %s" % (first, same),
    )

    os.kill(first["pid"], getattr(signal, "SIGKILL", signal.SIGTERM))
    wait_for("the killed daemon is gone", lambda: ask() is None)
    second = start_daemon()
    check(second["pid"] != first["pid"], "a hook after the kill starts a new daemon")

    began = time.time()
    prompted = hook("UserPromptSubmit", {"prompt": QUESTION, "prompt_id": "smoke-1"})
    check(
        prompted.returncode == 0 and prompted.stdout == "" and time.time() - began < 15,
        "UserPromptSubmit returns at once with no output",
        shown(prompted),
    )
    pending = DATA / "pending" / (CURRENT + ".json")
    wait_for("the daemon writes the pending file through the fake claude", pending.exists, seconds=180)

    pre = {"tool_name": "Bash", "tool_input": {"command": "ls"}}
    delivered = hook("PreToolUse", pre)
    context = (
        json.loads(delivered.stdout)["hookSpecificOutput"]["additionalContext"] if delivered.stdout.strip() else ""
    )
    check(
        delivered.returncode == 0 and context.startswith("session-recall:"),
        "PreToolUse delivers the result",
        shown(delivered),
    )
    check(
        not pending.exists() and len(list((DATA / "delivered").glob("*.json"))) == 1,
        "the delivered result moved into delivered/",
    )
    again = hook("PreToolUse", pre)
    check((again.returncode, again.stdout) == (0, ""), "a second PreToolUse delivers nothing", shown(again))

    stats = skill("stats")
    lines = stats.stdout.splitlines()
    check(
        stats.returncode == 0 and "Recall" in lines and "Indexing" in lines,
        "stats prints the recall and indexing blocks",
        shown(stats),
    )
