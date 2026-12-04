# Example fixtures

Synthetic data with no private content: 15 sessions (`<sid>.jsonl`), the mirrors of two of them (`<sid>.md`), recorded-style Haiku output (`haiku/`) and embedding vectors (`vectors/`).

- `haiku/summaries.json`: per session id, its `project`, `session_summary` and node summaries (`nodes`), keyed by the JSONL line of each node's typed prompt.
- `haiku/judgements.json`: per row of `docs/session-recall-validation-set.md`, the `query`, `needs_past` for each message, `session_verdicts` and `node_verdicts` (`yes` for the labelled session and nodes, `no` for every other session). Keys are session ids and JSONL prompt lines, as `tests/_support/haiku_replay.py` expects.
- `vectors/`: rebuilt with `python3 tests/_support/make_example_vectors.py` (set `TZ=Europe/Berlin`) whenever a session changes.

The mirrors carry `+0200`, so run the tests with `TZ=Europe/Berlin`.
