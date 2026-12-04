"""One interactive search: a typed prompt ranked, judged by Haiku and turned into the pending result (design section 5)."""

import logging
import threading
from datetime import datetime

from ..core import config, haiku
from . import explicit, pointers, search
from .asking import Ask
from ..core.paths import data_dir

SESSIONS, PER_SESSION = 3, 2


def injected(sid):
    """The sessions already written into a pending result of conversation `sid`."""
    try:
        return set((data_dir() / "pending" / (sid + ".injected")).read_text(encoding="utf-8").split())
    except OSError:
        return set()


class Search:
    """Runs in its own thread; `stop` ends it, and a stopped search returns no result."""

    def __init__(self, sid, prompt, embed, want):
        self.sid, self.prompt, self.embed, self.want = sid, prompt, embed, want
        self.cancel = threading.Event()
        self.asking = None

    def stop(self):
        """Kills the search's `claude -p` and ends its wait for a usage limit."""
        self.cancel.set()
        if self.asking:
            self.asking.stream.close()

    def run(self):
        """`{"question", "yes", "text", "sessions"}`, or None when there is nothing to inject: no candidate, a best cosine
        below the threshold, `needs_past` false, no pick, a failure or a stop."""
        try:
            return self._run()
        except haiku.HaikuError:
            return None  # a limit that outlasts the wait, an expired login, no CLI, malformed output, a stop
        except Exception:
            logging.exception("interactive search failed")
            return None
        finally:
            if self.asking:
                self.asking.stream.close()

    def _run(self):
        query = search.Query(self.prompt, self.sid, self.embed)
        skip, count = injected(self.sid), int(config.get("interactive_candidates"))
        rows = [r for r in search.rank(query, limit=count + len(skip)) if r[1] not in skip][:count]
        if not rows:
            return None
        if all(meta.get("vectors") for _, _, meta in rows):
            raw = [cosine for sid, (cosine, _) in search._vector_scores(query, None).items() if sid not in skip]
            if raw and max(raw) < float(config.get("interactive_threshold")):
                return None
        sessions = explicit.load(rows)
        if not sessions:
            return None
        kept = explicit._fit(self.prompt, [(n, s, "yes") for n, s in enumerate(sessions)])
        self.asking = Ask(self.prompt, lambda part: None, self.cancel, gated=True)
        items = [i for n, s, _ in kept for i in explicit._node_items(n, s)]
        picks = self.asking.ask(items, {i["id"] for i in items}, [s.sid for _, s, _ in kept])
        self.asking.stream.finish()
        if not self.asking.needs_past:
            return None
        chosen = explicit.choose(query, kept, picks, SESSIONS, PER_SESSION)
        if not chosen or self.cancel.is_set():
            return None
        sids = sorted({p["sid"] for p in chosen})
        self.want(set(sids))
        return {
            "question": self.prompt,
            "yes": any(not p["possible"] for p in chosen),
            "sessions": sids,
            "text": pointers.render(self.prompt, chosen, datetime.now()),
        }
