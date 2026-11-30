# 04: Daemon

**What to build:** A single per-user daemon owns every write and serves the skill's search and index requests over a unix socket on macOS and Linux and a token-checked localhost TCP port on Windows. It survives crashes and idle exits without user action, and it never leaves a half-written session behind (design section 8, Daemon and Storage).

**Blocked by:** 03 (Keyword index and explicit keyword search)

**Status:** ready-for-agent

**Acceptance criteria:**

- [x] Explicit search and index go through the daemon. On macOS and Linux it uses a socket created with mode 0600 in the data folder `~/.claude/session-recall/`. When that path exceeds the socket path limit (104 bytes on macOS, 108 on Linux), the socket goes into a private folder: `$XDG_RUNTIME_DIR/session-recall/` on Linux when that variable is set, otherwise `session-recall-<uid>/` under the system temp folder, created with mode 0700. The daemon and the hooks use that folder only when its owner is the user and its mode is exactly 0700; a folder owned by another user or with any group or other permission bit is refused, and no prompt is sent. The fallback test sets `SESSION_RECALL_DATA` to a temp data folder whose path is long enough to push the socket past the limit.
  > 2026-12-02 04:10+0100 ipc.socket_path/_private_dir pick the data-folder socket or the 0700 private folder; daemon.listen binds under umask 0o177 + chmod 0600; tests/test_daemon.py AddressTest (mode 0600, long-path fallback, XDG on Linux, 0755 folder refused) and the whole suite's skill calls pass through the daemon.
- [x] On Windows the daemon listens on `127.0.0.1` on a free port and writes the port and a random 32-byte token to `~/.claude/session-recall/daemon.json`. A request with no token or a wrong token gets its connection dropped and no answer.
  > 2026-12-02 04:10+0100 Daemon.listen in TCP mode binds 127.0.0.1:0, writes port + os.urandom(32).hex() token to daemon.json (0600); Daemon.serve closes without reply on a missing or wrong token (hmac.compare_digest); TcpTest covers no token, wrong token, right token (forced via SESSION_RECALL_TEST_TCP=1; Windows uses the same path).
- [x] A hook that cannot connect starts the daemon in the background under a lock on `daemon.lock` (`fcntl.flock`, or `msvcrt.locking` on Windows) and injects nothing that turn. Two hooks starting at once give one daemon, and a leftover socket file or `daemon.json` from a killed daemon does not block the restart.
  > 2026-12-02 04:10+0100 The daemon holds daemon.lock for its lifetime (fcntl.flock / msvcrt.locking, daemon.acquire_lock) and hook.py calls ipc.ensure(wait=False), which spawns it detached and injects nothing; StartTest covers hook start, two concurrent hooks giving one daemon, and a leftover daemon.sock / daemon.json after SIGKILL.
- [x] The daemon reports its plugin version. A hook that finds a daemon of another version tells it to exit, starts the daemon of its own version, and injects nothing that turn. A test starts a daemon reporting an older version, calls a hook, and finds one daemon of the hook's version running and no injection.
  > 2026-12-02 04:10+0100 ipc.version reads plugin.json; ipc.ensure sends `exit` to a daemon of another version and spawns a new one; test_daemon_of_another_version_is_replaced_and_the_hook_injects_nothing starts a 0.0.1 daemon, runs the hook, finds one daemon of the plugin version and empty hook output.
- [x] The daemon exits after 60 minutes with no queries and an empty queue. The 60-minute idle timer is a plugin config value, so tests can shorten it.
  > 2026-12-02 04:10+0100 config DEFAULTS daemon_idle_minutes=60; Daemon.idle/run exit when no query arrived for that long and no index is pending; IdleTest sets 0.03 in config.json and sees the daemon and socket gone.
- [x] The daemon is the only writer. Each write goes to a temp file and is swapped in with `os.replace`. A new session first gets its index in `sessions.json`; then the daemon writes mirror, tree, vectors (when any were made), the keyword index commit, and `meta.json` last, which marks the session complete.
  > 2026-12-02 04:10+0100 Every write in indexer goes through _write (temp file + os.replace), sessions.json first, meta.json last; only the daemon calls indexer (cli.py is a thin client), and Daemon.index serialises writes under one lock.
- [x] At startup the daemon deletes session folders without `meta.json`, and vector ids and keyword documents whose session is not in `sessions.json`. A session folder with no meta, left by a killed write, is gone after restart, and the session is indexed again with its `sessions.json` entry reused. A kill after the keyword commit and before meta, then a restart, leaves exactly one keyword document per message. At startup the daemon also deletes every `pending/*.running`; a leftover `.running` from a killed daemon is gone after the restart (ticket 13 tests the Stop hook then exiting at once).
  > 2026-12-02 04:10+0100 daemon.recover (run before listening) removes pending/*.running, session folders without meta.json, keyword docs (keyword.keep_only) and vector rows (vectors.prune) of sessions absent from sessions.json; RecoveryTest covers each, including a kill before meta.json (SESSION_RECALL_TEST_CRASH=before-meta) with sessions.json entry reused and exactly 2 keyword docs after reindex.

> Acceptance criteria gate: passed 2026-12-02 04:12+0100
> Agentic self-review gate: passed 2026-12-02 04:12+0100
> Visual design gate: no-ui 2026-12-02 04:12+0100
