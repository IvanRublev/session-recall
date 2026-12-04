"""Progress output shared by setup and the dependency install (design section 8, Setup)."""

import os
import re
from pathlib import Path

BAR = re.compile(r"(\d/\d )?[━╸]")  # a progress line, with the step it belongs to
STEP = re.compile(r"Step (\d/\d):")


BAR_CELLS = 30


def bar(fraction):
    """A bar of 30 cells: `━` filled, `╸` at the leading edge, `─` for the rest."""
    filled = min(int(BAR_CELLS * fraction), BAR_CELLS - 1)
    return "━" * filled + "╸" + "─" * (BAR_CELLS - 1 - filled)


def left(seconds):
    """The time left as `40s`, `5m 50s` or `1h 5m`."""
    seconds = int(round(seconds))
    if seconds < 60:
        return "%ds" % seconds
    if seconds < 3600:
        return "%dm %ds" % divmod(seconds, 60)
    return "%dh %dm" % (seconds // 3600, seconds % 3600 // 60)


class Status:
    """The short file the Monitor watches (`path`, from `SESSION_RECALL_SETUP_STATUS`; empty for none): one line per step or
    message, then only the latest progress line, each line set apart by an empty line. A progress line starts with the
    step it belongs to, such as `2/5 `. The full text goes to the log."""

    def __init__(self, path=""):
        self.path, self.lines, self.bar, self.prefix = path, [], None, ""
        try:
            if path:  # the step lines an earlier writer left, without its progress line
                self.lines = [
                    ln for ln in Path(path).read_text(encoding="utf-8").splitlines() if ln and not BAR.match(ln)
                ]
        except OSError:
            pass
        for line in self.lines:
            self._note(line)

    def _note(self, text):
        found = STEP.match(text)
        if found:
            self.prefix = found.group(1) + " "

    def step(self, text):
        self.lines.append(text)
        self.bar = None
        self._note(text)
        self._write()

    def progress(self, text):
        self.bar = self.prefix + text
        self._write()

    def _write(self):
        if self.path:
            temp = self.path + ".tmp"
            with open(temp, "w", encoding="utf-8") as handle:
                handle.write("\n\n".join(self.lines + ([self.bar] if self.bar else [])) + "\n")
            os.replace(temp, self.path)
