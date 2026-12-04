# 24: The sweep's cost follows the number of JSONL files, not sessions times project folders

**What to build:** A sweep over an archive where nothing changed lists the JSONL files once, stats each once, and does no further lookup per indexed session. Today every indexed session is looked up again by a glob over all project folders, and the sweep reads the `meta.json` of every session twice more (the gone check and `collect_stopped`), so the cost grows with sessions times project folders and the sweep that should be a quiet safety net becomes the daemon's heaviest background work on a long history. What remains is the number of JSONL files plus one ids-header read per vector segment, which the `compact` row count makes on every sweep; this ticket adds no bookkeeping for that read. The user outcome: the daemon stays light on a five-year archive, and the Stop hook is not held up behind a sweep.

**How to build:**

- Lookup: one function, `indexer.list_jsonl()` (the sorted `projects_dir().glob("*/*.jsonl")`), makes the listing for the sweep and for `requeue_wanted`, and it is the seam the glob-count criteria count. The sweep takes one listing of the JSONL files inside the writing lock, in the block that decides which sessions are gone and prunes the skip record, builds one map from session id to JSONL path out of it, and feeds the same listing to the per-session loop that follows, and passes the path to the unchanged check (`indexer.unchanged`, and the `_same` that `prepare` also calls), to the parse, and through `Daemon.index_low`, `Daemon.queue`, `Daemon.schedule` and `indexer.messages_of` (the re-index path), each taking the path as an optional argument, so no per-session search by id runs during the sweep and no sweep calls `indexer.find_jsonl` for an unchanged, changed or gone session. A fork rebuild (`_hand_off`, `taken` in `finish`) looks its fork up by id, once per rebuilt fork, a cost that follows changes, not the number of sessions. A path that no longer exists raises `SessionNotFound` from `messages_of` and `schedule`, as `find_jsonl` does, so a file deleted between the listing and its turn is skipped without a logged traceback. When two project folders hold a JSONL with one stem, the map keeps the first in sorted path order, the file `find_jsonl` picks, so the sweep does not index the two paths in turn. The prune of the skip record uses the stems of the same listing, not a second glob. The single-session paths (the Stop hook, `index <session-id>`) keep finding a JSONL by id.
- The decision stays per session and fresh: at each session's turn the JSONL is stat-ed and compared with the mtime and size in its `meta.json`; the listed path is also compared with the `jsonl` path in its `meta.json`, and a differing path counts as changed (a moved file keeps its mtime and size, so without the path it would read as unchanged), so the session is indexed again and its `meta.json` gets the new path. A file that changed after the listing but before its turn is indexed in this sweep. A JSONL created after the listing waits for the next sweep. A JSONL deleted between the listing and its turn is skipped without an error, as today.
- Gone check: a session is gone when its folder name has no JSONL stem in the same listing; no `meta.json` is opened for this check. A session folder with no `meta.json` is not gone (one `exists()` stat per folder absent from the listing, no read). A session whose JSONL moved to another project folder is not gone: the next pass indexes it from the new path. The guards stay: an unmounted projects folder removes nothing.
- `collect_stopped`: it examines only sessions whose `meta.json` was last written after setup finished (a session indexed before then cannot have a last prompt after it), (at or after the finish time, so a coarse file-system clock cannot hide a session), so a session older than the setup cutoff costs one stat and no JSON read: neither its `meta.json` nor its `tree.json` is opened. The set of sessions it adds to the stopped map equals the set a check of every session adds.
- `requeue_wanted` (it runs at daemon start, with `want`, not in the sweep): it reads the wanted map once for the whole loop, not once per entry; `queue_wanted` takes the entry from its caller's map instead of reading `wanted.json` again. At start it also gets the paths of the wanted sessions from one listing of the JSONL files, so N wanted entries cost one glob over the projects folder, not N, and passes each path into `queue_wanted`, `schedule` and `messages_of` as the sweep does.
- Sweep results do not change: which sessions are indexed, removed, skipped or queued for a summary, and the skip record, equal what the sweep produced before this ticket for the same files, except that a session whose JSONL moved to another project folder is no longer removed (see the gone check).

**Blocked by:** 22 (Status counts noninformative skipped sessions)

**Status:** ready-for-agent

**Acceptance criteria:**

- [x] A sweep over 10 indexed unchanged sessions and a sweep over 50 indexed unchanged sessions run the same number of globs over the projects folder (asserted by counting the calls of `indexer.list_jsonl`, which is 1 per sweep), and neither calls `indexer.find_jsonl`.
  > 2026-12-04 13:59+0100 test_a_sweep_lists_the_jsonl_files_once_however_many_sessions_it_holds counts list_jsonl (1 for 10 and for 50 sessions) with find_jsonl patched to raise.
- [x] A session indexed by a Stop hook after the sweep begins and before the sweep takes the lock for its listing is not removed (the hook's indexing runs between sweep start and the locked listing).
  > 2026-12-04 13:59+0100 test_a_session_indexed_after_the_sweep_began_and_before_its_locked_listing_is_not_removed; the listing is taken inside the writing lock in `Daemon.sweep`.
- [x] A session folder with no `meta.json` and no JSONL in the listing is left in place, and the sweep's result for it equals the old sweep's.
  > 2026-12-04 13:59+0100 test_a_session_folder_with_no_meta_json_and_no_jsonl_stays; the gone check needs `meta.json` to exist.
- [x] A sweep over unchanged sessions re-indexes none of them and writes no `meta.json`.
  > 2026-12-04 13:59+0100 test_a_sweep_over_unchanged_sessions_indexes_none_and_writes_no_meta_json (Pool.prepare patched to fail, meta.json mtimes equal).
- [x] A JSONL that gained a line before its turn in the sweep is re-indexed by that sweep, and `indexer.find_jsonl` patched to raise is not reached (on a fixture with no forks).
  > 2026-12-04 13:59+0100 test_a_jsonl_that_gained_a_line_before_its_turn_is_indexed_by_that_sweep, run with find_jsonl patched to raise.
- [x] A JSONL created after the sweep's listing is not indexed by that sweep and is indexed by the next one.
  > 2026-12-04 13:59+0100 test_a_jsonl_created_after_the_listing_waits_for_the_next_sweep.
- [x] A JSONL deleted after the listing and before its turn is skipped; the sweep finishes with no traceback logged and the session is removed by the next sweep.
  > 2026-12-04 13:59+0100 test_a_jsonl_deleted_after_the_listing_is_skipped_without_a_traceback_and_removed_by_the_next_sweep (print_exc and print_exception not called).
- [x] A session whose JSONL was deleted is removed with its index documents, its vectors and its skip record, as before.
  > 2026-12-04 13:59+0100 test_a_deleted_jsonl_removes_its_session_with_documents_and_skip_record.
- [x] A session whose JSONL moved to another project folder is not removed and is indexed again from the new path with its session id unchanged.
  > 2026-12-04 13:59+0100 test_a_jsonl_moved_to_another_project_folder_is_kept_and_indexed_from_the_new_path (sessions.json unchanged).
- [x] After a sweep over a moved JSONL, its `meta.json` holds the new path and `collect_stopped` stats the new path without error.
  > 2026-12-04 13:59+0100 Same test: meta.json holds the new path and collect_stopped runs without error.
- [x] Deciding which sessions are gone opens no `meta.json` (asserted by counting reads in that step, on a sweep where no session is gone: zero). The removal of a gone session reads what it read before.
  > 2026-12-04 13:59+0100 test_deciding_which_sessions_are_gone_opens_no_meta_json: zero meta.json reads with unchanged and collect_stopped patched out.
- [x] Two JSONLs with one stem in two project folders: the sweep indexes the one `find_jsonl` returns, and the next sweep re-indexes nothing.
  > 2026-12-04 13:59+0100 test_two_jsonls_with_one_stem_index_the_one_find_jsonl_returns_and_the_next_sweep_changes_nothing (`by_stem` keeps the first sorted path).
- [x] With the projects folder missing the sweep removes no session.
  > 2026-12-04 13:59+0100 test_a_missing_projects_folder_removes_no_session.
- [x] On a fixture with sessions indexed before and after the setup cutoff, `collect_stopped` adds exactly the sessions a full check adds, and opens neither `meta.json` nor `tree.json` of a session whose `meta.json` was written before the cutoff.
  > 2026-12-04 13:59+0100 test_collect_stopped_adds_what_a_full_check_adds_and_opens_nothing_of_a_session_written_before_setup (meta.json stat-ed against the cutoff; no read of the early session).
- [x] `requeue_wanted` over a wanted map of 20 sessions, each with messages still to embed, reads `wanted.json` once (asserted by counting reads).
  > 2026-12-04 13:59+0100 test_requeue_wanted_reads_the_wanted_map_and_lists_the_jsonl_files_once: read_wanted called once for 20 entries.
- [x] `requeue_wanted` over 20 wanted sessions calls `indexer.list_jsonl` once, and `indexer.find_jsonl` patched to raise is not reached.
  > 2026-12-04 13:59+0100 Same test: list_jsonl called once, find_jsonl patched to raise, schedule receives each listed path.
- [x] On a fixture of indexed, skipped, deleted and new sessions, the sweep's resulting `sessions/` folders, `skipped.json` and stopped map equal those produced by the sweep before this ticket, apart from a moved JSONL's session (kept, not removed).
  > 2026-12-04 13:59+0100 test_the_sweep_leaves_the_same_state_as_before_on_indexed_skipped_deleted_and_new_sessions; moved-file case in the moved test.
- [x] Absence check: during a sweep over a fixture with no forks, `indexer.find_jsonl` patched to raise is never reached.
  > 2026-12-04 13:59+0100 Every sweep test runs with find_jsonl patched to raise via counted_sweep (no forks); the full suite passes except one load-dependent flake of test_summaries that passes alone.

> Acceptance criteria gate: passed 2026-12-04 14:01+0100
> Agentic self-review gate: passed 2026-12-04 14:01+0100
> Visual design gate: no-ui 2026-12-04 14:01+0100
