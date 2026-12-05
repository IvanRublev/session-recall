"""Runs every test_*.py file under tests/ in its own process, 8 at a time (`-j N` or SESSION_RECALL_TEST_JOBS for another number).

Each file builds its own temporary folders, so the files do not share state. Prints one line per file as soon as
that file finishes, in completion order; the output of a failing file follows. Exit code 1 when any file fails. Usage: python3 tests/run_tests.py [-j N] [test_file.py ...]
"""

import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

HERE = Path(__file__).resolve().parent
FOLDERS = [HERE] + sorted(
    {p.parent for p in HERE.rglob("test_*.py")} - {HERE}
)  # the tests/ folders mirror src/session_recall/


def run(name):
    folder = next(f for f in FOLDERS if (f / name).exists())
    env = dict(
        os.environ, PYTHONPATH=os.pathsep.join(str(f) for f in FOLDERS + [HERE / "_support"])
    )  # tests import each other and the helpers in _support/ by file name
    out = subprocess.run(
        [sys.executable, "-m", "unittest", "discover", "-s", str(folder), "-p", name],
        capture_output=True,
        text=True,
        cwd=str(HERE.parent),
        env=env,
    )
    return name, out.returncode, out.stdout + out.stderr


def main(argv):
    jobs = int(os.environ.get("SESSION_RECALL_TEST_JOBS", "8"))
    if argv[:1] == ["-j"]:
        jobs, argv = int(argv[1]), argv[2:]
    names = argv or sorted(p.name for f in FOLDERS for p in f.glob("test_*.py"))
    failed = 0
    with ThreadPoolExecutor(jobs) as pool:
        for future in as_completed([pool.submit(run, name) for name in names]):
            name, code, output = future.result()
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
