# 27: Status shows the index queue and an estimated time until it is empty

**What to build:** `/session-recall status` prints one line for the index queue: how many sessions wait, split by stage, and about how many minutes are left, for example `index queue: 43 sessions waiting (embedding 41, summary 2), about 18 min left`. The time is calculated at each `status` call from the rate at which sessions finished recently, so it follows the daemon's current speed. The user outcome: while the daemon indexes in the background, the user sees how much work is left and when it will be done, without reading `usage.jsonl` or the process list.

**How to build:**

- Where the line goes: after the first line (the counts) and before `indexing: on`. The rest of the status output is unchanged. Example of the whole output:

  ```
  sessions indexed: 1,333 (212 noninformative skipped), with vectors: 1,290, summarized: 1,301, summary failed: 5
  index queue: 43 sessions waiting (embedding 41, summary 2), about 18 min left
  indexing: on
  interactive recall: on
  ```

  The other forms of the line:

  ```
  index queue: empty
  index queue: 43 sessions waiting (embedding 41, summary 2)
  ```
- Queue length comes from the daemon's live state, not from `wanted.json`: on the dev machine `wanted.json` was `{}` while the daemon was busy indexing. `status.report()` runs inside the daemon (`Daemon.status` calls it), so it can read the daemon's queues. Embedding: the sessions with queued jobs in the embedder pool (`self.pool`, see `embedding.py` and `embedder.Pool`). Summary: the sessions waiting for a summary (`self.stopped` in `summarizing.py`). The exact accessors are to be confirmed against the code when the ticket starts.
- Time left, per stage: `queue length of the stage / rate of the stage`. Rate = number of `index` events of that stage in `usage.jsonl` with a time in the last 30 minutes, divided by 30 (events per minute); the stage is told by the event's `status` (`vectors` for embedding, `summarized` for summary). Haiku summaries are much slower than embedding, so one blended rate would mislead. The stages run side by side, so the time left of the whole queue is the larger of the two stage times. Round up to whole minutes.
- Nothing is stored: the time is computed from `usage.jsonl` and the live queues at each call. No estimate file, no cached rate.
- Empty queue prints `index queue: empty` and no time. A non-empty queue with no finished event of its stage in the last 30 minutes prints the counts and no time part; no number is invented.
- The 30-minute window is a named constant next to the status code, so a test can read it.
- Documentation: design section 4 (the `status` description in the Targeted indexing paragraph, where the status output is listed), the spec's status story (the bullet that lists what `status` shows), and the sample status output in README.

**Blocked by:** None

**Status:** ready-for-agent

**Acceptance criteria:**

- [x] With a fixture daemon holding 12 sessions queued for embedding and 2 waiting for a summary, and `usage.jsonl` holding 30 `vectors` events and 3 `summarized` events inside the last 30 minutes, `status` prints `index queue: 14 sessions waiting (embedding 12, summary 2), about 20 min left` (embedding: 12 sessions at 1 per minute = 12 min; summary: 2 sessions at 0.1 per minute = 20 min; the line shows the larger).
  > 2026-12-05 10:59+0100 tests/runtime/test_status_queue.py test_the_larger_stage_time_is_shown_in_whole_minutes passes with the exact line
- [x] With the same queues and only `summarized` events inside the window, the embedding stage has no rate and the line is `index queue: 14 sessions waiting (embedding 12, summary 2)` with no `min left`.
  > 2026-12-05 10:59+0100 test_a_stage_without_a_rate_leaves_the_time_out passes
- [x] With an empty queue `status` prints `index queue: empty` and the line has no `min left`.
  > 2026-12-05 10:59+0100 test_an_empty_queue_prints_empty passes
- [x] Calculated on the go: after the fixture adds 10 more `vectors` events inside the window and the queue shrinks to 6, the next `status` call prints a smaller time than the one before, with no restart of the daemon.
  > 2026-12-05 10:59+0100 test_the_time_follows_the_rate_and_the_queue_at_each_call passes; the rate is read from usage.jsonl at each call, no restart
- [x] Events older than 30 minutes do not count: 30 `vectors` events dated 40 minutes ago leave the line with the counts and no `min left`.
  > 2026-12-05 10:59+0100 test_events_older_than_the_window_do_not_count passes
- [x] The line sits between the counts line and `indexing: on`; the other lines of the fixture's status output are identical to their output before this ticket.
  > 2026-12-05 10:59+0100 test_the_line_sits_between_the_counts_and_indexing_on passes; test_vector_daemon and test_summaries status outputs differ only by the new line
- [x] Absence check: after two `status` calls, no file under the data folder holds an estimate (`rg -n 'min left|eta|estimate' <data folder>` over files other than `usage.jsonl`, `mirror.md` and the logs finds nothing), and the keys of `usage.jsonl` events are unchanged.
  > 2026-12-05 10:59+0100 test_nothing_is_stored_and_the_ledger_keeps_its_keys passes: data folder holds only usage.jsonl, event keys unchanged
- [x] Absence check: the queue length is not read from `wanted.json`: a test with `wanted.json` = `{}` and 5 sessions queued in the daemon prints 5 waiting.
  > 2026-12-05 10:59+0100 test_the_queue_comes_from_the_daemon_not_from_wanted_json passes with wanted.json = {} and 5 queued
- [x] Documentation: `rg -n 'index queue' docs/session-recall-design.md docs/session-recall-spec.md README.md` finds the line in each of the three files.
  > 2026-12-05 10:59+0100 rg 'index queue' finds the line in design (section 4), spec (status bullet) and README sample

> Acceptance criteria gate: passed 2026-12-05 11:02+0100
> Agentic self-review gate: passed 2026-12-05 11:02+0100
> Visual design gate: no-ui 2026-12-05 11:02+0100
