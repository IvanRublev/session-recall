"""The pause record `haiku.json` in the data folder, which only the daemon writes: why Haiku work waits and until when."""

import json
import os
import shutil
import time

from ..paths import data_dir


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
