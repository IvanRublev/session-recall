# 19: User turns interactive recall off and on with `/session-recall interactive off|on`

**What to build:** `/session-recall interactive off` stops interactive recall for every project and session: typed prompts start no search, and no hint reaches Claude at a tool call, at the end of an answer or with the next prompt. `/session-recall interactive on` brings it back, and `/session-recall interactive status` prints the state. Explicit search, indexing, vectors and summaries keep running. The user stops getting hints from other projects when they are a distraction, without uninstalling the plugin, and the state survives restarts until the user changes it. The README documents the command.

**How to build:**

- The state is a marker file `interactive.off` in the data folder. Present means off, absent means on, and it is the only state: no `config.json` key. The bash hook wrapper checks it with `test -f`, so an off plugin starts no Python for these events.
- With the marker present, the wrapper exits 0 with no output for the UserPromptSubmit recall trigger, the PreToolUse hook and the sync Stop hook. The async Stop hook, which sends new text for indexing and embedding, and the SessionStart hook run as before.
- The daemon checks the marker before it starts an interactive search and again before it writes a pending file, so a search in flight when the user turns interactive off writes no result.
- `/session-recall interactive off` creates the marker, deletes the pending result and the `.running` marker of every conversation, and prints `session-recall: interactive recall is off. /session-recall <query> still searches earlier sessions. Turn it on with /session-recall interactive on.` `on` removes the marker and prints `session-recall: interactive recall is on.` `interactive status`, and `interactive` with no argument, print the current state in the same words, `session-recall: interactive recall is on.` or `session-recall: interactive recall is off.`, and change nothing. Any other argument prints `Usage: /session-recall interactive [on|off|status]` and exits non-zero. The command reads and writes the marker itself, with no daemon call, like `stats`.
- Before setup has finished the command prints the not-set-up notice, like every other command.
- `/session-recall status` gains the line `interactive recall: on` or `interactive recall: off`.
- The subagent rule is unchanged: explicit recall in a subagent works whatever the marker says.
- Documentation: README, in "Interactive and explicit modes" (one sentence: how to switch interactive off and on) and in Usage (a `/session-recall interactive off` example with its output, and `/session-recall interactive status`); `skills/session-recall/SKILL.md` lists the command; design section 4 (Triggers) and the spec skill paragraph, hook paragraph and user stories name the marker.

**Blocked by:** 12 (Interactive recall trigger), 13 (Interactive delivery)

**Status:** ready-for-agent

**Acceptance criteria:**

- [x] With the marker present, a typed prompt of 5 or more words starts no search: no `.running` file, no pending file and no recall call in `usage.jsonl`.
  > 2026-12-02 18:46+0100 test_a_typed_prompt_starts_no_search_and_no_python: no .running, no pending, no recall record, no Python start with the marker.
- [x] With the marker present and a pending file put in place by hand, the PreToolUse hook and the sync Stop hook print nothing, leave the pending file where it is and start no Python (the python-start log stays empty).
  > 2026-12-02 18:46+0100 test_the_tool_call_and_sync_stop_hooks_print_nothing_start_no_python_and_leave_the_pending_file passes; hook.sh exits before Python.
- [x] With the marker present, the async Stop hook still indexes the session's new messages.
  > 2026-12-02 18:46+0100 test_the_async_stop_hook_still_indexes_the_new_messages passes with the marker present.
- [x] `/session-recall interactive off` called with a search in flight leaves no pending file and no `.running` file once the search ends, and the next typed prompt starts no search.
  > 2026-12-02 18:46+0100 InFlightTest: off while a search runs leaves no pending/.running file, and recall returns ok False afterwards (no new search).
- [x] `/session-recall interactive on` removes the marker, and the next typed prompt starts a search and delivers its result at the next tool call.
  > 2026-12-02 18:46+0100 test_the_marker_survives_a_daemon_restart_and_on_brings_the_search_back: after `on` the prompt searches and PreToolUse delivers the result.
- [x] `/session-recall interactive status` and `/session-recall interactive` print `interactive recall is off` or `interactive recall is on` to match the marker and leave the marker as it was, and `/session-recall status` has the matching `interactive recall:` line.
  > 2026-12-02 18:46+0100 test_status_and_no_argument_print_the_state_and_change_nothing and test_the_status_command_has_the_interactive_line pass.
- [x] `/session-recall <query>` returns the same results with the marker present as without, and the same holds for a subagent run.
  > 2026-12-02 18:46+0100 test_explicit_search_returns_the_same_with_the_marker_as_without passes; the daemon's search op never reads the marker, so a subagent run is unaffected.
- [x] The marker survives a daemon restart and a new Claude Code session.
  > 2026-12-02 18:46+0100 test_the_marker_survives_a_daemon_restart_and_on_brings_the_search_back: marker is a file in the data folder, still there after the daemon restart.
- [x] `/session-recall interactive maybe` prints the usage line, exits non-zero and leaves the marker as it was.
  > 2026-12-02 18:46+0100 test_any_other_argument_prints_the_usage_exits_non_zero_and_leaves_the_marker passes.
- [x] Before setup, `/session-recall interactive off` prints the not-set-up notice and creates no marker.
  > 2026-12-02 18:46+0100 test_before_setup_off_prints_the_notice_and_creates_no_marker passes.
- [x] README: `rg 'interactive (on|off)' README.md` finds the command in Usage, and "Interactive and explicit modes" says how to switch interactive recall off.
  > 2026-12-02 18:46+0100 README line 65 and Usage example `/session-recall interactive off` found by rg 'interactive (on|off)' README.md.
- [x] Absence check: `rg 'interactive' src/session_recall/config.py` finds no new key, and no code path outside the marker file reads the state.
  > 2026-12-02 18:46+0100 `rg interactive src/session_recall/config.py` shows only the two pre-existing keys; only paths.interactive_marker and hook.sh read the marker.

> Acceptance criteria gate: passed 2026-12-02 23:10+0100
> Agentic self-review gate: passed 2026-12-02 23:10+0100
> Visual design gate: no-ui 2026-12-02 23:10+0100

## History

- 2026-12-03 16:37+0100 Follow-up, not an acceptance criterion: `/session-recall index off|on|status` added next to the interactive switch. `off` writes the marker `index.off` in the data folder and sends a running daemon the `exit` request; `on` removes it; `status` prints the state. While the marker exists, `scripts/hook.sh` exits 0 for every event before it starts Python, and the skill's search, `index` and `status` print `session-recall: indexing is off: run /session-recall index on.` without starting the daemon. Why: `interactive off` leaves the daemon and its embedder running, and the hooks restart a stopped daemon. Covered by `tests/test_index_switch.py`; spec story 82, design "Index switch" bullet, README and SKILL.md updated.
- 2026-12-03 17:05+0100 Follow-up: `/session-recall status` now prints an `indexing: on` line, and `index status` is a shortcut for `status` (it no longer prints its own `indexing is on.` line). While `index.off` exists, both print the refusal `session-recall: indexing is off: run /session-recall index on.` Why: `status` showed counts but not the switch state, and `index status` showed the state but no counts. Covered by `tests/test_index_switch.py`, `test_vector_daemon.py`, `test_summaries.py`; spec story 82, design "Index switch" bullet and README updated.
