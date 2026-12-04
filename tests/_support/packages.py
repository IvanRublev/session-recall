"""Test-only copies of the pinned packages and the shared model cache, filled once per machine."""

import os
import subprocess
import sys
import tempfile
from pathlib import Path


def _tantivy_dir():
    path = Path(tempfile.gettempdir()) / "session-recall-test-tantivy-0.25.1"
    if not (path / "tantivy").exists():
        subprocess.run(
            [
                sys.executable,
                "-m",
                "pip",
                "install",
                "-q",
                "--only-binary=:all:",
                "--target",
                str(path),
                "tantivy==0.25.1",
            ],
            check=True,
        )
    return path


def _fastembed_dir():
    path = Path(tempfile.gettempdir()) / "session-recall-test-fastembed-0.7.4"
    if not (path / "fastembed").exists():
        subprocess.run(
            [
                sys.executable,
                "-m",
                "pip",
                "install",
                "-q",
                "--only-binary=:all:",
                "--target",
                str(path),
                "fastembed==0.7.4",
            ],
            check=True,
        )
    return path


def model_cache():
    """The data folder of the shared test cache of the embedding model (its `models` folder holds it), filled once
    per machine by the plugin's own downloader and checked by sha256; no test downloads it again."""
    data = Path(tempfile.gettempdir()) / "session-recall-test-model"
    done = data / "downloaded"
    if not done.exists():
        from session_recall.vector import model

        old = os.environ.get("SESSION_RECALL_DATA")
        os.environ["SESSION_RECALL_DATA"] = str(data)
        try:
            model.download(out=lambda line: None)
        finally:
            os.environ.pop("SESSION_RECALL_DATA") if old is None else os.environ.update(SESSION_RECALL_DATA=old)
        done.write_text("ok")
    return data


def use_fastembed():
    """Lets this process import `session_recall` modules that need numpy, tokenizers or fastembed."""
    sys.path.insert(0, str(_fastembed_dir()))


def use_tantivy():
    """Lets this process import `session_recall` modules that need tantivy."""
    sys.path.insert(0, str(_tantivy_dir()))
