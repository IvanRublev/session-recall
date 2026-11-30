# 09: Recall requests and the wanted map

**What to build:** When a recall result points into a session, the daemon writes the session to the wanted map (`wanted.json`) with the work it still lacks and puts it at the front of the embedding and summary queues, behind new Stop-hook text, so its next recall uses fused ranking and Haiku's summaries. The map is a file, so a crash or idle exit loses no request (design section 3, Indexing algorithm, steps 1 and 6 to 9; section 4, Recalled sessions).

**Blocked by:** 08 (Full explicit pipeline)

**Status:** ready-for-agent

**Acceptance criteria:**

- [x] An old session gets no vectors and no summary until a recall result points into it. Then it enters `wanted.json` (`session_id -> {vectors, summaries}`), steps 6 to 8 run for it without rebuilding its mirror and tree, every one of its messages is embedded and its closed nodes summarized ahead of the queue, and it leaves `wanted.json`. The following recall ranks it with its vector rank and sends Haiku its summaries instead of stand-ins.
  > 2026-12-02 06:42+0100 tests/test_wanted.py RecallRequestTest: recall via explicit search -> wanted entry, vectors [1,2,3,4] + Haiku summaries stored, map empty; 2nd recall scores higher and sends node summaries
- [x] A 5-year-old session gets vectors through a recall result and the wanted map. Ranked first in both lists, it falls between yesterday's sessions ranked 29th and 31st in both.
  > 2026-12-02 06:42+0100 tests/test_wanted.py RankTest: 5-year-old session first in both lists ranks between y28 (29th) and y30 (31st) under decay_floor 0.68
- [x] The embedder takes a wanted session's messages in batches, and new Stop-hook text goes before its next batch: a turn in another session is embedded before the next batch of a long wanted session.
  > 2026-12-02 06:42+0100 embedder.Pool has fresh > wanted > rest tiers; PoolTierTest: stop-hook text goes between a long wanted session's batches, wanted before rest
- [x] The `vectors` entry clears once `meta.json` is written, also when there was nothing new to embed. The `summaries` entry clears when the summary call succeeds, when no closed node lacks a summary (a crash after the summaries were written), or when the session's summary is marked failed, after malformed output or a timed-out retry (no Haiku call at the next start). The session leaves the map when both entries are clear.
  > 2026-12-02 06:42+0100 daemon.store/schedule clear `vectors` (RestartTest nothing-to-embed, paused-Haiku tests); summarize_wanted clears `summaries` on success, no lacking node, summary_failed (no call at next start)
- [x] At startup the daemon deletes wanted-map entries whose session is not in `sessions.json`, then requeues every session in the map at the front. A daemon killed after a recall and before the embedding finishes requeues the session at restart, and it gets its vectors and summaries.
  > 2026-12-02 06:42+0100 recover() drops entries not in sessions.json and Daemon.run requeues the map; RestartTest first test: ghost removed, old1 gets vectors and summaries after restart
- [x] Deleting a wanted session's JSONL while it is being embedded removes it from `wanted.json`, drops its queued embedding and summary work, and saves no vectors for it.
  > 2026-12-02 06:42+0100 indexer.remove_session clears the wanted entry, sweep drops pool work; DeletionTest: map empty, no queued lines, no vectors dir, sessions.json empty

> Acceptance criteria gate: passed 2026-12-02 06:48+0100
> Agentic self-review gate: passed 2026-12-02 06:48+0100
> Visual design gate: no-ui 2026-12-02 06:48+0100
