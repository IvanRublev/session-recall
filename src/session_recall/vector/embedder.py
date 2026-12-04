"""Embedding with nomic-embed-text-v1.5, and the capped child process that does it in the background
(design section 8, Background embedder)."""

import base64
import json
import os
import sys
import time

from . import chunker, model
from .child import spawn  # noqa: F401  (workers.py starts its processes with `embedder.spawn`)
from .pool import BATCH, Job, Pool  # noqa: F401  (the daemon queues its jobs with `embedder.Pool`)

CAP = 0.3
THREADS = 2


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
