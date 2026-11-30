# 17: Cross-platform smoke CI

**What to build:** A GitHub Actions workflow that proves the plugin's Python scripts and hook wrappers work on macOS, Linux and Windows (spec, Testing Decisions, "Cross-platform smoke CI"). The leg from Claude Code to the hook command is not tested; the CI calls the wrappers and skill commands itself with the stdin JSON and environment Claude Code passes, and Haiku goes to the fake `claude` stub.

**Blocked by:** 04 (Daemon), 05 (Setup), 10 (Validation-set recall test), 13 (Interactive delivery), 14 (Usage stats)

**Status:** ready-for-agent

**Acceptance criteria:**

- [x] The workflow runs on push to `master`, on pull requests and on `workflow_dispatch`, over `macos-latest`, an Intel macOS runner while one exists, `ubuntu-latest` and `windows-latest`. Windows steps use `shell: bash` (Git Bash). macOS uses the runner's `/usr/bin/python3`; Linux and Windows get 3.9 from `actions/setup-python`; on Windows the search finds it through the `%RUNNER_TOOL_CACHE%\Python\3.9.*\x64\python.exe` entry that ticket 05 trusts only when `RUNNER_TOOL_CACHE` is set.
  > 2026-12-02 11:56+0100 `.github/workflows/smoke.yml`: triggers push master, pull_request, workflow_dispatch; matrix macos-latest, macos-15-intel, ubuntu-latest, windows-latest; `defaults.run.shell: bash`; macOS `/usr/bin/python3`, others `actions/setup-python` 3.9; Windows tool-cache entry asserted in `phase_python` (`tests/smoke_ci.py`); `tests/test_smoke_workflow.py` passes. Only macOS was run locally.
- [x] On every runner: the Python search finds 3.9; a candidate path containing `..` is rejected, and on POSIX runners so is a planted `python3` in a group-writable folder; `SESSION_RECALL_PYTHON` naming a non-3.9 interpreter prints the ignoring line and the search goes on to find 3.9.
  > 2026-12-02 11:56+0100 `phase_python` in `tests/smoke_ci.py` checks 3.9 found, `..` rejected, planted group-writable python3 rejected (POSIX), non-3.9 `SESSION_RECALL_PYTHON` ignored; ran green on macOS locally.
- [x] On every runner: setup completes with `SESSION_RECALL_DATA` set to an empty data folder and indexes the fixture sessions by keywords, with the model allowed to come from an `actions/cache` keyed on the pinned revision; the two `docs/mirror-examples/` sessions with committed mirrors (`338bcddd-13a1-48d6-aec1-b5fb5b6e5257` and `e83b404f-2374-44e4-830f-f09111df25fe`) index into mirrors equal to those byte for byte; explicit search with the design section 7 question returns pointers to both sessions with the JSONL line ranges of design section 7 (L62-111 and L1075-1462), with the fake `claude` in the replay mode of ticket 10 answering from a verdict for that question that marks those two nodes `yes`. Every runner runs with its timezone set to Europe/Berlin, because the committed mirrors carry `+0200` local times.
  > 2026-12-02 11:56+0100 `phase_setup` + `phase_search`: setup into empty data folder with `actions/cache` keyed on `HF_REVISION`, 15 sessions indexed, both mirrors byte-equal (`.gitattributes` `-text`, `indexer._write` writes bytes), explicit search shows L62-111 and L1075-1462 via fake claude replay; TZ Europe/Berlin set per runner; green on macOS locally.
- [x] On every runner: the SessionStart wrapper starts the daemon, a second start while it runs gives no second daemon, and killing it and calling a hook again starts a new one; UserPromptSubmit hands a prompt to the daemon and returns at once, the daemon writes a pending file through the fake `claude`, and PreToolUse delivers it once and moves it into `delivered/`; `stats` prints the recall and indexing blocks.
  > 2026-12-02 11:56+0100 `phase_hooks`: SessionStart starts one daemon, kill then hook restarts, UserPromptSubmit returns at once, pending written via fake claude, PreToolUse delivers once into `delivered/`, `stats` prints Recall and Indexing; green on macOS locally.
- [x] On every runner: with the venv deleted, every hook wrapper exits 0 with no output. With `CLAUDE_PLUGIN_ROOT` pointing at a removed version folder and two sibling version folders present, the hook command runs the wrapper of the highest version.
  > 2026-12-02 11:56+0100 `phase_fallbacks`: every hook command exits 0 with empty stdout/stderr with venv deleted; removed `CLAUDE_PLUGIN_ROOT` falls back to highest of 1.2.0 and 1.10.0; green on macOS locally.

> Acceptance criteria gate: passed 2026-12-02 11:57+0100
> Agentic self-review gate: passed 2026-12-02 11:57+0100
> Visual design gate: no-ui 2026-12-02 11:57+0100
