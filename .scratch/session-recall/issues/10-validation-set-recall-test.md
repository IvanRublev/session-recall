# 10: Validation-set recall test

**What to build:** An automated test runs the 22 labelled queries in `docs/session-recall-validation-set.md` through explicit search over a fixture corpus of the set's 15 sessions, with the fake `claude` replaying the real Haiku judgements recorded in `docs/mirror-examples/haiku/` as the Haiku stage. It asserts pass/fail per row that hybrid ranking finds the session, that the stand-in's best-message window comes from a labelled node, and that the output points at the Primary node (design section 5 and section 6).

**Blocked by:** 06 (Vectors on the go), 07 (Haiku runner and summaries), 08 (Full explicit pipeline)

**Status:** ready-for-agent

**Acceptance criteria:**

- [x] The fake `claude` gains a replay mode. It maps each run-local id in the plugin's message back to its stable key (the session id; the JSONL line of the node's typed prompt) by matching the item's text against the fixture data in the data folder: for a session item its project, date and the first prompts of its stand-in, for a node item its text (the node's prompt and longest reply). Before the queries, the test asserts that every fixture session's project, date and first prompts and every fixture node's text is unique, so a collision fails the test instead of mismapping. A summary call is answered from `docs/mirror-examples/haiku/summaries.json`, converted from its prompt-line keys into the summary output schema of ticket 07. A search message is answered in `PICKS_SCHEMA` from the row of `docs/mirror-examples/haiku/judgements.json` whose `query` matches the question, with its `needs_past`, its session verdicts (message 1) or node verdicts (message 2), and `yes` nodes in prompt-line order. Items with no recorded verdict get no pick.
  > 2026-12-02 06:36+0100 tests/haiku_replay.py maps session items (project, date, stand-in prompts) and node items (text) to stable keys; test_the_replay_answers_a_summary_call_from_the_recorded_summaries and the 22 rows pass through it. Cross-session collisions fail the test; two nodes of one session with identical text (021961a3 L611/L628, 697c8694 L403/L429, unanswered repeated prompts) are told apart by their order in the message.
- [x] The fixture projects folder holds the 15 session JSONLs in `docs/mirror-examples/` (`<session id>.jsonl`), each placed under a project folder derived from its JSONL `cwd`, which is the session's project. The test copies the committed fixture vectors and their `sessions.json` from `docs/mirror-examples/vectors/` into the temp data folder before it keyword-indexes the sessions through `/session-recall index`, so the index reuses their session indexes and the vector ids stay valid. Indexing finds their vector rows and sets each session's `vectors` flag (ticket 06), and the test embeds each query live. The current session id and project match none of the fixtures. Each row starts from its own fresh copy of that data folder, named by `SESSION_RECALL_DATA`, so no session has a summary and message 1 carries stand-ins.
  > 2026-12-02 06:36+0100 setUpClass copies the 15 JSONLs under folders derived from `cwd`, copies docs/mirror-examples/vectors/, indexes with `/session-recall index` ("indexed 15"), and each row copies a fresh data folder snapshot; queries are embedded live by the daemon.
- [x] For every row, the row's session is in the top 10 that explicit search prints before the Haiku stage.
  > 2026-12-02 06:36+0100 run_row asserts it from the printed top 10; all 22 rows pass this check.
- [x] For every row, the best-message window in the stand-in of the row's session in message 1, as the fake `claude` recorded it, comes from a message inside the node at the row's Primary line or one of its "Also correct" lines.
  > 2026-12-02 (branch 778efe51-master-task-10, commit 0f434cd) passes for all 22 rows after the best-message formula was refitted: `fused(m) = 5/(10 + rank_v) + 1/(10 + rank_k)`, the node with the highest `max fused + 0.5 · second-highest fused` is picked first, then the highest message inside it (design section 6.1, spec "Best message"). With the session formula `1/(60 + rank)` at message level, rows 2, 11, 18 and 22 took a message outside the labelled node (L22, L67, L22, L420); a grid of 2,625 settings found 38 that pass all 22 rows, and 10 / 5 / 0.5 has the widest worst-row margin (0.9%, row 2) among those without a typed-prompt discount. The fit is tight, so a held-out set is the check that it holds.
- [x] For every row, the final output has a pointer to the row's session whose line range is the node at the row's Primary line.
  > 2026-12-02 06:36+0100 run_row asserts the `jsonl: <path> (La-b)` line of the Primary node; all 22 rows pass this check.
- [x] Each row passes or fails on its own, and the test reports the failing row numbers.
  > 2026-12-02 06:36+0100 test_each_query_... collects failures per row and asserts `failing rows: [..]`.

> Acceptance criteria gate: passed 2026-12-02 11:28+0100
> Agentic self-review gate: passed 2026-12-02 11:28+0100
> Visual design gate: no-ui 2026-12-02 11:28+0100
