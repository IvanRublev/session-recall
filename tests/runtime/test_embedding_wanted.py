"""The daemon requeues the wanted map when it starts and drops the sessions deleted meanwhile (ticket 09)."""

import json
import os
import threading
import unittest
from unittest import mock

import harness
import test_mirror_index as base
from test_daemon import wait_for
from test_vector_daemon import FAKE, old
from test_vector_pool import Recording
from test_wanted import SUMMARY, WantedCase, answer

harness.use_tantivy()
harness.use_fastembed()

from session_recall.index import indexer  # noqa: E402
from session_recall.runtime import daemon  # noqa: E402


class RestartTest(WantedCase):
    def setUp(self):
        super().setUp()
        (self.env.data / "config.json").write_text(json.dumps({"haiku_timeout_s": 2, "haiku_retry_minutes": 0.02}))

    def restart(self):
        self.ask("exit")
        wait_for(lambda: self.ask() is None)
        return self.start(**FAKE)

    def test_the_daemon_drops_entries_of_sessions_not_in_sessions_json_and_requeues_the_rest_so_they_get_vectors_and_summaries(
        self,
    ):
        self.fake.can(answer(1, 2), match=SUMMARY)
        self.start(**FAKE)
        self.old_session()
        self.ask("exit")
        wait_for(lambda: self.ask() is None)
        (self.env.data / "wanted.json").write_text(
            json.dumps({"old1": {"vectors": True, "summaries": True}, "ghost": {"vectors": True, "summaries": True}})
        )
        self.start(**FAKE)
        wait_for(lambda: self.meta_vectors("old1") and self.meta("old1")["summarized"])
        wait_for(lambda: self.wanted() == {})
        self.assertEqual(self.segment_lines(), {"chunks-000.ids.npy": [1, 2, 3, 4]})

    def test_the_vectors_entry_clears_when_there_is_nothing_new_to_embed(self):
        self.start(**FAKE)
        self.old_session()
        (self.env.data / "wanted.json").write_text(json.dumps({"old1": {"vectors": True, "summaries": False}}))
        self.restart()
        wait_for(lambda: self.meta_vectors("old1") and self.wanted() == {})
        before = self.segment_lines()
        (self.env.data / "wanted.json").write_text(json.dumps({"old1": {"vectors": True, "summaries": False}}))
        self.restart()
        wait_for(lambda: self.wanted() == {})
        self.assertEqual(self.segment_lines(), before)

    def test_the_summaries_entry_clears_when_no_node_lacks_a_summary_and_no_haiku_call_is_made(self):
        self.start(**FAKE)
        self.old_session()
        path = self.env.data / "sessions" / "old1" / "tree.json"
        tree = json.loads(path.read_text())
        for node in tree["structure"]:
            node["summary"] = "already there"
        path.write_text(json.dumps(tree))
        (self.env.data / "wanted.json").write_text(json.dumps({"old1": {"vectors": False, "summaries": True}}))
        self.restart()
        wait_for(lambda: self.wanted() == {})
        self.assertEqual(self.fake.calls(), [])

    def test_a_failed_summary_clears_the_entry_and_the_next_start_makes_no_haiku_call(self):
        self.fake.fail("malformed")
        self.start(**FAKE)
        self.old_session()
        (self.env.data / "wanted.json").write_text(json.dumps({"old1": {"vectors": False, "summaries": True}}))
        self.restart()
        wait_for(lambda: self.meta("old1").get("summary_failed") and self.wanted() == {})
        calls = len(self.fake.calls())
        self.assertEqual(calls, 2)  # the call and its one retry
        (self.env.data / "wanted.json").write_text(json.dumps({"old1": {"vectors": False, "summaries": True}}))
        self.restart()
        wait_for(lambda: self.wanted() == {})
        self.assertEqual(len(self.fake.calls()), calls)

    def test_a_paused_haiku_keeps_the_summaries_entry_while_the_vectors_entry_clears(self):
        self.fake.fail("login")
        self.start(**FAKE)
        self.old_session()
        (self.env.data / "wanted.json").write_text(json.dumps({"old1": {"vectors": True, "summaries": True}}))
        self.restart()
        wait_for(lambda: self.meta_vectors("old1") and self.wanted() == {"old1": {"vectors": False, "summaries": True}})
        self.fake.recover()
        self.fake.can(answer(1, 2), match=SUMMARY)
        wait_for(lambda: self.wanted() == {}, 40)
        self.assertTrue(self.meta("old1")["summarized"])


class DeletionTest(unittest.TestCase):
    """The daemon in this process, its pool replaced by one whose child is a gated function."""

    def setUp(self):
        self.env = harness.Env()
        self.addCleanup(self.env.close)
        self.env.mark_set_up(embed=True)
        patch = mock.patch.dict(os.environ, self.env.env())
        patch.start()
        self.addCleanup(patch.stop)

    def test_deleting_the_jsonl_of_a_wanted_session_being_embedded_removes_it_from_the_map_and_saves_no_vectors(self):
        sid = "gone"
        records = []
        for i in range(2):
            records += [
                base.user("%s-u%d" % (sid, i), "prompt %d" % i, old(i * 2)),
                base.reply("reply %d" % i, old(i * 2 + 1)),
            ]
        path = self.env.projects / "-proj" / (sid + ".jsonl")
        path.parent.mkdir()
        path.write_text("".join(json.dumps(r) + "\n" for r in records))
        indexer.index_session(sid)
        d = daemon.Daemon()
        d.pool = Recording(d.store)
        self.addCleanup(d.pool.close)
        d.pool.gate = threading.Event()
        gate = d.pool.gate
        d.want([sid])
        self.assertTrue(d.pool.started.wait(10))
        self.assertIn(sid, json.loads((self.env.data / "wanted.json").read_text()))
        path.unlink()
        d.sweep()
        self.assertEqual(json.loads((self.env.data / "wanted.json").read_text()), {})
        self.assertEqual(d.pool.queued_lines(sid), set())
        gate.set()
        self.assertTrue(d.pool.wait_idle(10))
        self.assertFalse((self.env.data / "vectors").exists())
        self.assertEqual(json.loads((self.env.data / "sessions.json").read_text()), {})


if __name__ == "__main__":
    unittest.main()
