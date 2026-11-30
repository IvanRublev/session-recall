# 12: Interactive recall trigger

**What to build:** On every typed prompt in the main conversation that passes the gates, the UserPromptSubmit hook hands the prompt to the daemon and returns at once. The daemon embeds it, ranks with hybrid ranking and runs a single-level Haiku search over the top 3 candidates, writing the result to the pending file (design section 5, steps 1 to 8, and the pending-file write of step 9).

**Blocked by:** 09 (Recall requests and the wanted map)

**Status:** ready-for-agent

**Acceptance criteria:**

- [x] The hook is a thin daemon client: it checks the gates, sends the prompt and `session_id` to the daemon and returns without waiting for recall. It injects nothing; ticket 13 adds the injection of a leftover pending result. If the daemon is not reachable, the hook starts it and this prompt gets no recall.
  > 2026-12-02 06:58+0100 hook.py `typed` + `recall` call: the hook prints nothing, returns under 3 s and starts the daemon when it is down (TriggerTest).
- [x] A prompt of 4 words is skipped and one of 5 is searched. Only typed prompts trigger recall, deduplicated by prompt id. A UserPromptSubmit whose prompt starts with `<agent-message` (a subagent hand-back) and a SubagentStart input never start a search. The current session and sessions already injected in this conversation are never candidates, so no session is injected twice. A session counts as injected once the daemon writes it into a pending result for this conversation, whether or not that result is delivered. The daemon appends each injected session id to `pending/<session_id>.injected`, so the list survives a daemon restart. A test shows a session written to a pending result that is never delivered still excluded from the candidates on the next prompt, and still excluded after the daemon is killed and restarted.
  > 2026-12-02 06:58+0100 TriggerTest (4 vs 5 words, `<agent-message`, SubagentStart, same prompt_id once) and ExclusionTest (`.injected` survives kill -9 and restart) pass.
- [x] The daemon writes `pending/<session_id>.running` while the search runs. A new prompt while this session's search still runs kills the older `claude -p` and drops its result, leaving one `.running` file and one result, for the new prompt. Explicit requests neither kill nor are killed by an interactive search.
  > 2026-12-02 06:58+0100 SupersedeTest: the hung `claude -p` pid is gone, one `.running`, only the second question's result; a limit-waiting search is superseded.
- [x] When every candidate has vectors (its `meta.json` `vectors` flag) and the best chunk cosine (vector rank 1 among the sessions left after the exclusions) is below `interactive_threshold` (default 0.59), no Haiku search starts, `.running` is removed and nothing is injected. With a keyword-only candidate in the top 3 the search runs whatever the cosine.
  > 2026-12-02 06:58+0100 ThresholdTest: all-vector candidates below 0.59 make no Haiku call and leave no files; a keyword-only candidate runs the search.
- [x] The top 3 (`interactive_candidates`, a config value) go to Haiku as one message holding every prompt node of the 3 sessions, with item ids `s<i>n<j>`. If the message would pass 100K tokens, sessions are dropped by lowest final score until it fits. An answer with `needs_past: false`, even with a `yes` pick, writes no pending file and removes `.running`. A failed search removes `.running`, writes no pending file and is not retried. Otherwise the daemon writes `pending/<session_id>.json` with at most 3 sessions and 2 pointers each, under 10,000 characters, then removes `.running`. A result pointing into a session adds it to the wanted map. While Haiku work is paused by a rate or usage limit, the search waits in the queue for the reset, and a newer prompt in the session kills or supersedes it as above. With no `claude` CLI or an expired login the Haiku stage is skipped: a test removes the fake from `PATH`, another has the fake report an expired login, and each sees no pending file and no `.running` left behind.
  > 2026-12-02 06:58+0100 SearchTest: one 3-session message with ids s<i>n<j>, result capped at 3x2 under 10,000 chars, needs_past false, failed search, expired login and missing CLI leave no pending/.running, token fit drops sessions, wanted map gets vectors.
- [x] The hook returns without waiting for recall with a warm daemon, with a warm daemon while the embedder runs, and with no daemon at all (empty injection, and the daemon is running by the next prompt).
  > 2026-12-02 06:58+0100 EmbedderBusyTest returns the recall request in under 0.5 s with the embedder gated; TriggerTest returns the hook under 3 s while Haiku hangs and with no daemon starts it.

> Acceptance criteria gate: passed 2026-12-02 07:00+0100
> Agentic self-review gate: passed 2026-12-02 07:00+0100
> Visual design gate: no-ui 2026-12-02 07:00+0100
