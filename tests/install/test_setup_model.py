"""Setup, step 2: the pinned model download with range requests, resume, checksums and progress."""

import hashlib
import http.server
import os
import re
import sys
import tempfile
import threading
import types
import unittest
from unittest import mock

from harness import REPO  # noqa: F401  (puts src on sys.path)

from session_recall.vector import model

PREFIX = "/%s/resolve/%s/" % (model.REPO, model.REVISION)


class Server:
    """Serves {path: bytes} under the pinned repo URL with range support; records every request."""

    def __init__(self, files):
        self.files, self.requests, self.cut_once, self.ignore_range, self.on_request = files, [], set(), False, None
        outer = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                name = self.path[len(PREFIX) :]
                body = outer.files[name]
                start = 0
                header = self.headers.get("Range")
                outer.requests.append((name, header))
                if outer.on_request:
                    outer.on_request()
                if header and not outer.ignore_range:
                    start = int(header.split("=")[1].rstrip("-"))
                    if start >= len(body):
                        self.send_response(416)
                        self.end_headers()
                        return
                    self.send_response(206)
                    self.send_header("Content-Range", "bytes %d-%d/%d" % (start, len(body) - 1, len(body)))
                else:
                    self.send_response(200)
                self.send_header("Content-Length", str(len(body) - start))
                self.end_headers()
                if name in outer.cut_once:
                    outer.cut_once.discard(name)
                    self.wfile.write(body[start : start + (len(body) - start) // 2])
                    self.wfile.flush()
                    self.connection.close()
                    return
                self.wfile.write(body[start:])

        self.httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = "http://127.0.0.1:%d" % self.httpd.server_address[1]
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()


def manifest(contents):
    return [
        {"path": path, "size": len(body), "sha256": hashlib.sha256(body).hexdigest()} for path, body in contents.items()
    ]


CONTENTS = {"onnx/model.onnx": bytes(range(256)) * 4000, "tokenizer.json": b"{}" * 300, "config.json": b'{"a": 1}'}


class ModelCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="session-recall-model-")
        self.addCleanup(tmp.cleanup)
        os.environ["SESSION_RECALL_DATA"] = tmp.name
        self.addCleanup(os.environ.pop, "SESSION_RECALL_DATA")
        os.environ["SESSION_RECALL_RETRY_PAUSE"] = "0"
        self.addCleanup(os.environ.pop, "SESSION_RECALL_RETRY_PAUSE")
        self.server = Server(dict(CONTENTS))
        self.addCleanup(self.server.close)
        self.files = manifest(CONTENTS)
        self.lines = []

    def download(self):
        return model.download(out=self.lines.append, base_url=self.server.url, files=self.files)

    def blob(self, name):
        return model.repo_dir() / "blobs" / next(f["sha256"] for f in self.files if f["path"] == name)


class PinnedTest(unittest.TestCase):
    def test_the_five_files_and_their_pins_come_from_the_design(self):
        self.assertEqual(model.REVISION, "e9b6763023c676ca8431644204f50c2b100d9aab")
        self.assertEqual(
            {f["path"]: f["sha256"] for f in model.FILES},
            {
                "onnx/model.onnx": "147d5aa88c2101237358e17796cf3a227cead1ec304ec34b465bb08e9d952965",
                "tokenizer.json": "d241a60d5e8f04cc1b2b3e9ef7a4921b27bf526d9f6050ab90f9267a1f9e5c66",
                "tokenizer_config.json": "d7e0000bcc80134debd2222220427e6bf5fa20a669f40a0d0d1409cc18e0a9bc",
                "special_tokens_map.json": "5d5b662e421ea9fac075174bb0688ee0d9431699900b90662acd44b2a350503a",
                "config.json": "9ab00bd92cee80a569f708140b7b6c1661a65891ff3765b1519e181ba2f2c92b",
            },
        )
        self.assertEqual(sum(f["size"] for f in model.FILES), 548026095)


class LoadTest(ModelCase):
    def test_fastembed_loads_the_model_from_the_cache_folder_without_downloading(self):
        calls = []

        class TextEmbedding:
            def __init__(self, **kwargs):
                calls.append(kwargs)

        fake = types.ModuleType("fastembed")
        fake.TextEmbedding = TextEmbedding
        with mock.patch.dict(sys.modules, {"fastembed": fake}):
            model.load()
        self.assertEqual(
            calls, [{"model_name": model.REPO, "cache_dir": str(model.cache_dir()), "local_files_only": True}]
        )


class DownloadTest(ModelCase):
    def test_files_land_in_the_hugging_face_cache_layout(self):
        snapshot = self.download()
        self.assertEqual(snapshot, model.repo_dir() / "snapshots" / model.REVISION)
        self.assertEqual((model.repo_dir() / "refs" / "main").read_text(), model.REVISION)
        for name, body in CONTENTS.items():
            self.assertEqual((snapshot / name).read_bytes(), body)
            self.assertEqual(self.blob(name).read_bytes(), body)
        self.assertEqual(list((model.repo_dir() / "blobs").glob("*.incomplete")), [])

    def test_it_prints_source_files_size_and_destination_before_the_first_request(self):
        before = []
        self.server.on_request = lambda: before.append(list(self.lines))
        self.download()
        text = "\n".join(before[0])
        for want in (
            model.REPO,
            model.REVISION,
            "onnx/model.onnx",
            "tokenizer.json",
            "config.json",
            "%.0f MB" % (sum(len(b) for b in CONTENTS.values()) / 1e6),
            str(model.cache_dir()),
        ):
            self.assertIn(want, text)

    def test_progress_every_5_percent_and_the_checksum_result_per_file(self):
        self.download()
        progress = [line for line in self.lines if "%" in line]
        self.assertEqual([int(re.search(r" (\d+)% · ", line).group(1)) for line in progress], list(range(5, 101, 5)))
        self.assertRegex(progress[0], r"^━*╸─* 5% · \d+/\d+ MB · completes in about \d+[ms]")
        self.assertRegex(progress[-1], r"^━{29}╸ 100% · (\d+)/\1 MB · completes in about 0s$")
        for name in CONTENTS:
            final = model.repo_dir() / "snapshots" / model.REVISION / name
            self.assertTrue(any("sha256 ok" in line and str(final) in line for line in self.lines), name)

    def test_a_cut_connection_resumes_with_a_range_request(self):
        self.server.cut_once.add("onnx/model.onnx")
        self.download()
        requests = [r for r in self.server.requests if r[0] == "onnx/model.onnx"]
        self.assertEqual(len(requests), 2)
        self.assertIsNone(requests[0][1])
        self.assertRegex(requests[1][1], r"^bytes=\d+-$")
        self.assertEqual(self.blob("onnx/model.onnx").read_bytes(), CONTENTS["onnx/model.onnx"])

    def test_a_partial_file_from_an_earlier_run_resumes(self):
        body = CONTENTS["onnx/model.onnx"]
        blobs = model.repo_dir() / "blobs"
        blobs.mkdir(parents=True)
        (blobs / (self.files[0]["sha256"] + ".incomplete")).write_bytes(body[:300000])
        self.download()
        self.assertEqual(self.server.requests[0], ("onnx/model.onnx", "bytes=300000-"))
        self.assertEqual(self.blob("onnx/model.onnx").read_bytes(), body)
        self.assertEqual(
            [int(re.search(r" (\d+)% · ", line).group(1)) for line in self.lines if "% · " in line][-1], 100
        )

    def test_a_server_that_ignores_the_range_starts_the_file_over(self):
        self.server.ignore_range = True
        blobs = model.repo_dir() / "blobs"
        blobs.mkdir(parents=True)
        (blobs / (self.files[0]["sha256"] + ".incomplete")).write_bytes(CONTENTS["onnx/model.onnx"][:1000])
        self.download()
        self.assertEqual(self.blob("onnx/model.onnx").read_bytes(), CONTENTS["onnx/model.onnx"])

    def test_a_blob_damaged_since_the_last_run_is_downloaded_again(self):
        self.download()
        self.blob("tokenizer.json").write_bytes(b"x" * len(CONTENTS["tokenizer.json"]))
        self.lines.clear()
        self.download()
        self.assertEqual(self.blob("tokenizer.json").read_bytes(), CONTENTS["tokenizer.json"])
        self.assertEqual([r[0] for r in self.server.requests].count("tokenizer.json"), 2)

    def test_a_rerun_downloads_nothing(self):
        self.download()
        count = len(self.server.requests)
        self.lines.clear()
        self.download()
        self.assertEqual(len(self.server.requests), count)
        self.assertTrue(any("already in place" in line for line in self.lines))

    def test_a_corrupted_small_file_is_rejected_and_never_moved_into_place(self):
        self.server.files["config.json"] = b'{"a": 2}'
        with self.assertRaises(model.ModelError) as caught:
            self.download()
        self.assertIn("config.json", str(caught.exception))
        self.assertIn("sha256", str(caught.exception))
        self.assertFalse(self.blob("config.json").exists())
        self.assertFalse((model.repo_dir() / "snapshots" / model.REVISION / "config.json").exists())
        self.assertEqual(list((model.repo_dir() / "blobs").glob("*.incomplete")), [])
        self.assertFalse((model.repo_dir() / "refs" / "main").exists())

    def test_a_wrong_checksum_on_the_large_file_is_rejected_too(self):
        self.server.files["onnx/model.onnx"] = CONTENTS["onnx/model.onnx"][::-1]
        with self.assertRaises(model.ModelError):
            self.download()
        self.assertFalse(self.blob("onnx/model.onnx").exists())

    def test_an_unreachable_server_fails_after_retries(self):
        self.server.close()
        with self.assertRaises(model.ModelError):
            self.download()


if __name__ == "__main__":
    unittest.main()
