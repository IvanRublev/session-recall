"""Summaries: which sessions wait for Haiku, the calls that summarize them, and the writes of the results."""

import logging
import os
import time

from ..core import config, haiku, ledger
from ..core.paths import data_dir
from ..index import indexer, mirror, summaries


class SummaryMixin:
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
            with self.busy():
                try:
                    if self.summarize(sid, ended) and self.stopped.get(sid) == ended:
                        del self.stopped[sid]  # a Stop that came during the call stays queued
                except haiku.HaikuError as error:
                    if error.kind not in ("limit", "login", "missing"):
                        raise
                    haiku.pause(error.kind, error.until or time.time() + float(config.get("haiku_retry_minutes")) * 60)
                    return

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
                with self.busy():
                    try:
                        self.call_summaries(sid)
                    except haiku.HaikuError as error:
                        if error.kind not in ("limit", "login", "missing"):
                            raise
                        haiku.pause(
                            error.kind, error.until or time.time() + float(config.get("haiku_retry_minutes")) * 60
                        )
                        return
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

    def summarizer(self):
        self.collect_stopped()
        while True:
            try:
                self.summarize_wanted()
                self.summarize_due()
            except Exception:
                logging.exception("summarizing failed")
            if self.stop.wait(max(0.2, min(10.0, float(config.get("summary_wait_minutes")) * 15))):
                return
