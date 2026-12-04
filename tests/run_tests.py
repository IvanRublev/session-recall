"""Runs every tests/test_*.py file in its own process, 8 at a time (`-j N` or SESSION_RECALL_TEST_JOBS for another number).

Each file builds its own temporary folders, so the files do not share state. Prints one line per file; the output of a
failing file follows. Exit code 1 when any file fails. Usage: python3 tests/run_tests.py [-j N] [test_file.py ...]
"""

import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent


def run(name):
    out = subprocess.run(
        [sys.executable, "-m", "unittest", "discover", "-s", str(HERE), "-p", name],
        capture_output=True,
        text=True,
        cwd=str(HERE.parent),
    )
    return name, out.returncode, out.stdout + out.stderr


def main(argv):
    jobs = int(os.environ.get("SESSION_RECALL_TEST_JOBS", "8"))
    if argv[:1] == ["-j"]:
        jobs, argv = int(argv[1]), argv[2:]
    names = argv or sorted(p.name for p in HERE.glob("test_*.py"))
    failed = 0
    with ThreadPoolExecutor(jobs) as pool:
        for name, code, output in pool.map(run, names):
            print(
                "%s %s: %s" % ("ok  " if code == 0 else "FAIL", name, (output.strip().splitlines() or [""])[-1]),
                flush=True,
            )
            if code:
                failed += 1
                print(output, flush=True)
    print("%d of %d files failed" % (failed, len(names)) if failed else "all %d files passed" % len(names))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
