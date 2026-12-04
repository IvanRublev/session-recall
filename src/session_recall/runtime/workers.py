"""Index workers: child processes that parse JSONL files for the daemon, which stays the only writer (design section 8)."""

import logging
import os
import pickle
import sys
import threading
import time
import traceback
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from queue import Empty, Queue

from ..vector import embedder
from ..index import indexer

AHEAD = 4  # sessions parsed ahead of the one being committed, per worker


def count(sessions):
    """Worker processes of a full-speed run: one per logical CPU, at least 1, and no more than `sessions`."""
    return max(1, min(sessions, os.cpu_count() or 1))


class Pool:
    """`size` child processes, started on first use, each running `indexer.prepare`; `low` runs them at low priority.

    The pickle on the pipes carries only what the child's own code made, so the daemon loads nothing foreign.
    """

    def __init__(self, size, low=False):
        self.size, self.low = size, low
        self.free, self.children, self.spent, self.waiting = Queue(), [], {}, deque()
        self.lock = threading.Lock()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def _new(self):
        child = embedder.spawn("session_recall.runtime.workers", self.low, *(["low"] if self.low else []))
        self.children.append(child)
        return child

    def _child(self):
        """An idle child; a new one while fewer than `size` exist, else the next to become idle."""
        try:
            return self.free.get_nowait()
        except Empty:
            pass
        with self.lock:
            if len(self.children) < self.size:
                return self._new()
        return self.free.get()

    def prepare(self, sid, force=False, path=None):
        """What `indexer.prepare` returns for the session, computed by a child. `sid` None only starts a child."""
        child = self._child()
        try:
            pickle.dump((sid, force, path), child.stdin)
            child.stdin.flush()
            kind, value, spent = pickle.load(child.stdout)
        except (OSError, EOFError):
            raise OSError("the index worker ended") from None
        self.spent[child.pid] = spent
        self.free.put(child)
        if kind == "notfound":
            raise indexer.SessionNotFound(sid)
        if kind == "error":
            raise RuntimeError(value)
        return value

    def start(self):
        """Starts every child and waits until each is ready, so a timing leaves the start-up out."""
        with self.lock:
            fresh = [self._new() for _ in range(self.size - len(self.children))]
        for child in fresh:
            pickle.dump((None, False, None), child.stdin)
            child.stdin.flush()
        for child in fresh:
            pickle.load(child.stdout)
            self.free.put(child)

    def cpu(self):
        """CPU seconds the children have used so far."""
        return sum(self.spent.values())

    def duty(self):
        """A duty cycle for the calling thread that holds the children and that thread to the 30% cap."""
        return embedder.DutyCycle(cpu=lambda: time.thread_time() + self.cpu())

    def ordered(self, sids, paths=None):
        """Yields (session id, result) in the order of `sids`, where the result is what `prepare` returned or the exception
        it raised. `paths` maps session ids to their JSONL files when the caller has them. Children parse up to `AHEAD`
        sessions each beyond the one yielded, so a slow session holds back the
        results behind it, not the other children. Closing the generator ends the children."""
        executor, waiting = ThreadPoolExecutor(self.size), self.waiting

        def settled(future):
            return future.exception() or future.result()

        try:
            for sid in sids:
                waiting.append(
                    (
                        sid,
                        executor.submit(self.prepare, sid, path=paths[sid])
                        if paths
                        else executor.submit(self.prepare, sid),
                    )
                )
                if len(waiting) >= AHEAD * self.size:
                    sid, future = waiting.popleft()
                    yield sid, settled(future)
            while waiting:
                sid, future = waiting.popleft()
                yield sid, settled(future)
        finally:
            executor.shutdown(wait=False, cancel_futures=True)
            self.close()

    def ready(self):
        """True when the next result `ordered` yields is already parsed."""
        return bool(self.waiting) and self.waiting[0][1].done()

    def close(self):
        for child in self.children:
            child.kill()
            child.wait()
            for pipe in (child.stdin, child.stdout):
                try:
                    pipe.close()
                except OSError:
                    pass  # a request that was never flushed
        self.children = []


def main():
    """The child: one pickled (session id, force, path) in, one pickled (kind, value, CPU seconds so far) out, until its input ends.
    The argument `low` lowers its own priority on Linux."""
    if sys.argv[1:] == ["low"] and sys.platform not in ("win32", "darwin"):
        os.nice(19)  # macOS starts it under `nice` and `taskpolicy -b`, Windows with IDLE_PRIORITY_CLASS
    inp, out = sys.stdin.buffer, sys.stdout.buffer
    while True:
        try:
            sid, force, path = pickle.load(inp)
        except EOFError:
            return
        try:
            reply = ("ok", None if sid is None else indexer.prepare(sid, force, path))
        except indexer.SessionNotFound:
            reply = ("notfound", None)
        except Exception:
            logging.exception("preparing session %s failed", sid)
            reply = ("error", traceback.format_exc())
        pickle.dump(reply + (time.process_time(),), out)
        out.flush()


if __name__ == "__main__":
    main()
