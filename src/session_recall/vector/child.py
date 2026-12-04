"""Starting a Python module as a child process with pipes on its stdin and stdout, at low scheduling priority."""

import shutil
import subprocess
import sys
from pathlib import Path

SRC = Path(__file__).resolve().parents[2]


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
