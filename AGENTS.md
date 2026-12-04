# session-recall

Claude Code plugin that finds past sessions. Code in `src/session_recall/`, hooks in `hooks/`, wrappers in `scripts/`, skills in `skills/`, design and spec in `docs/`. To install the plugin as a user, see README.md, section "Installation".

## Development

1. Install the pinned dependencies: `pip install -r requirements.txt` (`fastembed`, `tantivy`).
2. Set the timezone: `export TZ=Europe/Berlin` (the mirrors carry `+0200`).
3. Run all tests from the repository root, one process per test file, 8 at a time: `python3 tests/run_tests.py` (`-j N` sets the number of processes). One file: `python3 tests/run_tests.py test_mirror_index.py`.
4. Run the cross-platform smoke test, in this order: `python3 tests/smoke_ci.py python|setup|search|hooks|fallbacks` (see `.github/workflows/smoke.yml`).
5. Check the syntax against Python 3.9 and for likely bugs: `ruff check src tests scripts`. Format the code: `ruff format src tests scripts` (`ruff.toml`; see `.github/workflows/lint.yml`).
