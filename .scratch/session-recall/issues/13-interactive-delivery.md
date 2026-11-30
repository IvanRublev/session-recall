# 13: Interactive delivery

**What to build:** The pending result from ticket 12 reaches Claude in the same turn: at its next tool call, or when it finishes a text-only answer through Stop `additionalContext`. Only if both miss does it come with the next prompt (design section 5, step 9).

**Blocked by:** 12 (Interactive recall trigger)

**Status:** ready-for-agent

**Acceptance criteria:**

- [x] PreToolUse checks for the pending file with a shell `test -f`, so no Python starts when there is none. It claims the file with an atomic rename into `delivered/<session_id>-<n>.json`, injects it as `additionalContext` and leaves it there for the daemon. `<n>` is unique per claim, so a claim never replaces a delivered file the daemon has not logged yet. Two PreToolUse hooks running at once deliver it exactly once.
  > 2026-12-02 07:44+0100 scripts/hook.sh gates on `test -f pending/<sid>.json` before any Python; hook.py `claim` renames into `delivered/<sid>-<ns>.<pid>.json` (unique per claim, rename atomic); tests PreToolUseTest incl. six concurrent hooks deliver once.
- [x] A PreToolUse input that carries `agent_id` (a subagent's tool call) never claims the pending file, so interactive results reach only the main conversation. No SubagentStop hook is registered, so a finishing subagent leaves the pending file in place.
  > 2026-12-02 07:44+0100 hook.py skips claim when payload has `agent_id`; hooks.json registers no SubagentStop (test_no_subagent_stop_hook_is_registered, test_a_subagent_tool_call_leaves_the_result_pending).
- [x] The sync Stop hook runs `test -f` on `pending/<session_id>.running` and the pending file and exits 0 at once when neither exists or when `stop_hook_active` is true. Otherwise it polls until the result appears, `.running` disappears with no result (then it exits 0 at once), or 15 s pass (hook `timeout` 20). Only when the result holds a `yes` node does it claim it the same way and return one line naming the delivered file as `{"hookSpecificOutput": {"hookEventName": "Stop", "additionalContext": ...}}`, so Claude answers again in the same turn. A `maybe`-only result is not delivered by the Stop hook and stays pending for the next tool call or prompt. After a daemon killed mid-search is restarted, its leftover `.running` is gone (ticket 04) and the Stop hook exits 0 at once.
  > 2026-12-02 07:44+0100 hook.sh exits 0 when neither file exists or `stop_hook_active` true; `wait_for_result` polls (STOP_WAIT=15), ends when `.running` gone; only `yes` results claimed and returned as Stop additionalContext; StopHookTest and EndToEndTest.
- [x] If neither hook took the result, the next UserPromptSubmit, also on a subagent hand-back, claims it the same way and injects it before checking its gates, labelled `for your previous question: "<question>"` in the header. A result more than one typed prompt old is dropped; a subagent hand-back does not count as a prompt.
  > 2026-12-02 07:44+0100 hook.py user-prompt-submit claims before gates and relabels header `for your previous question:`; daemon.recall drops a leftover pending file when a new search starts; PromptTest.

> Acceptance criteria gate: passed 2026-12-02 07:45+0100
> Agentic self-review gate: passed 2026-12-02 07:45+0100
> Visual design gate: no-ui 2026-12-02 07:45+0100
> Change after gates 2026-12-02 16:40+0100: `hook.deliver` adds `"suppressOutput": true` to the JSON of PreToolUse, Stop and UserPromptSubmit (commit `d756bf5`). The first version printed the whole result block in the terminal on every delivery, under `Stop hook feedback:` for Stop. An interactive tmux run with the flag on and off (Claude Code 2.1.311) showed the flag changes nothing visible: PreToolUse and UserPromptSubmit text never reaches the terminal, and Stop text always does, under `Stop hook feedback:`. So Stop now injects one line naming the delivered file and Claude reads the result from it; the flag stays. No test covers the field; `tests/test_delivery.py` reads only `hookSpecificOutput`. For retrospection: probe what the terminal shows, not only what Claude receives, when a hook returns text.
> Change after gates 2026-12-02 17:35+0100: the first Stop-path commit (`496fcf5`) injected the delivered file's path, but `usage.log_delivered` deleted every claimed file 2 s after the claim, so Claude found no file to read. An interactive tmux run caught it; the unit tests did not, because they never ran the daemon's sweep against a Stop delivery. `usage.py` now keeps `stop` deliveries for `STOP_SETTLE` = 600 s, and `tests/test_usage.py` covers it. For retrospection: a hook that hands Claude a path must be checked together with every process that deletes that path, and in an interactive session, not only through the hook's stdout.
