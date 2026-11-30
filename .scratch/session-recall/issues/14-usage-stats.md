# 14: Usage stats

**What to build:** A usage ledger records every Haiku call's tokens and API-price cost, every recall the agent received, and every session indexed. `/session-recall stats [YYYY-MM|all]` reports them for the current calendar month by default, split into recall and indexing (design §8.1).

**Blocked by:** 07 (Haiku runner and summaries), 12 (Interactive recall trigger), 13 (Interactive delivery)

**Status:** ready-for-agent

**Acceptance criteria:**

- [x] The daemon appends a call record to `usage.jsonl` for every Haiku call: time, purpose (`index` or `recall`), task (summary or search; a search records one call per message), mode, session ids, the four token counts from `usage`, `total_cost_usd`, and failed or retry. Search calls take `usage` from each `result` event. Failed calls are recorded too, and a killed interactive search is recorded as failed with the token counts it reported, if any. The fake `claude` returns a JSON envelope with set usage and cost.
  > 2026-12-02 08:01+0100 tests/test_usage.py IndexLedgerTest/RecallLedgerTest assert haiku records (purpose, task, mode, sessions, 4 token counts, total_cost_usd, failed, retry) for summary and search calls, failed login/timeout calls, and a killed interactive search with its reported tokens; haiku.py `run`/`Stream.ask`, usage.py `call`, fake claude `can(usage=, cost=)`.
- [x] A recall record (time, mode, delivery, sessions, items, characters, estimated tokens) is written only when the agent receives a result: at explicit output, and for interactive results when the daemon finds the claimed file in `delivered/`, which it then deletes. A stale-dropped result is not counted, and a delivered one is counted once.
  > 2026-12-02 08:01+0100 RecallLedgerTest: interactive recall record written once when the daemon finds the claimed file in `delivered/` (then deleted), none for a stale-dropped result, explicit record at output; usage.py `log_delivered`/`recall`, daemon.py.
- [x] An index record with the session id, the new status (`keywords`, `vectors` or `summarized`) and the session's message count (typed prompts plus Claude text messages) is written when a session first reaches that status.
  > 2026-12-02 08:01+0100 IndexLedgerTest asserts `keywords` and `summarized` records with message count 4, VectorLedgerTest the `vectors` record; usage.py `index`, called from indexer.index_session, daemon.store and store_summaries.
- [x] `/session-recall stats` prints the recall block (items recalled, sessions, ~injected tokens; Haiku calls, in, out, price) and the indexing block (sessions with their message count; Haiku calls, in, out, price; failed/retried) for the current calendar month, with numbers rendered as 999, 1K, 6.7K, 3M. `stats YYYY-MM` and `stats all` select other periods. It spends no tokens and works while the daemon is down.
  > 2026-12-02 08:01+0100 StatsTest: exact December block, default current month, `YYYY-MM`, `all`, no fake claude calls, no daemon; ShortTest for 999/1K/6.7K/3M; cli.py, usage.py `report`/`short`.

> Acceptance criteria gate: passed 2026-12-02 08:03+0100
> Agentic self-review gate: passed 2026-12-02 08:03+0100
> Visual design gate: no-ui 2026-12-02 08:03+0100
