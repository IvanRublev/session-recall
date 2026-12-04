"""Installs the requirements into the venv, one progress line per package (design section 8, Setup).

Runs under the venv's python, before the venv has any package, so it imports the standard library only.
"""

import os
import re
import subprocess
import sys
import time

from ..core.progress import Status, bar, left

EXPECTED = 41  # about how many packages pip meets for requirements.txt; only scales the bar, which they fill to 90%
PACKAGES_SHARE = 0.9  # the last 10% is left for pip to finish; 100% shows when pip exits 0
SEEN = re.compile(
    r"^(?:Collecting |Requirement already satisfied: |Processing (?:\S*/)?)([A-Za-z0-9._-]+?)(?:-\d\S*\.whl)?(?:[=<>!~ \[(;]|$)"
)


def progress_line(done, name, elapsed, expected=EXPECTED, finished=False):
    """The bar, the percent, the package and, from 5% on, the estimated time left; the packages take 90% of the bar and 100% shows when pip ends."""
    fraction = 1.0 if finished else PACKAGES_SHARE * min(done / max(expected, 1), 1)
    line = "%s %d%% · %s package" % (bar(fraction), int(100 * fraction), name)
    if 0.05 <= fraction < 1:
        line += " · completes in about " + left(elapsed / fraction - elapsed)
    return line


def install(requirements, log, out, status, command=None, clock=time.monotonic, expected=EXPECTED):
    """Runs pip, writes all its output to `log` and a progress line to `out` and `status` for each package it meets; returns pip's exit code."""
    command = command or [
        sys.executable,
        "-E",
        "-s",
        "-m",
        "pip",
        "install",
        "--disable-pip-version-check",
        "--only-binary=:all:",
        "-r",
        requirements,
    ]
    begin, seen, last = clock(), set(), ""
    with (
        open(log, "w", encoding="utf-8") as sink,
        subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, universal_newlines=True) as pip,
    ):
        for text in pip.stdout:
            sink.write(text)
            sink.flush()
            found = SEEN.match(text)
            name = found.group(1).lower().replace("_", "-") if found else None
            if name and name not in seen:
                seen.add(name)
                last = name
                line = progress_line(len(seen), name, clock() - begin, expected)
                out(line)
                status.progress(line)
    if pip.returncode == 0 and last:
        line = progress_line(len(seen), last, clock() - begin, expected, finished=True)
        out(line)
        status.progress(line)
    return pip.returncode


def main(argv):
    requirements, log = argv
    return install(
        requirements,
        log,
        lambda line: print(line, flush=True),
        Status(os.environ.get("SESSION_RECALL_SETUP_STATUS", "")),
    )


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
