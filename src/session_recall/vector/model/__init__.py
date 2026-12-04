"""The embedding model: pinned files downloaded with HTTP range requests into a Hugging Face cache layout (design section 8, Setup)."""

import hashlib
import json
import os
from pathlib import Path

from ...core.paths import data_dir
from .blobs import ModelError, Progress, download_blob, in_place, link  # noqa: F401  (`model.ModelError` is raised from here)
from .blobs import sha256 as _sha256  # noqa: F401  (the install-reachability workflow calls `model._sha256`)

REPO = "nomic-ai/nomic-embed-text-v1.5"
REVISION = "e9b6763023c676ca8431644204f50c2b100d9aab"
HOST = "https://huggingface.co"
FILES = [
    {
        "path": "onnx/model.onnx",
        "size": 547310275,
        "sha256": "147d5aa88c2101237358e17796cf3a227cead1ec304ec34b465bb08e9d952965",
    },
    {
        "path": "tokenizer.json",
        "size": 711396,
        "sha256": "d241a60d5e8f04cc1b2b3e9ef7a4921b27bf526d9f6050ab90f9267a1f9e5c66",
    },
    {
        "path": "tokenizer_config.json",
        "size": 1191,
        "sha256": "d7e0000bcc80134debd2222220427e6bf5fa20a669f40a0d0d1409cc18e0a9bc",
    },
    {
        "path": "special_tokens_map.json",
        "size": 695,
        "sha256": "5d5b662e421ea9fac075174bb0688ee0d9431699900b90662acd44b2a350503a",
    },
    {"path": "config.json", "size": 2538, "sha256": "9ab00bd92cee80a569f708140b7b6c1661a65891ff3765b1519e181ba2f2c92b"},
]


def cache_dir():
    """The folder fastembed gets as `cache_dir`, with `local_files_only=True`."""
    return data_dir() / "models"


def repo_dir():
    return cache_dir() / ("models--" + REPO.replace("/", "--"))


def _manifest():
    """The pinned files; `SESSION_RECALL_MODEL_MANIFEST` names a JSON list that replaces them (tests serve small files)."""
    override = os.environ.get("SESSION_RECALL_MODEL_MANIFEST")
    return json.loads(Path(override).read_text(encoding="utf-8")) if override else FILES


def download(out=print, base_url=None, files=None):
    """Downloads every file not yet in place; prints the plan, progress every 5% and each sha256 result."""
    base_url = (base_url or os.environ.get("SESSION_RECALL_MODEL_BASE") or HOST).rstrip("/")
    files = files or _manifest()
    blobs = repo_dir() / "blobs"
    snapshot = repo_dir() / "snapshots" / REVISION
    pending = [f for f in files if not in_place(blobs / f["sha256"], f)]
    total = sum(f["size"] for f in files)
    out("Model source: %s/%s, revision %s" % (base_url, REPO, REVISION))
    out("  files: %s" % ", ".join(f["path"] for f in files))
    out("  size: %.0f MB in %d files (%d bytes)" % (total / 1e6, len(files), total))
    out("  destination: %s" % cache_dir())
    blobs.mkdir(parents=True, exist_ok=True)
    partials = [blobs / (f["sha256"] + ".incomplete") for f in pending]
    progress = Progress(sum(f["size"] for f in pending), out, sum(p.stat().st_size for p in partials if p.exists()))
    for entry in files:
        if entry in pending:
            download_blob("%s/%s/resolve/%s/%s" % (base_url, REPO, REVISION, entry["path"]), entry, blobs, progress)
            verdict = "sha256 ok"
        else:
            verdict = "already in place, sha256 ok"
        link(blobs / entry["sha256"], snapshot / entry["path"])
        out("  %s %s -> %s" % (verdict, entry["sha256"], snapshot / entry["path"]))
    (repo_dir() / "refs").mkdir(parents=True, exist_ok=True)
    (repo_dir() / "refs" / "main").write_text(REVISION)
    return snapshot


class _Hashed:
    """Test stand-in for the model: a fixed pseudo-random 768-dim vector per text."""

    def embed(self, texts):
        import numpy

        for text in texts:
            seed = int.from_bytes(hashlib.sha256(text.encode("utf-8")).digest()[:4], "big")
            yield numpy.random.RandomState(seed).standard_normal(768).astype("float32")


def load(threads=None):
    """The fastembed model, read from `cache_dir()` only: it never downloads anything itself."""
    if os.environ.get("SESSION_RECALL_TEST_FAKE_EMBED") == "1":
        return _Hashed()
    from fastembed import TextEmbedding

    return TextEmbedding(
        model_name=REPO, cache_dir=str(cache_dir()), local_files_only=True, **({"threads": threads} if threads else {})
    )
