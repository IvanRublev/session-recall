"""A local server for the pinned model repo and the base class of the model download tests."""

import hashlib
import http.server
import os
import tempfile
import threading
import unittest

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
