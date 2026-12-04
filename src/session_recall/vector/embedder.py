"""Embedding with nomic-embed-text-v1.5, and the capped child process that does it in the background
(design section 8, Background embedder)."""

import base64
import json
import os
import shutil
import subprocess
import sys
import threading
import time
import traceback
from pathlib import Path

from . import chunker, model

CAP = 0.3
THREADS = 2
BATCH = 8  # chunks per round trip to the child; the duty cycle sleeps after each
CHILD_IDLE = 300  # seconds without work before the child is ended
SRC = Path(__file__).resolve().parents[2]


def _unit(rows):
    import numpy

    rows = numpy.array(list(rows), dtype="float32")
    return rows / numpy.linalg.norm(rows, axis=1, keepdims=True)


def documents(loaded, texts):
    """Unit-length float32 rows for chunk texts."""
    return _unit(loaded.embed([chunker.DOCUMENT_PREFIX + text for text in texts]))


def query(loaded, text):
    """The unit-length float32 vector of a query, cut to 2,048 tokens."""
    return _unit(loaded.embed([chunker.QUERY_PREFIX + chunker.cut_query(text)]))[0]


class DutyCycle:
    """Sleeps after each batch until the process's CPU time averages `cap` or less of wall time x CPUs."""

    def __init__(self, cpu=time.process_time, wall=time.monotonic, cpus=None, sleep=time.sleep, cap=CAP):
        self.cpu, self.wall, self.sleep, self.cap = cpu, wall, sleep, cap
        self.cpus = cpus or os.cpu_count() or 1
        self.cpu_start, self.wall_start = cpu(), wall()

    def pause(self):
        """Sleeps as long as the cap needs; returns the seconds slept."""
        needed = (self.cpu() - self.cpu_start) / (self.cap * self.cpus)
        seconds = max(0.0, needed - (self.wall() - self.wall_start))
        if seconds:
            self.sleep(seconds)
        return seconds


def spawn(module, low=True, *args):
    """Starts `python -m module` with a pipe on its stdin and stdout, at low scheduling priority when `low`:
    `nice` plus `taskpolicy -b` on macOS, `IDLE_PRIORITY_CLASS` on Windows; on Linux the child calls `os.nice(19)` itself."""
    command = [sys.executable, "-E", "-s", "-m", module, *args]
    flags = {}
    if sys.platform == "win32":
        if low:
            flags["creationflags"] = 0x00000040  # IDLE_PRIORITY_CLASS
    elif low and sys.platform == "darwin" and shutil.which("nice") and shutil.which("taskpolicy"):
        command = ["nice", "-n", "19", "taskpolicy", "-b"] + command
    return subprocess.Popen(command, cwd=str(SRC), stdin=subprocess.PIPE, stdout=subprocess.PIPE, **flags)


class Job:
    def __init__(self, sid, idx, ids, texts):
        self.sid, self.idx, self.ids, self.texts = sid, idx, ids, texts
        self.lines = {row[2] for row in ids}
        self.parts, self.pos, self.dropped = [], 0, False


class Pool:
    """The daemon's side: queued embedding jobs, one capped child process, and `done(job, matrix)` for each finished job.

    New Stop-hook jobs (`front`) are served first, then those of wanted sessions, then the rest, one batch
    at a time, so a long session does not hold back the vectors of other sessions' new turns.
    """

    def __init__(self, done):
        self.done = done
        self.cv = threading.Condition()
        self.fresh, self.wanted, self.rest, self.running = [], [], [], False
        self.closed = False
        self.child = None
        self.thread = None

    def add(self, sid, idx, ids, texts, front, wanted=False):
        if not texts:
            return
        with self.cv:
            (self.fresh if front else self.wanted if wanted else self.rest).append(Job(sid, idx, ids, texts))
            if self.thread is None:
                self.thread = threading.Thread(target=self._run, daemon=True)
                self.thread.start()
            self.cv.notify_all()

    def queued_lines(self, sid):
        with self.cv:
            return {line for job in self.fresh + self.wanted + self.rest if job.sid == sid for line in job.lines}

    def others(self, job):
        """True when the session of `job` has another job queued."""
        with self.cv:
            return any(j.sid == job.sid and j is not job for j in self.fresh + self.wanted + self.rest)

    def promote(self, sid):
        """Moves the session's queued jobs of the rest into the wanted tier."""
        with self.cv:
            for job in [j for j in self.rest if j.sid == sid]:
                self.rest.remove(job)
                self.wanted.append(job)

    def drop(self, sid):
        """Forgets the session's queued work; a batch of it that is running is discarded when it returns."""
        with self.cv:
            for queue in (self.fresh, self.wanted, self.rest):
                for job in [j for j in queue if j.sid == sid]:
                    job.dropped = True
                    queue.remove(job)

    def busy(self):
        with self.cv:
            return bool(self.fresh or self.wanted or self.rest or self.running)

    def wait_idle(self, seconds):
        with self.cv:
            return self.cv.wait_for(lambda: not (self.fresh or self.wanted or self.rest or self.running), seconds)

    def close(self):
        with self.cv:
            self.closed = True
            self.cv.notify_all()
        if self.thread:
            self.thread.join(10)
        self._end_child()

    def _remove(self, job):
        for queue in (self.fresh, self.wanted, self.rest):
            if job in queue:
                queue.remove(job)

    def _run(self):
        while True:
            with self.cv:
                while not (self.fresh or self.wanted or self.rest) and not self.closed:
                    if not self.cv.wait(CHILD_IDLE):
                        self._end_child()
                if self.closed:
                    return
                job = (self.fresh or self.wanted or self.rest)[0]
                self.running = True
            low = job.pos + BATCH
            try:
                matrix = self._embed(job.texts[job.pos : low])
            except Exception:
                traceback.print_exc()
                self._end_child()
                matrix = None  # the lines stay without vectors until the next Stop hook or sweep reaches them
            with self.cv:
                finished = matrix is None or low >= len(job.texts)
                if matrix is not None and not job.dropped:
                    job.parts.append(matrix)
                    job.pos = low
            if finished and matrix is not None and not job.dropped:
                try:
                    import numpy

                    self.done(job, numpy.concatenate(job.parts))
                except Exception:
                    traceback.print_exc()
            with self.cv:
                if finished:
                    self._remove(job)  # after `done`, so queued_lines still covers the lines until they are stored
                self.running = False
                self.cv.notify_all()

    def _spawn(self):
        return spawn("session_recall.vector.embedder")

    def _embed(self, texts):
        """The rows for `texts`, computed by the child; it starts on first use."""
        import numpy

        if self.child is None or self.child.poll() is not None:
            self.child = self._spawn()
        self.child.stdin.write((json.dumps({"texts": texts}) + "\n").encode("utf-8"))
        self.child.stdin.flush()
        line = self.child.stdout.readline()
        if not line:
            raise OSError("the embedder child ended")
        return numpy.frombuffer(base64.b64decode(json.loads(line)["vectors"]), dtype="float32").reshape(len(texts), -1)

    def _end_child(self):
        child, self.child = self.child, None
        if child is not None:
            child.stdin.close()
            try:
                child.wait(5)
            except subprocess.TimeoutExpired:
                child.kill()
                child.wait()
            child.stdout.close()


def main():
    """The child: one JSON line of texts in, one JSON line of base64 float32 rows out, until its input ends."""
    if sys.platform not in ("win32", "darwin"):
        os.nice(19)  # macOS starts it under `nice` and `taskpolicy -b`, Windows with IDLE_PRIORITY_CLASS
    loaded = model.load(threads=THREADS)
    duty = DutyCycle()
    for line in sys.stdin.buffer:
        rows = documents(loaded, json.loads(line)["texts"])
        sys.stdout.write(json.dumps({"vectors": base64.b64encode(rows.tobytes()).decode("ascii")}) + "\n")
        sys.stdout.flush()
        duty.pause()


if __name__ == "__main__":
    main()
