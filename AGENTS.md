# session-recall

Claude Code plugin that finds past sessions. Code in `src/session_recall/` (`core/` shared infrastructure, `index/` sessions into keyword and summary data, `vector/` embeddings, `recall/` search, `runtime/` daemon, its workers and the recall log, `stats/` usage report, `install/` setup; `cli.py` and `hook.py` are the entry points; `tests/` mirrors these folders, with helpers in `tests/_support/` and fixtures in `tests/_fixtures/`), hooks in `hooks/`, wrappers in `scripts/`, skills in `skills/`, design and spec in `docs/`. To install the plugin as a user, see README.md, section "Installation".

## Development

1. Install the pinned dependencies: `pip install -r requirements.txt` (`fastembed`, `tantivy`) and the development tools: `pip install -r requirements-dev.txt` (`ruff`, and on Python 3.11 or newer `habit-hooks` and `deptry`).
2. Set the timezone: `export TZ=Europe/Berlin` (the mirrors carry `+0200`).
3. Run all tests from the repository root, one process per test file, 8 at a time, each file's result printed as soon as that file finishes, in completion order: `python3 tests/run_tests.py` (`-j N` sets the number of processes). One file: `python3 tests/run_tests.py test_mirror_index.py`.
4. Run the cross-platform smoke test, in this order: `python3 tests/smoke_ci.py python|setup|search|hooks|fallbacks` (see `.github/workflows/smoke.yml`).
5. Check the syntax against Python 3.9 and for likely bugs: `ruff check src tests scripts`. Format the code: `ruff format src tests scripts` (`ruff.toml`; see `.github/workflows/lint.yml`).
6. Check structural smells: `habit-hooks --all` (`.habit-hooks/config.toml`; see `.github/workflows/lint.yml`).
