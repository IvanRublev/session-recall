"""Interactive delivery: the pending result reaches Claude through PreToolUse, Stop or the next prompt (ticket 13)."""

import json
import os
import threading
import time
import unittest

import harness
from test_daemon import wait_for
from test_interactive import ASK, InteractiveCase
from test_vector_daemon import FAKE
from test_wanted import NODES, picks

harness.use_tantivy()
harness.use_fastembed()

from session_recall import hook  # noqa: E402

RESULT = {
    "question": "why is the quartz slow",
    "yes": True,
    "sessions": ["old1"],
    "text": 'session-recall: historical context from past sessions, for "why is the quartz slow"\nbody\n',
}
MAYBE = dict(RESULT, yes=False)
PRE, STOP_SYNC, PROMPT = "PreToolUse", "Stop", "UserPromptSubmit"


def context(out, event):
    """The `additionalContext` of a hook's stdout, or None when it printed nothing."""
    if not out.stdout:
        return None
    reply = json.loads(out.stdout)["hookSpecificOutput"]
    assert reply["hookEventName"] == event, reply
    return reply["additionalContext"]


class DeliveryCase(InteractiveCase):
    def put(self, result=RESULT, sid="cur"):
        folder = self.env.data / "pending"
        folder.mkdir(parents=True, exist_ok=True)
        self.pending(sid).write_text(json.dumps(result))

    def delivered(self):
        return sorted((self.env.data / "delivered").glob("*.json"))

    def count_python(self):
        """Replaces the venv's python with a wrapper that logs each start; returns the log's path."""
        real = os.path.realpath(str(self.env.venv_python))
        log = self.env.data / "python.log"
        self.env.venv_python.unlink()
        self.env.venv_python.write_text('#!/bin/sh\necho started >> "%s"\nexec "%s" "$@"\n' % (log, real))
        self.env.venv_python.chmod(0o755)
        return log

    def fire(self, event, nth=0, sid="cur", **payload):
        return self.env.run_hook(event, dict({"hook_event_name": event, "session_id": sid}, **payload), nth=nth, **FAKE)

    def pre(self, **payload):
        out = self.fire(PRE, tool_name="Bash", tool_input={"command": "ls"}, **payload)
        self.assertEqual(out.returncode, 0, out.stderr)
        return out

    def stop_sync(self, **payload):
        out = self.fire(STOP_SYNC, nth=1, **payload)
        self.assertEqual(out.returncode, 0, out.stderr)
        return out


class PreToolUseTest(DeliveryCase):
    def test_no_pending_file_starts_no_python_and_prints_nothing(self):
        log = self.count_python()
        out = self.pre()
        self.assertEqual((out.stdout, log.exists()), ("", False))

    def test_the_pending_file_is_claimed_into_delivered_and_injected_once(self):
        self.put()
        first = self.pre()
        self.assertEqual(context(first, PRE), RESULT["text"])
        self.assertFalse(self.pending().exists())
        files = self.delivered()
        self.assertEqual([f.name.rsplit("-", 1)[0] for f in files], ["cur"])
        self.assertEqual(json.loads(files[0].read_text()), RESULT)
        self.assertEqual(self.pre().stdout, "")

    def test_each_claim_has_its_own_delivered_file(self):
        self.put()
        self.pre()
        self.put(dict(RESULT, question="again"))
        self.pre()
        self.assertEqual(len(self.delivered()), 2)

    def test_two_hooks_at_once_deliver_it_exactly_once(self):
        self.put()
        outs = []

        def run():
            outs.append(self.pre())

        threads = [threading.Thread(target=run) for _ in range(6)]
        [t.start() for t in threads]
        [t.join() for t in threads]
        self.assertEqual(sorted(bool(o.stdout) for o in outs), [False] * 5 + [True])
        self.assertEqual(len(self.delivered()), 1)

    def test_a_subagent_tool_call_leaves_the_result_pending(self):
        self.put()
        out = self.pre(agent_id="a1", agent_type="general-purpose")
        self.assertEqual((out.stdout, self.pending().exists(), self.delivered()), ("", True, []))

    def test_another_conversations_result_is_not_taken(self):
        self.put(sid="other")
        self.assertEqual((self.pre().stdout, self.pending("other").exists()), ("", True))

    def test_no_subagent_stop_hook_is_registered(self):
        self.assertEqual(set(self.env.hook_commands()), {"SessionStart", "UserPromptSubmit", "PreToolUse", "Stop"})


class StopHookTest(DeliveryCase):
    def test_nothing_pending_or_running_exits_at_once_without_python(self):
        log = self.count_python()
        started = time.monotonic()
        out = self.stop_sync()
        self.assertEqual((out.stdout, log.exists()), ("", False))
        self.assertLess(time.monotonic() - started, 3)

    def test_stop_hook_active_exits_at_once_and_leaves_the_result(self):
        self.put()
        log = self.count_python()
        out = self.stop_sync(stop_hook_active=True)
        self.assertEqual((out.stdout, self.pending().exists(), log.exists()), ("", True, False))

    def test_a_yes_result_is_claimed_and_stop_additional_context_names_its_file(self):
        self.put()
        out = self.stop_sync(stop_hook_active=False)
        self.assertEqual((self.pending().exists(), len(self.delivered())), (False, 1))
        path = self.delivered()[0]
        self.assertEqual(context(out, "Stop"), hook.STOP_NOTE % path)
        self.assertEqual(json.loads(path.read_text())["text"], RESULT["text"])

    def test_a_maybe_only_result_is_not_delivered_and_stays_pending(self):
        self.put(MAYBE)
        out = self.stop_sync()
        self.assertEqual((out.stdout, self.pending().exists(), self.delivered()), ("", True, []))

    def test_it_waits_for_a_search_in_flight_and_delivers_what_appears(self):
        self.running().parent.mkdir(parents=True)
        self.running().write_text("")

        def finish():
            time.sleep(1)
            self.put()
            self.running().unlink()

        threading.Thread(target=finish).start()
        out = self.stop_sync()
        self.assertEqual(context(out, "Stop"), hook.STOP_NOTE % self.delivered()[0])

    def test_a_search_that_ends_without_a_result_exits_at_once(self):
        self.running().parent.mkdir(parents=True)
        self.running().write_text("")
        threading.Timer(0.5, self.running().unlink).start()
        started = time.monotonic()
        out = self.stop_sync()
        self.assertEqual(out.stdout, "")
        self.assertLess(time.monotonic() - started, 5)

    def test_the_wait_ends_after_its_limit_when_the_search_never_ends(self):
        self.running().parent.mkdir(parents=True)
        self.running().write_text("")
        self.assertEqual(hook.STOP_WAIT, 15)
        self.assertIsNone(hook.wait_for_result("cur", limit=0.5))


class PromptTest(DeliveryCase):
    def test_a_typed_prompt_gets_the_leftover_result_labelled_as_the_previous_question(self):
        self.put()
        out = self.fire(PROMPT, prompt="a typed prompt of enough words", prompt_id="x")
        text = context(out, PROMPT)
        self.assertEqual(
            text.splitlines()[0],
            'session-recall: historical context from past sessions, for your previous question: "why is the quartz slow"',
        )
        self.assertEqual(text.splitlines()[1:], RESULT["text"].splitlines()[1:])
        self.assertEqual((self.pending().exists(), len(self.delivered())), (False, 1))

    def test_a_short_prompt_and_a_subagent_hand_back_get_it_too(self):
        for prompt in ("yes", '<agent-message from="a1"> the report is done now'):
            self.put()
            text = context(self.fire(PROMPT, prompt=prompt), PROMPT)
            self.assertIn("for your previous question", text)
            self.assertFalse(self.pending().exists())

    def test_a_maybe_only_result_is_delivered_at_the_next_prompt(self):
        self.put(MAYBE)
        self.assertIn("for your previous question", context(self.fire(PROMPT, prompt="ok"), PROMPT))

    def test_no_pending_file_prints_nothing(self):
        self.assertEqual(self.fire(PROMPT, prompt="ok").stdout, "")

    def test_a_result_that_a_typed_prompt_left_behind_is_dropped_when_the_next_search_starts(self):
        self.start(**FAKE)
        self.put()
        out = self.run_py(
            "from session_recall.runtime import ipc; print(ipc.call('recall', sid='cur', prompt=%r, prompt_id='p9'))"
            % ASK,
            **FAKE,
        )
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertFalse(self.pending().exists())
        self.assertEqual(self.delivered(), [])


class EndToEndTest(DeliveryCase):
    def test_a_typed_prompt_search_result_is_injected_at_the_next_tool_call(self):
        self.fake.can(picks("s0n0"), match=NODES)
        self.start(**FAKE)
        self.old_session()
        self.prompt()
        wait_for(lambda: self.pending().exists())
        text = context(self.pre(), PRE)
        self.assertIn('for "%s"' % ASK, text.splitlines()[0])
        self.assertEqual(len(self.delivered()), 1)

    def test_the_stop_hook_waits_for_the_search_and_returns_its_yes_result(self):
        self.fake.can(picks("s0n0"), match=NODES)
        self.start(**FAKE)
        self.old_session()
        self.prompt()
        note = context(self.stop_sync(), "Stop")
        self.assertEqual(note, hook.STOP_NOTE % self.delivered()[0])
        self.assertIn('for "%s"' % ASK, json.loads(self.delivered()[0].read_text())["text"].splitlines()[0])
        self.assertFalse(self.pending().exists())

    def test_a_threshold_stop_leaves_the_stop_hook_nothing_to_wait_for(self):
        self.start(**FAKE)
        self.prompt()  # no candidate: the search ends without a result
        wait_for(lambda: not self.running().exists())
        started = time.monotonic()
        self.assertEqual(self.stop_sync().stdout, "")
        self.assertLess(time.monotonic() - started, 3)


if __name__ == "__main__":
    unittest.main()
