"""Content-addressed files of the model cache: sha256 checks, a resumable range download of one file, and its link into a snapshot."""

import hashlib
import http.client
import os
import shutil
import time
import urllib.error
import urllib.request

from ...core.progress import bar, left

CHUNK = 1 << 16
ATTEMPTS = 6


class ModelError(Exception):
    pass


def sha256(path):
    digest = hashlib.sha256()
    with open(str(path), "rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def in_place(blob, entry):
    """True when `blob` holds the file; a blob damaged since an earlier run is deleted."""
    if not blob.exists():
        return False
    if blob.stat().st_size == entry["size"] and sha256(blob) == entry["sha256"]:
        return True
    blob.unlink()
    return False


def link(blob, link):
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


class Progress:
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


def download_blob(url, entry, blobs, progress):
    """Brings `entry` into `blobs` from `url`, resuming a cut download up to `ATTEMPTS` times and rejecting a wrong sha256."""
    partial = blobs / (entry["sha256"] + ".incomplete")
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
    found = sha256(partial)
    if found != entry["sha256"]:
        partial.unlink()
        raise ModelError(
            "sha256 of %s is %s, expected %s; the file was rejected" % (entry["path"], found, entry["sha256"])
        )
    os.replace(str(partial), str(blobs / entry["sha256"]))
