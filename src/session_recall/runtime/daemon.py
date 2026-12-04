"""The per-user daemon: the only writer of the data folder, serving search and index requests (design section 8)."""

import hmac
import json
import os
import re
import shutil
import signal
import socket
import sys
import threading
import time
import traceback
from collections import Counter

from ..vector import chunker, embedder, model, vectors
from ..core import config, haiku, ledger
from ..index import indexer, keyword, mirror, summaries
from ..recall import interactive, search
from . import ipc, recall_log, workers
from ..core.paths import data_dir, interactive_marker, projects_dir

LOCK_WAIT = 10
GROUP = 16  # sessions per keyword commit of a pass over many sessions (design section 3, step 7)


def _lock(handle):
    """Takes `handle`'s exclusive lock without waiting; OSError when another process holds it."""
    if sys.platform == "win32":
        import msvcrt

        msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
    else:
        import fcntl

        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)


def acquire_lock():
    """The open lock file, held until the process ends; None when a daemon of this version already runs.

    A daemon of another version is on its way out (a hook told it to exit), so wait for its lock.
    """
    data_dir().mkdir(parents=True, exist_ok=True)
    handle = open(str(data_dir() / "daemon.lock"), "a+")
    deadline = time.time() + LOCK_WAIT
    while True:
        try:
            _lock(handle)
            return handle
        except OSError:
            if time.time() > deadline or ipc._running_version() == ipc.version():
                handle.close()
                return None
            time.sleep(0.1)


def recover():
    """Clears what a killed daemon left behind (design section 8, Storage)."""
    root = data_dir()
    for running in (root / "pending").glob("*.running"):
        running.unlink()
    for folder in (root / "sessions").glob("*"):
        if folder.is_dir() and not (folder / "meta.json").exists():
            shutil.rmtree(str(folder))
    sessions = indexer._read_json(root / "sessions.json", None)
    if not isinstance(sessions, dict):
        return  # absent or unreadable index of sessions: pruning against it would wipe every index
    keyword.keep_only(set(sessions.values()))
    vectors.prune(root, {int(i) for i in sessions})
    for sid in set(indexer.read_wanted(root)) - set(sessions.values()):
        indexer.clear_wanted(root, sid)


def _write_private(path, text):
    tmp = path.with_name(path.name + ".tmp")
    handle = os.fdopen(os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w")
    with handle:
        handle.write(text)
    os.replace(str(tmp), str(path))


class Daemon:
    def __init__(self):
        self.stop = threading.Event()
        self.writing = threading.Lock()
        self.count = threading.Lock()
        self.pending = 0
        self.last_query = time.monotonic()
        self.idle_seconds = float(config.get("daemon_idle_minutes")) * 60
        self.token = None
        self.threads = []
        self.pool = embedder.Pool(self.store)
        self.query_model = None
        self.loading = threading.Lock()
        self.recalling = threading.Lock()
        self.searches = {}  # conversation id -> its running interactive search
        self.last_prompt = {}  # conversation id -> prompt id of its latest search
        self.stopped = {}  # session id -> when its last turn ended (epoch), for the sessions waiting for a summary

    def listen(self):
        root = data_dir()
        if ipc.use_tcp():
            listener = socket.socket()
            listener.bind(("127.0.0.1", 0))
            self.token = os.urandom(32).hex()
            _write_private(root / "daemon.json", json.dumps({"port": listener.getsockname()[1], "token": self.token}))
            self.files = [root / "daemon.json"]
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
            self.files = [path]
        listener.listen(16)
        listener.settimeout(0.2)
        return listener

    def idle(self):
        return self.pending == 0 and not self.pool.busy() and time.monotonic() - self.last_query > self.idle_seconds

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
                traceback.print_exc()
                reply = {"error": "session-recall: request failed; see plugin.log in the data folder."}
            try:
                conn.sendall((json.dumps(reply) + "\n").encode("utf-8"))
            except OSError:
                pass

    def handle(self, request, send=None):
        op = request.get("op")
        if op == "version":
            return {"version": ipc.version(), "pid": os.getpid()}
        if op == "exit":
            self.stop.set()
            return {"ok": True}
        self.last_query = time.monotonic()
        try:
            if op == "search":
                output = search.run(request["query"], request.get("sid"), self.embed_query, send, self.want)
                recall_log.recall("explicit", "explicit", output)
                return {"output": output}
            if op == "index":
                return self.index(request.get("target"), request.get("mode"), send if request.get("progress") else None)
            if op == "stop":
                return self.stop_hook(request["sid"])
            if op == "recall":
                return self.recall(request["sid"], request["prompt"], request.get("prompt_id"))
            if op == "status":
                return {"output": self.status()}
            return {"error": "session-recall: unknown request %r" % op}
        finally:
            self.last_query = time.monotonic()

    def index(self, target, mode=None, send=None):
        """`mode` is "full" (one worker per logical CPU) or, when None, the 30% cap. A single session always runs capped.
        `send` gets one part per session finished (progress of setup and of `index`)."""
        with self.count:
            self.pending += 1
        try:
            if target is None or indexer.period_bounds(target):
                return {"output": self.index_range(target, mode == "full", send), "code": 0}
            try:
                with workers.Pool(1, low=True) as pool:
                    status = self.index_low(target, pool, pool.duty(), front=False)
                return {"output": "%s %s" % (target, status), "code": 0}
            except indexer.SessionNotFound:
                return {"output": "session-recall: no session %s under the projects folder." % target, "code": 1}
        finally:
            with self.count:
                self.pending -= 1

    def index_low(self, sid, pool, duty, front, path=None):
        """Indexes one session at the 30% cap: a low-priority worker parses it, the commit takes the writing lock and queues
        the embedding, then `duty` sleeps as long as the cap needs. Returns the status line. `path` is the session's JSONL
        when the caller already found it."""
        prepared = "unchanged" if indexer.unchanged(sid, path) else pool.prepare(sid, path=path)
        with self.writing:
            line = indexer.index_session(sid, prepared=prepared)
            self.queue(sid, front=front, path=path)
            self.record_skips([(sid, line)])
        duty.pause()
        return line

    def record_skips(self, results):
        """Updates the skip file with `results`, [(sid, status line or exception)], after their `meta.json` writes: a session
        skipped as noninformative that has no `meta.json` is recorded; a session with any other status line leaves the record.
        An exception (a JSONL deleted during the pass) changes nothing. The caller holds the writing lock."""
        root = data_dir()
        skipped = indexer.read_skipped(root)
        found = dict(skipped)
        for sid, status in results:
            if not isinstance(status, str):
                continue
            if status in indexer.NONINFORMATIVE and not (root / "sessions" / sid / "meta.json").exists():
                stamp = getattr(status, "stamp", None)
                found[sid] = [*stamp, str(status)] if stamp else found.get(sid)
            else:
                found.pop(sid, None)
        if found != skipped:
            indexer._write(root / "skipped.json", json.dumps(found, sort_keys=True))

    def index_range(self, period, full, send):
        """Indexes the sessions last written in `period` (all when None), newest first, and returns the summary line.

        Workers parse them in any order and the commits follow the newest-first order, in groups of at most `GROUP` with
        one keyword commit each, so a stop leaves no gap behind the date `send` reports and the index equals the serial
        one. `full` runs one worker per logical CPU; otherwise one low-priority worker runs under the 30% cap, the
        commits included.
        """
        scanned = indexer.scan(period)
        found = [(mtime, path.stem) for mtime, path in scanned]
        counts, number, group = Counter(), 0, []

        def commit():
            nonlocal number
            with self.writing:
                results = indexer.index_group(group)
                self.record_skips(results)
            for sid, result in results:
                number += 1
                error = None
                if isinstance(result, (OSError, indexer.SessionNotFound)):
                    status = "skipped"
                elif isinstance(result, Exception):
                    traceback.print_exception(result)
                    status, error = "failed", str(result)
                else:
                    status = result.split(":")[0]
                counts[status] += 1
                if send:
                    send(
                        {
                            "done": number,
                            "total": len(found),
                            "mtime": found[number - 1][0],
                            "sid": sid,
                            "status": status,
                            "error": error,
                        }
                    )
            group.clear()
            if duty:
                duty.pause()

        with workers.Pool(workers.count(len(found)) if full else 1, low=not full) as pool:
            duty = None if full else pool.duty()
            for sid, result in pool.ordered([sid for _, sid in found], {path.stem: path for _, path in scanned}):
                group.append((sid, result))
                if len(group) >= GROUP or not pool.ready():
                    commit()
                if self.stop.is_set():  # an `exit` request: the group is committed, the rest waits for the next pass
                    break
            if group:
                commit()
        line = "indexed %d, unchanged %d, skipped %d" % (counts["indexed"], counts["unchanged"], counts["skipped"])
        return line + (", failed %d" % counts["failed"] if counts["failed"] else "")

    def stop_hook(self, sid):
        """The Stop hook's request: index the session's new messages, then queue their embedding ahead of the rest."""
        with self.count:
            self.pending += 1
        try:
            try:
                with workers.Pool(1, low=True) as pool:
                    self.index_low(sid, pool, pool.duty(), front=True)
                self.stopped[sid] = time.time()
            except indexer.SessionNotFound:
                return {"ok": False}
        finally:
            with self.count:
                self.pending -= 1
        return {"ok": True}

    def recall(self, sid, prompt, prompt_id):
        """The UserPromptSubmit hook's request: starts the prompt's interactive search in the background and returns at
        once. A search of the conversation still running is killed and its result dropped."""
        if not re.fullmatch(r"[\w-]+", sid) or interactive_marker().exists():
            return {"ok": False}
        with self.recalling:
            if prompt_id and self.last_prompt.get(sid) == prompt_id:
                return {"ok": True}  # the same prompt again
            self.last_prompt[sid] = prompt_id
            try:
                (data_dir() / "pending" / (sid + ".json")).unlink()  # a result one typed prompt old is dropped
            except FileNotFoundError:
                pass
            if sid in self.searches:
                self.searches[sid].stop()
            mine = self.searches[sid] = interactive.Search(sid, prompt, self.embed_query, self.want)
            (data_dir() / "pending").mkdir(parents=True, exist_ok=True)
            (data_dir() / "pending" / (sid + ".running")).write_text("")
        threading.Thread(target=self.recall_run, args=(mine,), daemon=True).start()
        return {"ok": True}

    def recall_run(self, mine):
        with self.count:
            self.pending += 1
        try:
            self.recall_done(mine, mine.run())
        finally:
            with self.count:
                self.pending -= 1

    def recall_done(self, mine, result):
        """Writes `result` as the conversation's pending file and lists its sessions as injected, then removes `.running`;
        a search a newer prompt replaced writes and removes nothing."""
        folder = data_dir() / "pending"
        with self.recalling:
            if self.searches.get(mine.sid) is not mine:
                return
            del self.searches[mine.sid]
            try:
                if result and not interactive_marker().exists():  # switched off while the search ran
                    with open(str(folder / (mine.sid + ".injected")), "a", encoding="utf-8") as handle:
                        handle.write("".join(sid + "\n" for sid in result["sessions"]))
                    _write_private(folder / (mine.sid + ".json"), json.dumps(result))
            finally:
                try:
                    (folder / (mine.sid + ".running")).unlink()
                except FileNotFoundError:
                    pass

    def queue(self, sid, front, path=None):
        """`schedule`, except that a failure (no model yet, unreadable session) is logged and never fails the request."""
        try:
            self.schedule(sid, front, path=path)
        except indexer.SessionNotFound:
            raise
        except Exception:
            traceback.print_exc()

    def schedule(self, sid, front, wanted=False, path=None):
        """Queues the embedding of every message of the session that has no vector yet, once it has a typed prompt after
        setup or is in the wanted map. A wanted session's jobs go ahead of the rest, and its `vectors` entry clears
        here when nothing is left to embed. `path` is the session's JSONL when the caller already found it.
        The caller holds the writing lock."""
        root = data_dir()
        finished = indexer._read_json(root / "setup.json", {}).get("finished")
        if not wanted:
            try:
                mtime = (path or indexer.find_jsonl(sid)).stat().st_mtime
            except FileNotFoundError:  # deleted since the caller listed it
                raise indexer.SessionNotFound(sid) from None
            if not finished or mtime <= mirror.parse_time(finished).timestamp():
                return  # a typed prompt after setup needs a JSONL written after setup: the history indexing pass skips the parse
        after, messages = indexer.messages_of(sid, path)
        if not after and not wanted:
            return
        idx = indexer.session_index(root, sid)
        queued = self.pool.queued_lines(sid)
        done = vectors.lines_of(root, idx) | queued
        ids, texts = [], []
        for node_line, line, text in messages:
            if line not in done:
                for start, chunk in chunker.chunks(text):
                    ids.append((idx, node_line, line, start))
                    texts.append(chunk)
        if wanted:
            self.pool.promote(sid)
            if not texts and not queued:
                indexer.clear_wanted(root, sid, "vectors")
        self.pool.add(sid, idx, ids, texts, front, wanted)

    def want(self, sids):
        """Records the sessions a recall result points into in the wanted map, with the work each still lacks, and queues
        that work ahead of the rest."""
        root = data_dir()
        with self.writing:
            known = set(indexer._read_json(root / "sessions.json", {}).values())
            wanted = indexer.read_wanted(root)
            for sid in sorted(set(sids) & known):
                meta = indexer._read_json(root / "sessions" / sid / "meta.json", None)
                if not meta:
                    continue
                entry = wanted.get(sid, {})
                lacks = {
                    "vectors": entry.get("vectors") or not meta.get("vectors"),
                    "summaries": entry.get("summaries") or not (meta.get("summarized") or meta.get("summary_failed")),
                }
                if any(lacks.values()):
                    wanted[sid] = lacks
            indexer._write_json(root / "wanted.json", wanted)
            for sid in sorted(set(sids) & set(wanted)):
                self.queue_wanted(sid, wanted[sid])

    def queue_wanted(self, sid, entry, path=None):
        """Queues the embedding of a wanted session, `entry` its wanted-map entry; a failure is logged. `path` is the
        session's JSONL when the caller already found it. The caller holds the writing lock."""
        if entry.get("vectors"):
            try:
                self.schedule(sid, False, wanted=True, path=path)
            except indexer.SessionNotFound:
                pass  # the sweep removes the session and its entry
            except Exception:
                traceback.print_exc()

    def requeue_wanted(self):
        with self.writing:
            wanted = indexer.read_wanted(data_dir())
            paths = indexer.by_stem(indexer.list_jsonl())
            for sid in sorted(wanted):
                if sid in paths:  # a session with no JSONL is the sweep's to remove
                    self.queue_wanted(sid, wanted[sid], paths[sid])

    def store(self, job, matrix):
        """Saves what the child returned as a new segment and sets the session's `vectors` flag; the daemon is the only writer."""
        import numpy

        root = data_dir()
        with self.writing:
            if indexer._read_json(root / "sessions.json", {}).get(str(job.idx)) != job.sid:
                return  # the session was deleted meanwhile
            vectors.append(root, numpy.array(job.ids), matrix)
            meta = indexer._read_json(root / "sessions" / job.sid / "meta.json", None)
            if meta is not None and not meta.get("vectors"):
                indexer._write_json(root / "sessions" / job.sid / "meta.json", dict(meta, vectors=True))
                ledger.index(job.sid, "vectors", indexer.message_count(job.sid))
            if not self.pool.others(job):
                indexer.clear_wanted(root, job.sid, "vectors")

    def embed_query(self, text):
        """The query's vector from the model the daemon keeps loaded; None when no session has vectors or the model does not load."""
        if not vectors.exists(data_dir()):
            return None
        try:
            with self.loading:
                if self.query_model is None:
                    self.query_model = model.load()
            return embedder.query(self.query_model, text)
        except Exception:
            traceback.print_exc()
            return None

    def status(self):
        metas = [indexer._read_json(f / "meta.json", None) for f in sorted((data_dir() / "sessions").glob("*"))]
        metas = [m for m in metas if m]
        skipped = len(indexer.read_skipped(data_dir()))
        lines = [
            "sessions indexed: %d%s, with vectors: %d, summarized: %d"
            % (
                len(metas),
                " (%s noninformative skipped)" % format(skipped, ",") if skipped else "",
                sum(bool(m.get("vectors")) for m in metas),
                sum(bool(m.get("summarized")) for m in metas),
            )
        ]
        failed = sum(bool(m.get("summary_failed")) for m in metas)
        if failed:
            lines[0] += ", summary failed: %d" % failed
        if haiku.describe():
            lines.append(haiku.describe())
        lines.append("indexing: on")
        lines.append("interactive recall: " + ("off" if interactive_marker().exists() else "on"))
        return "\n".join(lines)

    def collect_stopped(self):
        """Adds the sessions that wait for a summary but have no Stop on record (a missed hook, a restarted daemon);
        their JSONL's last write stands for the end of the last turn."""
        root = data_dir()
        finished = indexer._read_json(root / "setup.json", {}).get("finished")
        if not finished:
            return
        cutoff = mirror.parse_time(finished)
        for folder in sorted((root / "sessions").glob("*")):
            try:
                if (folder / "meta.json").stat().st_mtime < cutoff.timestamp():
                    continue  # written before setup finished: its last prompt is before it too
            except OSError:
                continue
            meta = indexer._read_json(folder / "meta.json", None)
            try:
                if (
                    meta
                    and not meta.get("summary_failed")
                    and mirror.parse_time(meta["last_prompt_time"]) > cutoff
                    and any(
                        "summary" not in n for n in indexer._read_json(folder / "tree.json", {}).get("structure", [])
                    )
                ):
                    self.stopped.setdefault(folder.name, os.stat(meta["jsonl"]).st_mtime)
            except (OSError, KeyError):
                pass

    def summarize_due(self):
        """Summarizes each session whose last turn ended `summary_wait_minutes` ago and has had no typed prompt since."""
        wait = float(config.get("summary_wait_minutes")) * 60
        for sid, ended in sorted(self.stopped.items()):
            if haiku.waiting():
                return
            if time.time() - ended < wait:
                continue
            with self.count:
                self.pending += 1
            try:
                if self.summarize(sid, ended) and self.stopped.get(sid) == ended:
                    del self.stopped[sid]  # a Stop that came during the call stays queued
            except haiku.HaikuError as error:
                if error.kind not in ("limit", "login", "missing"):
                    raise
                haiku.pause(error.kind, error.until or time.time() + float(config.get("haiku_retry_minutes")) * 60)
                return
            finally:
                with self.count:
                    self.pending -= 1

    def summarize(self, sid, ended):
        """True when the session needs no more attention: summarized, failed, deleted or not eligible. False while a
        typed prompt after the last Stop has started a turn that has not ended. Raises HaikuError for a pause."""
        root = data_dir()
        with self.writing:
            try:
                self.record_skips(
                    [(sid, indexer.index_session(sid))]
                )  # a recorded session indexed here leaves the record
            except indexer.SessionNotFound:
                return True
            meta = indexer._read_json(root / "sessions" / sid / "meta.json", None)
            finished = indexer._read_json(root / "setup.json", {}).get("finished")
        if not meta or meta.get("summary_failed") or not finished:
            return True
        last = mirror.parse_time(meta["last_prompt_time"])
        if last <= mirror.parse_time(finished):
            return True
        if last.timestamp() > ended:
            return False
        self.call_summaries(sid)
        return True

    def call_summaries(self, sid):
        """Summarizes the session's nodes that lack a summary; a timed-out retry or malformed output marks the session
        failed. Raises HaikuError for a pause."""
        root = data_dir()
        try:
            summaries.summarize(sid, lambda found, whole: self.store_summaries(sid, found, whole))
            haiku.resume()
        except indexer.SessionNotFound:
            pass
        except haiku.HaikuError as error:
            if error.kind not in ("timeout", "malformed"):
                raise
            with self.writing:
                meta = indexer._read_json(root / "sessions" / sid / "meta.json", None)
                if meta is not None:
                    indexer._write_json(root / "sessions" / sid / "meta.json", dict(meta, summary_failed=True))

    def summarize_wanted(self):
        """Summarizes the wanted sessions that lack summaries, with no wait after a turn, and clears their `summaries` entry
        when the call succeeds, no node lacks a summary or the session is marked failed."""
        root = data_dir()
        for sid, entry in sorted(indexer.read_wanted(root).items()):
            if not entry.get("summaries"):
                continue
            if haiku.waiting():
                return
            meta = indexer._read_json(root / "sessions" / sid / "meta.json", None)
            tree = indexer._read_json(root / "sessions" / sid / "tree.json", {})
            if meta and not meta.get("summary_failed") and any("summary" not in n for n in tree.get("structure", [])):
                with self.count:
                    self.pending += 1
                try:
                    self.call_summaries(sid)
                except haiku.HaikuError as error:
                    if error.kind not in ("limit", "login", "missing"):
                        raise
                    haiku.pause(error.kind, error.until or time.time() + float(config.get("haiku_retry_minutes")) * 60)
                    return
                finally:
                    with self.count:
                        self.pending -= 1
            with self.writing:
                indexer.clear_wanted(root, sid, "summaries")

    def store_summaries(self, sid, found, session_summary):
        """Writes a batch's summaries into the session's `tree.json`, then sets `summarized` once every node has one."""
        folder = data_dir() / "sessions" / sid
        with self.writing:
            tree = indexer._read_json(folder / "tree.json", None)
            meta = indexer._read_json(folder / "meta.json", None)
            if not tree or not meta:
                return  # the session was deleted meanwhile
            for node in tree["structure"]:
                if node["node_id"] in found:
                    node["summary"] = found[node["node_id"]]
            indexer._write_json(folder / "tree.json", dict(tree, session_summary=session_summary))
            if all("summary" in n for n in tree["structure"]):
                indexer._write_json(folder / "meta.json", dict(meta, summarized=True))
                ledger.index(folder.name, "summarized", indexer.message_count(folder.name))

    def sweep(self):
        """Indexes the sessions whose Stop hook never ran and removes those whose JSONL is gone (design section 4, Sweep)."""
        root = data_dir()
        if not projects_dir().is_dir():
            return  # an unmounted projects folder must not delete every session
        with self.count:
            self.pending += 1
        try:
            gone = False
            with self.writing:
                paths = indexer.by_stem(indexer.list_jsonl())
                for folder in sorted((root / "sessions").glob("*")):
                    if folder.name not in paths and (folder / "meta.json").exists():
                        self.pool.drop(folder.name)
                        self.stopped.pop(folder.name, None)
                        indexer.remove_session(folder.name)
                        gone = True
                skipped = indexer.read_skipped(root)
                if skipped:
                    if set(skipped) - set(paths):
                        indexer._write(
                            root / "skipped.json",
                            json.dumps({s: v for s, v in skipped.items() if s in paths}, sort_keys=True),
                        )
            finished = indexer._read_json(root / "setup.json", {}).get("finished")
            cutoff = mirror.parse_time(finished).timestamp() if finished else None
            with workers.Pool(
                1, low=True
            ) as pool:  # parsing at low priority, the commit per session so a Stop hook is not held up
                duty = pool.duty()
                for sid, path in paths.items():
                    try:
                        if not (root / "sessions" / sid / "meta.json").exists() and (
                            cutoff is None or path.stat().st_mtime <= cutoff
                        ):
                            continue
                        self.index_low(sid, pool, duty, front=False, path=path)
                    except (OSError, indexer.SessionNotFound):
                        pass
            with self.writing:
                if gone or vectors.exists(root):
                    vectors.compact(root, config.get("max_segments"))
            self.collect_stopped()
        finally:
            with self.count:
                self.pending -= 1

    def sweeper(self):
        while not self.stop.wait(float(config.get("sweep_minutes")) * 60):
            try:
                self.sweep()
            except Exception:
                traceback.print_exc()

    def summarizer(self):
        self.collect_stopped()
        while True:
            try:
                self.summarize_wanted()
                self.summarize_due()
            except Exception:
                traceback.print_exc()
            if self.stop.wait(max(0.2, min(10.0, float(config.get("summary_wait_minutes")) * 15))):
                return

    def run(self):
        recover()
        self.requeue_wanted()
        listener = self.listen()
        signal.signal(signal.SIGTERM, lambda *_: self.stop.set())
        threading.Thread(target=self.sweeper, daemon=True).start()
        threading.Thread(target=self.summarizer, daemon=True).start()
        try:
            while not self.stop.is_set() and not self.idle():
                try:
                    conn, _ = listener.accept()
                except socket.timeout:
                    recall_log.log_delivered()
                    continue
                thread = threading.Thread(target=self.serve, args=(conn,), daemon=True)
                thread.start()
                self.threads = [t for t in self.threads if t.is_alive()] + [thread]
        finally:
            listener.close()
            for path in self.files:
                try:
                    path.unlink()
                except FileNotFoundError:
                    pass
            for (
                thread
            ) in self.threads:  # a running index ends after its current group and answers before the process ends
                thread.join()
            self.pool.close()


def main():
    lock = acquire_lock()
    if lock is None:
        return
    pid = data_dir() / "daemon.pid"
    pid.write_text(str(os.getpid()))
    Daemon().run()
    pid.unlink()


if __name__ == "__main__":
    main()
