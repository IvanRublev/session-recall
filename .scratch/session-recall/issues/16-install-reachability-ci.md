# 16: Install reachability CI

**What to build:** A GitHub Actions workflow that proves a fresh install still passes against the real PyPI and Hugging Face. It runs on every push to `master` (merges included), once a week, and on demand (spec, Testing Decisions, "Install reachability CI").

**Blocked by:** 05 (Setup)

**Status:** ready-for-agent

**Acceptance criteria:**

- [x] The workflow triggers on `push` to `master`, a weekly `schedule`, and `workflow_dispatch`.
  > 2026-12-02 04:56+0100 `.github/workflows/install-reachability.yml` `on:` has `push: branches: [master]`, a weekly cron and `workflow_dispatch`; tests/test_reachability_workflow.py asserts it.
- [x] On a macOS runner it runs the real setup steps with `SESSION_RECALL_DATA` set to an empty data folder: the Python search accepts 3.9, the venv builds from the plugin's requirements file, the model files come from Hugging Face revision `e9b6763023c676ca8431644204f50c2b100d9aab`, the sha256 of `onnx/model.onnx` matches, and fastembed embeds one text offline with 768 dimensions.
  > 2026-12-02 04:56+0100 Job `setup-macos` (macos-latest) runs `scripts/setup.sh` with `SESSION_RECALL_DATA` empty, then checks revision, `onnx/model.onnx` sha256 and a 768-dim offline embedding; I ran both steps on macOS with Python 3.9.6: sha256 ok, 768 dimensions.
- [x] `pip download --only-binary=:all: --python-version 3.9` succeeds for every package in the requirements file with each platform tag set listed in the spec (Windows x86_64, Linux x86_64 and aarch64, macOS arm64 and x86_64).
  > 2026-12-02 04:56+0100 Job `wheels` loops the five spec tag sets over `pip download --only-binary=:all: --python-version 3.9 --implementation cp -r requirements.txt`; I ran it locally and all five sets downloaded.
- [x] Any failure fails the workflow.
  > 2026-12-02 04:56+0100 Every step runs under `set -euo pipefail` and the asserts raise, so any failure fails the job and the workflow.

> Acceptance criteria gate: passed 2026-12-02 04:57+0100
> Agentic self-review gate: passed 2026-12-02 04:57+0100
> Visual design gate: no-ui 2026-12-02 04:57+0100
