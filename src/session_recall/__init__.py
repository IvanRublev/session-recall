import sys

# Progress bars and search results are not cp1252: Windows pipes default to it, and -E hides PYTHONIOENCODING/PYTHONUTF8.
for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        _stream.reconfigure(encoding="utf-8", errors="replace")
