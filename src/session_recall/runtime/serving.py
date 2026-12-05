"""The daemon's socket: opening the listener and answering one connection with a request's reply and its progress parts."""

import hmac
import json
import logging
import os
import socket

from ..core.paths import data_dir
from . import ipc


def write_private(path, text):
    tmp = path.with_name(path.name + ".tmp")
    handle = os.fdopen(os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w")
    with handle:
        handle.write(text)
    os.replace(str(tmp), str(path))


def identity(path):
    stat = path.stat()
    return stat.st_dev, stat.st_ino


class ServingMixin:
    def listen(self):
        root = data_dir()
        if ipc.use_tcp():
            listener = socket.socket()
            listener.bind(("127.0.0.1", 0))
            self.token = os.urandom(32).hex()
            write_private(root / "daemon.json", json.dumps({"port": listener.getsockname()[1], "token": self.token}))
            self.files = {root / "daemon.json": identity(root / "daemon.json")}
        else:
            path = ipc.socket_path()
            if path is None:
                raise SystemExit("session-recall: no private folder for the socket (not owned by you or not mode 0700)")
            try:
                path.unlink()  # a socket file left by a killed daemon; the lock says nobody serves it
            except FileNotFoundError:
                pass
            listener = socket.socket(socket.AF_UNIX)
            old = os.umask(0o177)
            try:
                listener.bind(str(path))
            finally:
                os.umask(old)
            os.chmod(str(path), 0o600)
            self.files = {path: identity(path)}
        listener.listen(16)
        listener.settimeout(0.2)
        return listener

    def serve(self, conn):
        with conn:
            conn.settimeout(10)
            try:
                request = json.loads(conn.makefile("rb").readline(1 << 20))
            except (OSError, ValueError):
                return
            if not isinstance(request, dict):
                return
            if self.token is not None and not hmac.compare_digest(str(request.get("token")), self.token):
                return
            conn.settimeout(None)
            try:
                reply = self.handle(
                    request, lambda part: conn.sendall((json.dumps(dict(part, more=True)) + "\n").encode("utf-8"))
                )
            except ConnectionError:
                return  # the client went away: a search in progress stops, its Haiku process ends with it
            except Exception:
                logging.exception("request failed")
                reply = {"error": "session-recall: request failed; see plugin.log in the data folder."}
            try:
                conn.sendall((json.dumps(reply) + "\n").encode("utf-8"))
            except OSError:
                pass
