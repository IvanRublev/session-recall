# 03: Keyword index and explicit keyword search

**What to build:** Every typed prompt and Claude text message goes into a tantivy keyword index, and `/session-recall <query>` ranks the indexed sessions by keyword rank, project boost and recency decay and prints the top 10 (design section 3, Keyword index, and section 6.1). `/session-recall index [period|session-id]` builds or updates the keyword index for a range. It runs in-process for now; the daemon comes in ticket 04 and vectors in ticket 06.

**Blocked by:** 02 (Mirror and tree for one session)

**Status:** ready-for-agent

**Acceptance criteria:**

- [x] Every typed prompt and Claude text message is one document in a `tantivy==0.25.1` index in `keyword/`: `body` (first 4,000 characters, `en_stem`, not stored), `sid` (raw, stored), `line` (the JSONL line, stored) and `key` (`<sid>:<line>`, raw). Every add first deletes its `key`, so a repeated write leaves one document. A growing node only adds documents, and deleting a session deletes its documents by `sid`.
  > 2026-12-02 04:00+0100 tests/test_keyword_search.py KeywordIndexTest: one doc per prompt/reply (4 of 4, tool results excluded), forced rewrite keeps 4, growth adds 1, delete_session removes by sid, search returns (sid, jsonl line), body cut at 4000 chars; src/session_recall/keyword.py schema is body en_stem unstored, sid raw stored, line stored, key raw.
- [x] The query goes in as a BM25 query with punctuation stripped, so quotes, colons and brackets in a query cannot break it; top 500 messages. A session's keyword score is its best message's BM25 score times 1.05 for the current project. A test shows a session found only by an exact identifier reaching the top 10, and the project boost reordering two otherwise equal sessions.
  > 2026-12-02 04:00+0100 RankTest: identifier-only session ranks within top 10 of 13, project boost flips aaa-other/zzz-here order, punctuation queries (quotes, colons, brackets, AND/OR/NOT, backslash) exit 0; keyword.search strips punctuation and takes the top 500.
- [x] The fused score is `1/(60 + rank_k)` (a session without vectors has only its keyword term), multiplied by the recency decay `0.68 + 0.32 · 0.5^(age_days / 90)`, with age from the session's last typed prompt in `meta.json`. Half-life and floor are config values (`decay_half_life_days` 90, `decay_floor` 0.68). A test shows the decay reordering two otherwise equal sessions whose last typed prompts are 0 and 180 days old.
  > 2026-12-02 04:00+0100 RankTest: decay test puts the 0-day session before the equal 180-day one; formula scores 0.0138 at 90 days, and config.json decay_floor/decay_half_life_days change it (0.0123, 0.0118); src/session_recall/search.py rank().
- [x] The current session, from `CLAUDE_CODE_SESSION_ID` in the skill command's environment, is left out. Explicit search prints the top 10 sessions by final score, each with date, project, first prompt and final score.
  > 2026-12-02 04:00+0100 RankTest: test_current_session_is_left_out via CLAUDE_CODE_SESSION_ID; test_prints_top_10_with_date_project_first_prompt_and_score shows 10 of 12 lines `n. date  project  first prompt  score  [sid]`.
- [x] `/session-recall index [period|session-id]` builds or updates mirror, tree and keyword documents for that range, or with no argument for every session not yet indexed. It makes no vectors and no Haiku call. `period` is a month `YYYY-MM` or a relative `Nd`, `Nw` or `Nm` (for example `30d`, `12w`, `6m`) back from now; a test for each of the four forms indexes the sessions inside the range and none outside it.
  > 2026-12-02 04:00+0100 IndexCommandTest: 30d, 12w, 6m, 2026-03 each index only sessions inside the range; no argument indexes all then reports `indexed 0, unchanged 3`; no fake claude calls, no vectors folder.
- [x] An empty index gives a clear message, not an error.
  > 2026-12-02 04:00+0100 RankTest.test_empty_index_and_no_match_give_messages_not_errors: empty index prints `nothing indexed yet`, exit 0.

> Acceptance criteria gate: passed 2026-12-02 04:03+0100
> Agentic self-review gate: passed 2026-12-02 04:03+0100
> Visual design gate: no-ui 2026-12-02 04:03+0100
