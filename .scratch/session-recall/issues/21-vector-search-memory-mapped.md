# 21: Vector search reads memory-mapped segments, so the vectors take at most about 100 MB of RAM

**What to build:** The daemon stops holding every vector in one array. A search reads the vector segments as memory-mapped files, one segment at a time, so the pages load on demand and the operating system can evict them, and the resident vector data of a search stays at one segment, about 100 MB, however large the index grows. The user outcome: the daemon stays small on a machine with a long history, and search results are the same as before.

**How to build:**

- Segment size: `segment_rows` in `config.json`, default 32768 (32,768 rows × 768 float32 values = about 100 MB). `vectors.append` writes a batch of more than `segment_rows` rows as several segments of at most that size.
- Search: `vectors.scores` and `vectors.message_scores` loop over the segments. For each, `numpy.load(path, mmap_mode="r")`, `rows @ query` over the segment (in slices of `segment_rows` for a segment from an older version that has more rows), the best chunk cosine per session merged into the running result, then the map is released (the reference is dropped) before the next segment opens and before the function returns. `message_scores` scores only the rows of its session, picked by the id array. The result equals the result of the single stacked matrix.
- The `_loaded` cache and `_all()` (the stacked matrix of every segment) are removed. The ids of a segment are loaded with the segment and dropped with it.
- Compaction: `vectors.compact` still deletes segments left empty by pruning. A segment is small when it has fewer than `segment_rows` rows. `max_segments` (64) now counts the small segments only, and when more than `max_segments` are small, compaction reads the rows of all small segments in number order and writes them again as full segments of exactly `segment_rows` rows plus one last segment with the remainder, then deletes the small segments it read. Full segments are never read or rewritten, so the total number of segments is unlimited and grows with the index; only the number of small ones is bounded. Repacking, not pairwise merging, because 65 segments of 20,000 rows have no two neighbours that fit together in `segment_rows` rows. The new segments are written before the old ones are deleted, as today, and compaction holds one output segment (about 100 MB) in memory at a time.
- Windows: no map of a segment is open outside a search, so `os.replace` in `_write`, `compact`, `prune`, `hand_off` and `_keep_rows` never meets a mapped file.
- `prune`, `hand_off` and `_keep_rows` keep reading one segment at a time with `numpy.load`; a segment is at most about 100 MB, so none of them holds more than one.
- Documentation: design section 8 (Storage: the `segment_rows` line, the compaction sentence and the "Vector search memory" paragraph) and the numpy row of the dependency table; the spec's story 65 and the Vector store entry (both already updated with this ticket's text); README, in the feature list (next to "Hybrid search"), one line: vector search reads memory-mapped files and uses at most about 100 MB of RAM.

**Blocked by:** 06 (Vectors on the go)

**Status:** ready-for-agent

**Acceptance criteria:**

- [x] The ranking is unchanged: for a store of several segments, `scores` and `message_scores` return the same values as a reference that stacks the segments and multiplies once (test with 5 segments of different sizes, with the same session in several segments), and the ticket 06 and ticket 10 tests pass unchanged.
  > 2026-12-03 01:37+0100 tests/test_vector_store.py MemoryMappedSearchTest.test_scores_and_message_scores_equal_the_stacked_matrix_over_segments_of_different_sizes (5 segments, shared sessions) passes; test_vector_store, test_fork_hand_off, test_explicit_scope, test_vector_daemon pass unchanged.
- [x] No search stacks the segments: a test that patches `numpy.concatenate` to fail while `scores` and `message_scores` run passes, and `rg -n '_loaded|def _all' src/session_recall/` finds nothing.
  > 2026-12-03 01:37+0100 test_no_search_stacks_the_segments patches numpy.concatenate to raise and passes; `rg -n '_loaded|def _all' src/session_recall/` finds nothing.
- [x] No search holds more than one segment: a test with a stub that records each `numpy.load(..., mmap_mode="r")` result shows that the previous segment's map has no remaining reference when the next one is loaded, and none remains when the function returns.
  > 2026-12-03 01:37+0100 test_no_search_holds_more_than_one_segment records weakrefs of every mmap_mode="r" load: none alive at the next load or after return.
- [x] A segment of 100,000 rows (written as an older version would) is scored in slices of `segment_rows` rows: the largest array a search creates from it has at most `segment_rows` rows, and the result equals the stacked reference.
  > 2026-12-03 01:37+0100 test_an_older_oversized_segment_is_scored_in_slices_of_segment_rows (scaled: 3,500 rows, segment_rows=1,000) sees slices of at most 1,000 rows and equal results.
- [x] `vectors.append` of 70,000 rows writes 3 segments of at most 32,768 rows each, and `lines_of`, `has_rows` and search see all 70,000 rows.
  > 2026-12-03 01:37+0100 test_an_append_of_more_than_segment_rows_is_written_as_several_segments (scaled: 250 rows, segment_rows=100 -> 100/100/50); lines_of, has_rows, message_scores see every row.
- [x] `vectors.compact` with 70 segments of 1,000 rows (all small, more than `max_segments`) leaves 3 segments, 2 of 32,768 rows and 1 of 4,464, with every row kept, in the same order.
  > 2026-12-03 01:37+0100 test_compaction_repacks_many_small_segments_into_full_ones_and_a_remainder_in_order (scaled 70 x 1 row, segment_rows=32 -> 32/32/6), row order kept.
- [x] `vectors.compact` with 65 segments of 20,000 rows leaves 40 segments (39 of 32,768 rows and 1 of 22,048) with every row kept; with 64 small segments it does nothing; empty segments are deleted as before.
  > 2026-12-03 01:37+0100 test_compaction_leaves_exactly_64_small_segments_alone_and_repacks_65 (scaled 65 x 39 rows, segment_rows=64 -> 39 x 64 + 39); test_compaction_deletes_empty_segments... covers empty segments.
- [x] `vectors.compact` with 100 full segments and 10 small ones leaves the 100 full files untouched (same names and modification times), reads and rewrites nothing, and does not raise; with 100 full and 65 small segments it repacks only the small ones.
  > 2026-12-03 01:37+0100 test_compaction_deletes_empty_segments_and_never_touches_full_ones: 100 full files keep names and mtimes, no vectors file is loaded with 10 small, 65 small repack only the small ones.
- [x] `segment_rows` set in `config.json` is used by `append` and `compact`; the default is 32768.
  > 2026-12-03 01:37+0100 config.py DEFAULTS has segment_rows 32768; test_segment_rows_defaults_to_32768 and the tests that set segment_rows in config.json (append and compact) pass.
- [x] On Windows (the cross-platform smoke test), `compact` and `prune` run right after a search without a `PermissionError`.
  > 2026-12-03 01:37+0100 No map outlives a search (_cosines returns arrays only); test_compact_and_prune_run_right_after_a_search passes and tests/smoke_ci.py phase_search runs compact and prune right after the search.
- [x] Documentation: `rg -n 'segment_rows' docs/session-recall-design.md` finds the storage line, the compaction sentence and the "Vector search memory" paragraph; `rg -n 'memory-mapped' README.md docs/session-recall-spec.md` finds the new sentences.
  > 2026-12-03 01:37+0100 `rg segment_rows docs/session-recall-design.md` finds lines 330, 341, 343; `rg memory-mapped` finds README.md:126 and spec lines 121 and 154.

> Acceptance criteria gate: passed 2026-12-03 01:38+0100
> Agentic self-review gate: passed 2026-12-03 01:38+0100
> Visual design gate: no-ui 2026-12-03 01:38+0100
