"""The per-user daemon: the only writer of the data folder, serving search and index requests (design section 8)."""

import os
import signal
import socket
import threading
import time
from contextlib import contextmanager

from ..core import config
from ..core.paths import data_dir, projects_dir
from ..index import indexer
from ..recall import search
from ..vector import embedder
from . import indexing, ipc, recall_log, status, workers
from .embedding import EmbeddingMixin
from .indexing import IndexingMixin
from .recalling import RecallMixin
from .serving import ServingMixin, identity
from .startup import acquire_lock, recover
from .summarizing import SummaryMixin
from .sweeping import SweepMixin

GROUP = 16  # sessions per keyword commit of a pass over many sessions (design section 3, step 7)


class Daemon(ServingMixin, IndexingMixin, EmbeddingMixin, RecallMixin, SummaryMixin, SweepMixin):
    def __init__(self):
        self.stop = threading.Event()
        self.writing = threading.Lock()
        self.count = threading.Lock()
        self.pending = 0
        self.last_query = time.monotonic()
        self.idle_seconds = float(config.get("daemon_idle_minutes")) * 60
        self.token = None
        self.threads = []
        self.pool = embedder.Pool(self.store)
        self.query_model = None
        self.loading = threading.Lock()
        self.recalling = threading.Lock()
        self.searches = {}  # conversation id -> its running interactive search
        self.last_prompt = {}  # conversation id -> prompt id of its latest search
        self.stopped = {}  # session id -> when its last turn ended (epoch), for the sessions waiting for a summary

    @contextmanager
    def busy(self):
        """Counts the caller's work as pending, so the daemon does not end for idleness while it runs."""
        with self.count:
            self.pending += 1
        try:
            yield
        finally:
            with self.count:
                self.pending -= 1

    def idle(self):
        return self.pending == 0 and not self.pool.busy() and time.monotonic() - self.last_query > self.idle_seconds

    def handle(self, request, send=None):
        op = request.get("op")
        if op == "version":
            return {"version": ipc.version(), "pid": os.getpid()}
        if op == "exit":
            self.stop.set()
            return {"ok": True}
        self.last_query = time.monotonic()
        try:
            if op == "search":
                output = search.run(request["query"], request.get("sid"), self.embed_query, send, self.want)
                recall_log.recall("explicit", "explicit", output)
                return {"output": output}
            if op == "index":
                return self.index(request.get("target"), request.get("mode"), send if request.get("progress") else None)
            if op == "stop":
                return self.stop_hook(request["sid"])
            if op == "recall":
                return self.recall(request["sid"], request["prompt"], request.get("prompt_id"))
            if op == "status":
                return {"output": self.status()}
            return {"error": "session-recall: unknown request %r" % op}
        finally:
            self.last_query = time.monotonic()

    def status(self):
        return status.report(self)

    def index_range(self, period, full, send):
        """Indexes the sessions last written in `period` (all when None), newest first, and returns the summary line.

        Workers parse them in any order and the commits follow the newest-first order, in groups of at most `GROUP` with
        one keyword commit each, so a stop leaves no gap behind the date `send` reports and the index equals the serial
        one. `full` runs one worker per logical CPU; otherwise one low-priority worker runs under the 30% cap, the
        commits included.
        """
        scanned = indexer.scan(period)
        found = [(mtime, path.stem) for mtime, path in scanned]
        with workers.Pool(workers.count(len(found)) if full else 1, low=not full) as pool:
            commits = indexing.GroupCommit(self, found, send, None if full else pool.duty())
            for sid, result in pool.ordered([sid for _, sid in found], {path.stem: path for _, path in scanned}):
                commits.group.append((sid, result))
                if len(commits.group) >= GROUP or not pool.ready():
                    commits.commit()
                if self.stop.is_set():  # an `exit` request: the group is committed, the rest waits for the next pass
                    break
            if commits.group:
                commits.commit()
        return commits.summary()

    def sweep(self):
        if not projects_dir().is_dir():
            return  # an unmounted projects folder must not delete every session
        with self.busy():
            self.sweep_pass()

    def run(self):
        recover()
        self.requeue_wanted()
        listener = self.listen()
        signal.signal(signal.SIGTERM, lambda *_: self.stop.set())
        threading.Thread(target=self.sweeper, daemon=True).start()
        threading.Thread(target=self.summarizer, daemon=True).start()
        try:
            while not self.stop.is_set() and not self.idle():
                try:
                    conn, _ = listener.accept()
                except socket.timeout:
                    recall_log.log_delivered()
                    continue
                thread = threading.Thread(target=self.serve, args=(conn,), daemon=True)
                thread.start()
                self.threads = [t for t in self.threads if t.is_alive()] + [thread]
        finally:
            listener.close()
            for path, made in self.files.items():
                try:
                    if identity(path) == made:  # a file another daemon put at the path stays
                        path.unlink()
                except OSError:
                    pass
            for (
                thread
            ) in self.threads:  # a running index ends after its current group and answers before the process ends
                thread.join()
            self.pool.close()


def main():
    lock = acquire_lock()
    if lock is None:
        return
    pid = data_dir() / "daemon.pid"
    pid.write_text(str(os.getpid()))
    Daemon().run()
    try:
        if pid.read_text() == str(os.getpid()):  # a pid file another daemon wrote stays
            pid.unlink()
    except OSError:
        pass


if __name__ == "__main__":
    main()
