# 23: Daemon start prunes the keyword index in time that grows with sessions, not messages

**What to build:** `recover()` at daemon start finds the stale sessions of the keyword index without reading every message document. Today `keyword.keep_only` runs an all-documents search and fetches every document to collect the session ids it holds, so the cost follows the number of messages. The daemon accepts no request until `recover()` returns, and it exits when idle, so every cold start pays that scan even when nothing is stale. After this ticket the start reads one small list of session ids and the cost follows the number of sessions. The user outcome: the first search after a long idle no longer waits on fetching every message document of a five-year archive.

**How to build:**

- Record the session ids the keyword index holds in a small file in the data directory, `keyword-sids.json` (a JSON list of session id strings; the design names it), kept in step with the index by the functions that write it: `replace_sessions` (and so `replace_session`), `delete_session` and `keep_only`. A write that would not change the list (every id of `replace_sessions` already listed, a `delete_session` of an id not listed) does not rewrite the file, so a Stop hook on a known session costs no file write.
- Write order keeps the file a superset of the index after any crash: a session id is added to the file before the commit that makes its documents visible, and removed after the commit that deletes its documents. A superset costs one `delete_documents` call that matches nothing; a subset would hide a stale session forever, so the file never lacks a session the index holds.
- A write to the file is atomic (a stop or a kill leaves the old file or the new one), the same temp-file-and-`os.replace` way the other small state files of the data directory are written (`keyword.py` cannot import `indexer`, which imports it, so it carries its own few lines or the helper moves to `core/`), and happens under the daemon's writing lock that the callers of the index write already hold (`index_session`, `index_group` and `remove_session` run under it). `keep_only` from `recover()` runs before the daemon listens, so it has no concurrent writer; a `keep_only` called while the daemon serves would need the lock.
- Crash tests follow the repo's seam: `SESSION_RECALL_TEST_CRASH=<point>` makes the code call `os._exit(9)` at that point, and the test runs the pass in a subprocess. The points are `sids-before-commit` (after the file write, before the commit of `replace_sessions` or `keep_only`) and `commit-before-sids` (after the commit of a deletion, before the file write that removes the id).
- The file is never created from a partial list: a writer that finds the file absent or unreadable while the index holds documents leaves it absent, and `keep_only` rebuilds it by the scan. A writer creates the file only when the index has no documents yet (a new install or an empty index), where the ids it writes are all the index will hold. Without this, the first Stop hook after the upgrade (or any pass when `recover()` returned before `keep_only` because `sessions.json` was unreadable) would write a file that lacks the old sessions, and the sessions missing from it could never be pruned.
- `keep_only` takes the held ids from the file. When the file is absent, unreadable or not a list of strings it falls back to the full scan once, writes the file from the result, and carries on, so a lost or corrupt file heals itself. A keyword index that does not exist yet still returns at once.
- When no held id is outside the wanted ids, `keep_only` opens no writer and commits nothing, as today. The wanted ids may include sessions not indexed yet; that is not stale.
- Sessions indexed before this ticket have no entry: the first `keep_only` after the upgrade finds no file, scans once, and writes it. The upgrade needs no setup rerun.
- The shortcut note in the `keep_only` docstring is removed; the full scan stays only as the repair path, with its own one-line shortcut note naming the limit (cost grows with documents) and when it matters (a missing file on a large index).
- Documentation: design section 3 (Keyword index) and section 8 (Storage) already name the file and the write order; add `keyword-sids.json` to the data-folder listing in section 8, and keep the code to what those two sections say.

**Blocked by:** None

**Status:** ready-for-agent

**Acceptance criteria:**

- [x] After a daemon start on an index of 1,000 sessions with no stale session, `keep_only` has not run the all-documents search and has not fetched any document (asserted by patching the search and document fetch to fail).
  > 2026-12-04 13:58+0100 KeepOnlyTest.test_a_start_with_no_stale_session_scans_no_document: 1,000 sessions, `_scan` patched to raise, passes
- [x] A session removed from the wanted ids has its documents deleted at the next `keep_only`, and the file no longer lists it.
  > 2026-12-04 13:58+0100 KeepOnlyTest.test_a_removed_session_loses_its_documents_and_its_entry passes
- [x] A session that is wanted but not yet indexed does not trigger a writer or a commit.
  > 2026-12-04 13:58+0100 KeepOnlyTest.test_a_wanted_session_not_indexed_yet_opens_no_writer_and_commits_nothing: `Index.writer` patched to raise, passes
- [x] With the file deleted, `keep_only` still deletes the stale sessions (one full scan), rewrites the file, and a second call does no scan.
  > 2026-12-04 13:58+0100 KeepOnlyTest.test_a_missing_file_costs_one_scan_and_is_rebuilt: scan count 1 after two calls
- [x] With the file holding garbage, the result equals the result of the missing-file case.
  > 2026-12-04 13:58+0100 KeepOnlyTest.test_a_garbage_file_gives_the_result_of_a_missing_file: three garbage forms equal the missing case
- [x] A pass killed at `sids-before-commit` (crash seam) leaves a file that lists a session the index lacks; the next `keep_only` completes without error and the index is unchanged.
  > 2026-12-04 13:58+0100 CrashTest.test_a_kill_after_the_file_write_and_before_the_commit_leaves_an_extra_id: subprocess exit 9, file lists s2, next keep_only clean
- [x] A pass killed at `commit-before-sids` (crash seam) leaves the file listing the deleted session; the next `keep_only` completes without error and drops it from the file.
  > 2026-12-04 13:58+0100 CrashTest (keep_only and delete_session variants) at `commit-before-sids`: file keeps deleted id, next keep_only drops it
- [x] After `replace_session` for a new session the file lists it; after `delete_session` the file does not.
  > 2026-12-04 13:58+0100 ListTest.test_the_file_lists_a_replaced_session_and_drops_a_deleted_one passes
- [x] With the file absent and an index that holds documents, `replace_session` for a new session leaves the file absent; the next `keep_only` scans once and writes a file that lists the old sessions and the new one.
  > 2026-12-04 13:58+0100 ListTest.test_a_missing_file_stays_missing_while_the_index_holds_documents: keep_only then lists old and new
- [x] `replace_session` for a session already listed, and `delete_session` for a session not listed, do not write the file (asserted by counting writes).
  > 2026-12-04 13:58+0100 ListTest.test_a_write_that_changes_nothing_does_not_write_the_file: `_write_sids` not called
- [x] Every session id found by the full scan of an index built by the old code ends up in the file after the first `keep_only` (upgrade path).
  > 2026-12-04 13:58+0100 KeepOnlyTest.test_an_index_built_before_the_file_existed_lists_every_session_after_one_start passes
- [x] Search, indexing and `status` results on a fixture set are unchanged by the file.
  > 2026-12-04 13:59+0100 Search, indexing and status fixtures (test_keyword_search.py, test_mirror_index.py, test_daemon.py) run with the file now written on every index write and pass unchanged; full `tests/run_tests.py` green (test_summaries.py timing test flaked once under load, green on two reruns)
- [x] Absence check: `rg -n 'all_query' src/session_recall/index/keyword.py` finds the query only inside the repair path, not on the normal `keep_only` path.
  > 2026-12-04 13:58+0100 `rg -n all_query keyword.py` finds it only in `_scan`; KeepOnlyTest.test_the_normal_path_has_no_all_documents_query passes
- [x] Absence check: the docstring of `keep_only` no longer contains `~1M messages`.
  > 2026-12-04 13:58+0100 `rg '1M messages' keyword.py` finds nothing; same test asserts it

> Acceptance criteria gate: passed 2026-12-04 13:59+0100
> Agentic self-review gate: passed 2026-12-04 13:59+0100
> Visual design gate: no-ui 2026-12-04 13:59+0100
