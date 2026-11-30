# 01: Plugin skeleton and test harness

**What to build:** The repo becomes an installable Claude Code plugin with a stub `/session-recall` skill and its hooks wired in: SessionStart, UserPromptSubmit, PreToolUse, and Stop with an async and a sync entry. Every hook is a shell wrapper that never blocks, and it stays silent in headless runs and, except SessionStart, before setup has run. A black-box test harness runs the entry points against an isolated fixture corpus, so every later ticket can test through the one seam.

**Blocked by:** None (can start immediately)

**Status:** ready-for-agent

**Acceptance criteria:**

- [x] The plugin manifest names the skill and `hooks/hooks.json`, and an offline test parses both and finds the skill and every hook registered; no SubagentStart or SubagentStop hook is registered. Before setup, SessionStart adds the notice `session-recall: not set up yet. Run /session-recall setup (downloads a 547 MB model from Hugging Face and indexes your past sessions by keyword).` and the stub skill prints the same line.
  > 2026-12-02 03:45+0100 tests/test_plugin_skeleton.py ManifestTest + SetupGateTest parse plugin.json and hooks/hooks.json (4 events, Stop async+sync, no Subagent hooks); notice tested for SessionStart and scripts/skill.sh.
- [x] Every hook produces no output and exits 0 when `CLAUDE_CODE_ENTRYPOINT` starts with `sdk-`, and every hook except SessionStart does the same before setup has finished.
  > 2026-12-02 03:45+0100 HeadlessTest runs every hook with `sdk-cli` before and after setup; SetupGateTest.test_before_setup_other_hooks_are_silent covers the pre-setup gate.
- [x] Every hook command is a shell wrapper that runs the venv's `python` with `-E -s` only when that file exists and is executable, and always exits 0, also when Python is missing, crashes or its output cannot be written. Diagnostics go to the plugin log, not to stderr. With the venv deleted after setup has finished, every hook wrapper exits 0 with no output.
  > 2026-12-02 03:45+0100 WrapperTest: `-E -s` asserted via a stub venv python; deleted venv, crashing python (log in plugin.log) and a closed stdout pipe all exit 0 silently.
- [x] The hook command tries `bash`, `/bin/bash`, `/usr/bin/bash`, `/usr/local/bin/bash` and `/opt/homebrew/bin/bash` in turn and exits 0 if none exists. With `CLAUDE_PLUGIN_ROOT` pointing at a removed version folder and two sibling folders named `<major>.<minor>.<patch>` present, it runs the wrapper of the highest version.
  > 2026-12-02 03:45+0100 BashAndRootTest: `bash` on PATH tried first, fallback to /bin/bash with PATH stripped, removed root uses highest sibling (1.10.0 over 1.2.3, `latest` ignored). Not tested: no bash at all.
- [x] The test harness runs a hook or skill command with hook JSON on stdin and checks stdout and the exit code, inside an isolated environment: a fixture projects folder in place of `~/.claude/projects`, a temp data folder in place of `~/.claude/session-recall/`, set through `SESSION_RECALL_DATA`, and a temp user settings file. `SESSION_RECALL_DATA=<dir>` replaces `~/.claude/session-recall/` everywhere in the plugin; real users never set it.
  > 2026-12-02 03:45+0100 tests/harness.py Env: CLAUDE_CONFIG_DIR projects + settings.json, SESSION_RECALL_DATA temp folder, run_hook/run_skill with stdin JSON; scripts/common.sh and paths.py read SESSION_RECALL_DATA, default-folder test included.
- [x] Both installs keep their data in `~/.claude/session-recall/`; `CLAUDE_PLUGIN_DATA` is not used. Setup counts as finished once the data folder holds the finish record that setup writes as its last step (ticket 05). The harness can prepare a temp data folder that counts as set up: a venv built from the plugin's requirements file (`fastembed==0.7.4`, `tantivy==0.25.1`) and the finish record, so tests of the tickets before 05 run past the setup gate without the model download.
  > 2026-12-02 03:45+0100 scripts/common.sh set_up() checks data/setup.json; Env.mark_set_up() builds a venv and writes it; install_requirements=True ran pip on requirements.txt (fastembed 0.7.4, tantivy 0.25.1) and imported both on Python 3.9.6.
- [x] The harness puts a fake `claude` first on PATH that returns canned Haiku JSON per task (summaries, and the two search messages over stream-json), records its arguments and stdin, and can simulate a usage-limit error carrying a reset time.
  > 2026-12-02 03:45+0100 tests/fake_claude.py + FakeClaudeTest: first on PATH, records args/stdin, canned structured_output for json and stream-json (one result per stdin line), usage-limit error with epoch reset time.
- [x] With `SESSION_RECALL_TEST_NO_BIRTHTIME=1` in the environment, the plugin's JSONL birth-time lookup reports birth time as unavailable, as on a filesystem without it; no other code reads that variable.
  > 2026-12-02 03:45+0100 src/session_recall/birthtime.py is the only reader of SESSION_RECALL_TEST_NO_BIRTHTIME; DataFolderAndBirthtimeTest asserts None with it set.

> Acceptance criteria gate: passed 2026-12-02 03:46+0100
> Agentic self-review gate: passed 2026-12-02 03:46+0100
> Visual design gate: no-ui 2026-12-02 03:46+0100
> Change after gates 2026-12-02 20:00+0100: a question with `?#`, quotes or parentheses made zsh fail on the unquoted `$ARGUMENTS`, and the agent quoted it and ran again. `SKILL.md` now passes the arguments through a quoted heredoc to `skill.sh -`, which reads them from stdin and splits them without globbing, so the agent runs the command once, as written. `setup` keeps its own form (`skill.sh setup`, in the background). Covered by `test_explicit_search.ProcessTest.test_a_dash_reads_the_question_from_stdin_so_shell_characters_in_it_stay_text`.
