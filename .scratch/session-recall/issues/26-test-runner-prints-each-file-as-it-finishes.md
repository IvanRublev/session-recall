# 26: Test runner prints each file's result as it finishes

**What to build:** `tests/run_tests.py` prints each test file's result line as soon as that file finishes, in completion order, so a long run shows progress and a slow file no longer holds back the lines after it. The user outcome: the person running the suite sees results while it runs, and a hung file is visible as the one file that has not printed.

**How to build:**

- The runner starts every selected test file in its worker pool at once, as before, and prints each file's line when that file finishes, so the printed order follows completion, not the order on the command line.
- The line format (`ok   <file>: <last output line>` or `FAIL <file>: <last output line>`), the output of a failing file after its line, the closing summary line (`all N files passed` or `K of N files failed`) and the exit code (0, or 1 when any file failed) are unchanged.
- Every printed line is flushed at once, so the output is visible through a pipe while the run goes on.
- Documentation: the test-run line of `AGENTS.md` (run all tests from the repository root, one process per test file) says that each file's result is printed as soon as that file finishes, in completion order.
- The tests need the Python that built the cached `tantivy` copy: `/usr/local/opt/python@3.12/bin/python3.12 tests/run_tests.py`. The default asdf `python3` is 3.15, the cached `tantivy` is a 3.12 build, and the test daemons then die on `import tantivy`.
- Known, outside this ticket: two full-suite runs started in the background hung for 48 minutes with eight workers waiting, while the same files passed in the foreground in 11 s; with stdin closed (`< /dev/null`) `test_sweep_listing.py` still printed nothing in 280 s. Investigate that file before the full suite is a gate.

**Blocked by:** None

**Status:** ready-for-agent

**Acceptance criteria:**

- [x] `python3.12 tests/run_tests.py -j 2 test_daemon.py test_startup.py` prints the line of the faster file before the line of the slower one, whatever the order on the command line.
  > 2026-12-05 10:43+0100 `tests/run_tests.py` collects with `as_completed`; `test_run_tests.py::test_faster_file_prints_before_slower_one_whatever_the_command_line_order` passes (failed before the edit).
- [x] A failing test file prints its line starting with `FAIL`, then its full output, and the run ends with the `K of N files failed` line and exit code 1.
  > 2026-12-05 10:43+0100 `test_failing_file_prints_fail_line_then_output_and_the_summary` passes: FAIL line, output, `1 of 2 files failed`, exit 1.
- [x] A run where every file passes ends with `all N files passed` and exit code 0.
  > 2026-12-05 10:43+0100 `test_all_passing_ends_with_summary_and_exit_0` passes: `all 2 files passed`, exit 0.
- [x] A run with no file arguments reports N equal to the number of `test_*.py` files under `tests/`.
  > 2026-12-05 10:43+0100 Names come from the same `test_*.py` glob as before; it yields 75 files, equal to `find tests -name 'test_*.py' | wc -l` (75).
- [x] Documentation: `rg -n 'as soon as that file finishes' AGENTS.md` finds the test-run line.
  > 2026-12-05 10:43+0100 `rg -n 'as soon as that file finishes' AGENTS.md` finds line 9.

> Acceptance criteria gate: passed 2026-12-05 10:44+0100
> Agentic self-review gate: passed 2026-12-05 10:44+0100
> Visual design gate: no-ui 2026-12-05 10:44+0100
