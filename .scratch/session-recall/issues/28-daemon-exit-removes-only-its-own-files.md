# 28: Daemon exit removes only the files it created

**What to build:** A daemon that exits deletes its socket, `daemon.json` and `daemon.pid` only when they are still the files it created, so it never removes a file that a later daemon or another tool put at the same path. The user outcome: a live daemon keeps its socket and pid file when an older daemon exits.

**How to build:**

Daemon exit, behaviour:

- When the daemon starts listening, it remembers which file system object each file it creates is: for the unix socket (or, in TCP mode, for `daemon.json`) it reads the device number and inode number of the file right after creating it. For the unix socket that is after the bind and the chmod to 0600; for `daemon.json` that is after the write that swaps the file in.
- On exit, after the listener is closed, the daemon walks the files it remembered. A file is deleted only when the object now at its path has the same device and inode as the remembered one. A path with a different object (another daemon's socket, `daemon.json` or any other file) is left untouched, and a path that no longer exists is skipped without an error. The order of the other exit steps is unchanged.
- The pid file holds the daemon's own process id as text, written at startup. At the end of `main`, after the daemon has run and exited, the daemon deletes the pid file only when its text still equals its own process id; a pid file holding another id stays, and a missing pid file is skipped without an error.
- Removing a stale socket just before binding stays as it is: the lock on `daemon.lock` guarantees nobody serves it, and its job is to clear a socket left by a killed daemon.
- How another daemon's file looks to the check: a socket or pid file written by another daemon is a new file, so it has another inode; `daemon.json` is written to a temporary name and swapped in with `os.replace`, which also gives a new inode. A test must replace the file the same way (delete and create, or write elsewhere and `os.replace`); rewriting the text in place keeps the inode and models nothing.

Tests, behaviour (three new tests in a class of the daemon test file):

- Setup: start a daemon through the hook, replace its files as described above, stop it with SIGTERM, wait until no daemon process for the data folder is listed, then read the files.
- Socket and pid file replaced: the socket path holds a regular file with text `other socket` and the pid file holds `999999`; after the stop, both files still hold that text.
- `daemon.json` replaced: the daemon runs in TCP mode (`SESSION_RECALL_TEST_TCP=1`), the file is replaced through `os.replace` with text `other port`; after the stop it still holds that text.
- Own files: with nothing replaced, after the stop neither the socket nor the pid file exists.

Documentation: the Daemon paragraph of the design (section 8, Runtime and storage, where a leftover socket file or `daemon.json` from a crash is said not to count as running) and of the spec (the Daemon bullet) say that at exit the daemon deletes its socket (or `daemon.json`) and `daemon.pid` only when they are still its own, and name `daemon.pid`, which no doc mentions today.

Running the tests on the dev machine: they need the Python that built the cached `tantivy` copy, `/usr/local/opt/python@3.12/bin/python3.12 tests/run_tests.py` (the default asdf `python3` is 3.15 and the test daemons then die on `import tantivy`).

**Blocked by:** None

**Status:** ready-for-agent

**Acceptance criteria:**

- [x] With the socket replaced by a regular file and the pid file holding `999999`, a daemon stopped with SIGTERM leaves both files with their content.
  > 2026-12-05 10:46+0100 daemon.py exit loop and main unlink only on matching identity/pid text; test_daemon_leaves_a_socket_and_pid_file_that_are_not_its_own passes
- [x] A `daemon.json` replaced through `os.replace` survives the exit of a TCP-mode daemon.
  > 2026-12-05 10:46+0100 serving.py records identity after write_private's os.replace; test_daemon_leaves_a_daemon_json_that_is_not_its_own passes in TCP mode
- [x] A daemon stopped with its own files in place removes its socket and its pid file.
  > 2026-12-05 10:46+0100 test_daemon_removes_its_own_socket_and_pid_file passes
- [x] The first two tests fail against the daemon before this change (checked once, by running them before the edit).
  > 2026-12-05 10:46+0100 the two foreign-file tests failed (files removed) when run before the edit
- [x] A socket file left by a killed daemon still does not block the restart: `test_leftover_socket_file_from_a_killed_daemon_does_not_block_the_restart` passes.
  > 2026-12-05 10:46+0100 test_leftover_socket_file_from_a_killed_daemon_does_not_block_the_restart passes; stale-socket unlink before bind unchanged
- [x] `test_daemon.py` and `test_serving.py` pass under Python 3.12 with stdin closed.
  > 2026-12-05 10:46+0100 python3.12 tests/run_tests.py test_daemon.py and test_serving.py pass with stdin closed
- [x] Documentation: `rg -n 'still its own' docs/session-recall-design.md docs/session-recall-spec.md` finds the sentence in both files.
  > 2026-12-05 10:46+0100 design section 8 and spec Daemon bullet carry 'still its own' sentence
- [x] Documentation: `rg -n 'daemon\.pid' docs/session-recall-design.md docs/session-recall-spec.md` finds the pid file in both files.
  > 2026-12-05 10:46+0100 the same sentence names daemon.pid in both docs

> Acceptance criteria gate: passed 2026-12-05 10:46+0100
> Agentic self-review gate: passed 2026-12-05 10:46+0100
> Visual design gate: no-ui 2026-12-05 10:46+0100
