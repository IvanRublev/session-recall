"""The embedding model: pinned files downloaded with HTTP range requests into a Hugging Face cache layout (design section 8, Setup)."""

import hashlib
import http.client
import json
import os
import shutil
import time
import urllib.error
import urllib.request
from pathlib import Path

from ..core.paths import data_dir
from ..core.progress import bar, left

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
CHUNK = 1 << 16
ATTEMPTS = 6


class ModelError(Exception):
    pass


def cache_dir():
    """The folder fastembed gets as `cache_dir`, with `local_files_only=True`."""
    return data_dir() / "models"


def repo_dir():
    return cache_dir() / ("models--" + REPO.replace("/", "--"))


def _manifest():
    """The pinned files; `SESSION_RECALL_MODEL_MANIFEST` names a JSON list that replaces them (tests serve small files)."""
    override = os.environ.get("SESSION_RECALL_MODEL_MANIFEST")
    return json.loads(Path(override).read_text(encoding="utf-8")) if override else FILES


def _sha256(path):
    digest = hashlib.sha256()
    with open(str(path), "rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def _in_place(blob, entry):
    """True when `blob` holds the file; a blob damaged since an earlier run is deleted."""
    if not blob.exists():
        return False
    if blob.stat().st_size == entry["size"] and _sha256(blob) == entry["sha256"]:
        return True
    blob.unlink()
    return False


def _link(blob, link):
    link.parent.mkdir(parents=True, exist_ok=True)
    tmp = link.with_name(link.name + ".tmp")
    try:
        tmp.unlink()
    except FileNotFoundError:
        pass
    try:
        os.symlink(os.path.relpath(str(blob), str(link.parent)), str(tmp))
    except OSError:  # Windows without the symlink privilege: a copy serves the same
        shutil.copyfile(str(blob), str(tmp))
    os.replace(str(tmp), str(link))


class _Progress:
    """Prints one line each time the download passes another 5%."""

    def __init__(self, total, out, done):
        self.total, self.out, self.done = total, out, done
        self.start = time.monotonic()
        self.started_at = done
        self.shown = int(done * 20 / total) if total else 20

    def add(self, count):
        self.done += count
        step = int(self.done * 20 / self.total)
        elapsed = max(time.monotonic() - self.start, 1e-6)
        speed = (self.done - self.started_at) / elapsed
        remaining = (self.total - self.done) / speed if speed else 0
        while self.shown < step:
            self.shown += 1
            self.out(
                "%s %d%% · %d/%d MB · completes in about %s"
                % (
                    bar(self.shown / 20),
                    self.shown * 5,
                    round(self.done / 1e6),
                    round(self.total / 1e6),
                    left(remaining),
                )
            )


def _fetch(url, partial, size, progress):
    """Appends the rest of `url` to `partial`, resuming with a range request; True when the file reached `size`."""
    have = partial.stat().st_size if partial.exists() else 0
    request = urllib.request.Request(url, headers={"User-Agent": "session-recall"})
    if have:
        request.add_header("Range", "bytes=%d-" % have)
    try:
        response = urllib.request.urlopen(request, timeout=60)
    except urllib.error.HTTPError as e:
        if e.code == 416:  # the partial file is already as long as the server's file
            return have >= size
        raise
    with response:
        if have and response.status != 206:  # the server ignored the range: start over
            progress.done -= have
            have = 0
        with open(str(partial), "ab" if have else "wb") as handle:
            for block in iter(lambda: response.read(CHUNK), b""):
                handle.write(block)
                progress.add(len(block))
    return partial.stat().st_size >= size


def _download_one(base_url, entry, blobs, progress):
    partial = blobs / (entry["sha256"] + ".incomplete")
    url = "%s/%s/resolve/%s/%s" % (base_url, REPO, REVISION, entry["path"])
    last = None
    for attempt in range(ATTEMPTS):
        try:
            if _fetch(url, partial, entry["size"], progress):
                break
        except (OSError, http.client.HTTPException) as e:  # a cut connection: the next attempt resumes
            last = e
            time.sleep(min(2**attempt, 10) * float(os.environ.get("SESSION_RECALL_RETRY_PAUSE", "0.5")))
    else:
        raise ModelError("download of %s failed after %d attempts: %s" % (entry["path"], ATTEMPTS, last))
    found = _sha256(partial)
    if found != entry["sha256"]:
        partial.unlink()
        raise ModelError(
            "sha256 of %s is %s, expected %s; the file was rejected" % (entry["path"], found, entry["sha256"])
        )
    os.replace(str(partial), str(blobs / entry["sha256"]))


def download(out=print, base_url=None, files=None):
    """Downloads every file not yet in place; prints the plan, progress every 5% and each sha256 result."""
    base_url = (base_url or os.environ.get("SESSION_RECALL_MODEL_BASE") or HOST).rstrip("/")
    files = files or _manifest()
    blobs = repo_dir() / "blobs"
    snapshot = repo_dir() / "snapshots" / REVISION
    pending = [f for f in files if not _in_place(blobs / f["sha256"], f)]
    total = sum(f["size"] for f in files)
    out("Model source: %s/%s, revision %s" % (base_url, REPO, REVISION))
    out("  files: %s" % ", ".join(f["path"] for f in files))
    out("  size: %.0f MB in %d files (%d bytes)" % (total / 1e6, len(files), total))
    out("  destination: %s" % cache_dir())
    blobs.mkdir(parents=True, exist_ok=True)
    partials = [blobs / (f["sha256"] + ".incomplete") for f in pending]
    progress = _Progress(sum(f["size"] for f in pending), out, sum(p.stat().st_size for p in partials if p.exists()))
    for entry in files:
        if entry in pending:
            _download_one(base_url, entry, blobs, progress)
            verdict = "sha256 ok"
        else:
            verdict = "already in place, sha256 ok"
        _link(blobs / entry["sha256"], snapshot / entry["path"])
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
