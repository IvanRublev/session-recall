# 25: Daemon start prunes the vector segments without loading their ids

**What to build:** `recover()` at daemon start drops the vector rows of sessions that left `sessions.json` without loading every segment's id array. Today `vectors.prune` loads the whole id array of every segment on every start, even when no session left, so the cost follows the number of chunks, and the daemon accepts no request until `recover()` returns. After this ticket each segment carries a small list of the session indexes it holds, the start reads those lists, and it loads the ids of a segment only when the list names a session that is no longer in `sessions.json`. The start then reads one small file per segment, so its cost follows the number of segments, not the number of rows. The user outcome: the first search after a long idle no longer waits on loading the id array of every segment of a five-year archive, together with tickets 23 and 24.

**How to build:**

- Record the distinct session indexes of each segment in a small file next to it, `chunks-NNN.owners.json` (a JSON list of integers), kept in step with the segment by the functions that write it: `_write` (so `append`, `compact` and `hand_off`) and `_keep_rows` (so `prune` and `hand_off` with `move`). The segment listing does not count an owners file as a segment; a segment counts once its ids file exists, as today.
- Write order keeps the file a superset of the segment after any crash: the owners file is swapped in before the ids file of a new segment, and after a rewrite that drops rows the exact list is written after the swap, so a crash leaves the older, larger list. A superset costs one load of that segment, which then rewrites the exact list; a subset would hide a stale session forever, so the file never lacks a session index the segment holds.
- A write to the file is atomic (temp file and `os.replace`, as the segment files are).
- `prune` reads the owners file of each segment. When every listed index belongs to a session in `sessions.json` (the wanted set) it skips the segment without loading its ids; otherwise it loads the ids once, drops the rows of the sessions outside `sessions.json` as today, and leaves the exact list behind. The exact list is written whenever `prune` loaded the ids, including when no row is dropped (`_keep_rows` returns early when every row is kept, so the list write cannot live only after its rewrite): a list that was a superset after a crash, or a missing or corrupt one, must not make every later start load that segment again. A list that already equals the exact one is not rewritten. A segment whose owners file is absent, unreadable, or not a list of integers is loaded once and gets an exact file, so a lost or corrupt file heals itself.
- One helper computes the distinct session indexes of an ids array (the first column, read the way `prune` reads it today), and `_write`, `_keep_rows` and `prune` all use it. Another helper reads an owners file and returns None for an absent, unreadable or invalid one. Another loads an ids file for `prune` and `_keep_rows`; these three are the test seams: the tests patch the ids loader to fail or to count, and the owners reader to fail for search.
- Lock: `append` (from `Daemon.store`), `compact` and `prune` (from the sweep and `indexer.remove_session`) and `hand_off` run under the daemon's writing lock, as today, so the owners writes need no lock of their own; `recover()` runs before the daemon listens, so its `prune` has no concurrent writer. The segments `remove_session` rewrites get exact lists; its `prune` no longer loads a segment that holds no removed session.
- A segment written before this ticket has no file: the first `prune` after the upgrade loads it, writes the file, and needs no setup rerun.
- `compact` removes the owners file together with each segment file it deletes (an empty segment, a small segment it repacked), after the ids file, so a crash leaves at worst an owners file with no ids file; the repacked segments get their files from `_write`.
- `compact` also deletes the leftovers of a write that crashed before its ids swap: an owners file with no ids file next to it, and the `chunks-NNN.npy` of the same number. The ids file marks a segment, as in `_segments`, so a vectors file or owners file without one is not a segment and holds no row search can reach; `_write` would overwrite them on a number reuse anyway. Compact finds them by listing the `chunks-*.owners.json` and `chunks-*.npy` names of the folder and checking each number against the segments found, and it runs under the writing lock, so no write is in flight.
- Crash tests follow the repo's seam: `SESSION_RECALL_TEST_CRASH=<point>` makes the code call `os._exit(9)` at that point, and the test runs the write in a subprocess. The points are `owners-before-ids` (in `_write`, after the owners swap and before the ids swap) and `rewrite-before-owners` (in `_keep_rows`, after the ids swap and before the exact list).
- Search (`scores`, `message_scores`), `lines_of`, `has_rows` and `hand_off` give the same results as before and do not read the owners files.
- Documentation: design section 8 (Storage, the vector segments) names the file and its write order.

**Blocked by:** 21 (Vector search memory-mapped); 23 (Daemon start prunes the keyword index), for the `recover()` criterion only

**Status:** ready-for-agent

**Acceptance criteria:**

- [ ] On 66 segments whose sessions are all in `sessions.json`, `prune` loads no ids file (asserted by patching the ids load to fail).
- [ ] With one session index removed from `sessions.json`, `prune` drops that session's rows from every segment that held them, rewrites only those segments, and leaves the files of every other segment byte-identical.
- [ ] After that `prune`, each rewritten segment's owners file lists exactly the session indexes it still holds.
- [ ] With one segment's owners file deleted, `prune` loads that segment's ids once and writes an exact file; a second `prune` loads no ids file.
- [ ] With one owners file holding garbage (not JSON, or a list with a string), the result equals the missing-file case.
- [ ] After `append` of 100,000 rows with `segment_rows` 32,768, every new segment has an owners file listing exactly the session indexes in its rows.
- [ ] After `compact` repacks small segments, the repacked segments have owners files and no owners file remains for a deleted segment.
- [ ] After `hand_off` with `move`, the destination segment's owners file lists the destination session, and a following `prune` leaves the segments' rows equal to what the old `prune` leaves on the same fixture.
- [ ] A kill at `owners-before-ids` (crash seam) leaves a state the next `prune` completes without error, with no row lost or duplicated, and the next `append` reuses that segment number and ends with an owners file that lists exactly its rows.
- [ ] A kill at `rewrite-before-owners` (crash seam) leaves a larger list; the next `prune`, whose wanted set holds every session the segment still has, completes without error, rewrites no segment file, leaves the exact list, and the `prune` after that loads no ids file.
- [ ] After `indexer.remove_session` of a session held by 2 of 66 segments, only those 2 segments' ids are loaded and rewritten, and their owners files list exactly what they still hold.
- [ ] `recover()` on an archive with no stale session, with the all-documents search of ticket 23 and the ids loader of this ticket both patched to fail, returns without error.
- [ ] An owners file with no ids file next to it is not counted as a segment by `exists` or by search.
- [ ] Search and `status` results on a fixture are unchanged by the files.
- [ ] A fixture with an owners file and a vectors file of one number but no ids file, next to intact segments: after `compact` neither of the two files remains, and every intact segment, with its owners file, is unchanged (no segment is lost).
- [ ] Absence check: after `compact` and `prune` on a fixture that includes a crashed write (the `owners-before-ids` state), no `chunks-*.owners.json` or `chunks-*.npy` exists whose `chunks-*.ids.npy` is absent.
