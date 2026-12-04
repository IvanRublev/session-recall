"""Recall records for the results the agent received: an explicit search's output, and each interactive result the hook
has had time to read (`delivered/`). Written into the usage ledger by the daemon."""

import json
import logging
import re
import time

from ..core import ledger
from ..core.paths import data_dir
from ..recall import pointers
from ..vector import chunker


def estimate_tokens(text):
    """Tokens of `text` by the embedder's tokenizer; characters over four when the model is not on disk.

    shortcut: the fallback is an order of magnitude, not a count; the figure is shown with `~` either way.
    """
    try:
        return len(chunker._offsets(text))
    except Exception:
        logging.exception("counting tokens with the embedder's tokenizer failed")
        return len(text) // 4


def recall(mode, delivery, text):
    """A recall record for a result the agent received; nothing when `text` holds no pointer."""
    sessions = pointers.sessions_in(text)
    if sessions:
        ledger.append(
            type="recall",
            mode=mode,
            delivery=delivery,
            sessions=sorted(set(sessions)),
            items=len(sessions),
            characters=len(text),
            tokens=estimate_tokens(text),
        )


SETTLE = 2  # seconds a claimed file is left alone: the hook that claimed it reads it right after the rename
STOP_SETTLE = 600  # a Stop delivery injects only the file's path, which Claude reads in its next step


def log_delivered():
    """Records and deletes each claimed result in `delivered/` that the hook has had time to read."""
    try:
        files = sorted((data_dir() / "delivered").glob("*.json"))
    except OSError:
        return
    for path in files:
        found = re.fullmatch(r"(.+)-(\d+)\.\d+(?:\.(\w+))?\.json", path.name)
        if (
            not found
            or time.time_ns() - int(found.group(2)) < (STOP_SETTLE if found.group(3) == "stop" else SETTLE) * 1e9
        ):
            continue
        try:
            text = json.loads(path.read_text(encoding="utf-8"))["text"]
            path.unlink()
        except (OSError, ValueError, KeyError, TypeError):
            continue
        if isinstance(text, str):
            recall("interactive", found.group(3) or "unknown", text)
