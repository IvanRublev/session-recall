import os
import sys


def birth_time(path):
    """File birth time in seconds, or None where the filesystem has none."""
    if os.environ.get("SESSION_RECALL_TEST_NO_BIRTHTIME") == "1":
        return None
    st = os.stat(path)
    if sys.platform == "win32":
        return st.st_ctime
    return getattr(st, "st_birthtime", None)
