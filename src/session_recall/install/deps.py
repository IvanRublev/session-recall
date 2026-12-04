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


class PackageProgress:
    """The packages pip has met so far, and where each one goes: a progress line to `out` and to the `status` file."""

    def __init__(self, out, status, clock=time.monotonic, expected=EXPECTED):
        self.out, self.status, self.clock, self.expected = out, status, clock, expected
        self.begin, self.seen, self.last = clock(), set(), ""

    def meet(self, name):
        """Shows a line for `name` the first time pip names it."""
        if name in self.seen:
            return
        self.seen.add(name)
        self.last = name
        self._show(progress_line(len(self.seen), name, self.clock() - self.begin, self.expected))

    def finish(self):
        """Shows the 100% line, once pip has exited 0 having met a package."""
        if self.last:
            self._show(
                progress_line(len(self.seen), self.last, self.clock() - self.begin, self.expected, finished=True)
            )

    def _show(self, line):
        self.out(line)
        self.status.progress(line)


def install(requirements, log, progress, command=None):
    """Runs pip, writes all its output to `log` and a progress line for each package it meets to `progress`; returns pip's exit code."""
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
    with (
        open(log, "w", encoding="utf-8") as sink,
        subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, universal_newlines=True) as pip,
    ):
        for text in pip.stdout:
            sink.write(text)
            sink.flush()
            found = SEEN.match(text)
            if found:
                progress.meet(found.group(1).lower().replace("_", "-"))
    if pip.returncode == 0:
        progress.finish()
    return pip.returncode


def main(argv):
    requirements, log = argv
    return install(
        requirements,
        log,
        PackageProgress(
            lambda line: print(line, flush=True), Status(os.environ.get("SESSION_RECALL_SETUP_STATUS", ""))
        ),
    )


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
