# Session-recall validation set

Labelled queries for the validation run in design §9 and spec stories 71 and 72. They run over the 15 synthetic sessions in `tests/_fixtures/examples/` (August to November 2026), which hold no private data.

Query types: fact (one phrased as "what"), why, context, who and indirect who. A context query shares no keywords with the session, but the session answers it. A who query asks directly for a person; an indirect who statement leads to a person without naming them.

A node is pinned by the JSONL line of its typed prompt, because trees are not built yet. **Answer** gives the JSONL lines of the replies inside the primary node that hold the answer. Session files are `~/.claude/projects/<project folder>/<session id>.jsonl`. **Primary** is the best node. **Also correct** lists other nodes that count as a hit.

## Queries

| # | Month | Type | Query | Session id | Project | Primary | Also correct | Answer | Label |
|---|---|---|---|---|---|---|---|---|---|
| 1 | 2026-08 | fact | when did we drop the exit codes section from the lumen help screen | `a0000001-0000-4000-8000-000000000000` | `/home/dev/lumen-cli` | L1 |  | L2 | right |
| 2 | 2026-08 | fact | the cold mail line that links Dana Whitfield's definition | `a0000002-0000-4000-8000-000000000000` | `/home/dev/outreach` | L5 |  | L6 | right |
| 3 | 2026-08 | fact | what are the top German developer newsletters ranked by audience size? | `a0000003-0000-4000-8000-000000000000` | `/home/dev/market-notes` | L1 |  | L2 | right |
| 4 | 2026-08 | context | how to say in one line that reading the diff, not model speed, limits AI coding output | `a0000002-0000-4000-8000-000000000000` | `/home/dev/outreach` | L3 |  | L4 | right |
| 5 | 2026-09 | fact | what paper replaced the visual GUI testing citation in the comparison table? | `a0000004-0000-4000-8000-000000000000` | `/home/dev/qa-research` | L5 | L3 | L6 | right |
| 6 | 2026-09 | fact | how can I see the exact prompt gatekeeper sends to the enforceTDD judge | `a0000005-0000-4000-8000-000000000000` | `/home/dev/gatekeeper` | L1 |  | L2 | right |
| 7 | 2026-09 | fact | how did we split the review prompt into per-ticket and global increment phases | `a0000006-0000-4000-8000-000000000000` | `/home/dev/gatekeeper-spec` | L3 |  | L4 | right |
| 8 | 2026-09 | why | why were the zerorun wallclock budget markers too small in ISSUE-058c? | `a0000007-0000-4000-8000-000000000000` | `/home/dev/zerorun` | L3 |  | L4, L5 | right |
| 9 | 2026-09 | context | make the CLI load my locally built plugin instead of the cached copy | `a0000005-0000-4000-8000-000000000000` | `/home/dev/gatekeeper` | L5 |  | L6 | right |
| 10 | 2026-10 | fact | what does the minimal site plan include? | `a0000008-0000-4000-8000-000000000000` | `/home/dev/docs-site` | L3 |  | L4 | right |
| 11 | 2026-10 | fact | how many agent-skill catalogs did we add to skill_catalogs.csv | `a0000009-0000-4000-8000-000000000000` | `/home/dev/market-lists` | L3 |  | L4 | right |
| 12 | 2026-10 | fact | does npx playwright download a new version or use the project's install | `a000000a-0000-4000-8000-000000000000` | `/home/dev/e2e-suite` | L3 |  | L4 | right |
| 13 | 2026-10 | context | browser automation wouldn't install on this old Mac, how did we get it running? | `a000000b-0000-4000-8000-000000000000` | `/home/dev/scraper-lab` | L5 | L3 | L6 | right |
| 14 | 2026-11 | fact | what format does the fleet runner expect in todo.md | `a000000c-0000-4000-8000-000000000000` | `/home/dev/fleet-tools` | L1 |  | L2 | right |
| 15 | 2026-11 | fact | how many false facts did langx return compared to parsewell on the Exposé test set | `a000000d-0000-4000-8000-000000000000` | `/home/dev/expose-lab` | L3 |  | L4 | right |
| 16 | 2026-11 | why | why are there LICENSE-*.txt files in the site root? | `a000000e-0000-4000-8000-000000000000` | `/home/dev/docs-site` | L3 |  | L4 | right |
| 17 | 2026-11 | context | how to drop wrong values from an LLM's extraction output | `a000000d-0000-4000-8000-000000000000` | `/home/dev/expose-lab` | L5 |  | L6 | right |
| 18 | 2026-08 | who | who coined drift budgeting, according to Dana Whitfield? | `a0000002-0000-4000-8000-000000000000` | `/home/dev/outreach` | L5 |  | L6 | right |
| 19 | 2026-09 | who | who wrote the browser test-script study we cite in the comparison table? | `a0000004-0000-4000-8000-000000000000` | `/home/dev/qa-research` | L5 |  | L6 | right |
| 20 | 2026-11 | who | who is Imke Larsen in the simulation? | `a000000f-0000-4000-8000-000000000000` | `/home/dev/hackathon` | L3 |  | L4 | right |
| 21 | 2026-09 | indirect who | the team that timed ChatGPT and Copilot writing browser tests | `a0000004-0000-4000-8000-000000000000` | `/home/dev/qa-research` | L5 |  | L6 | right |
| 22 | 2026-11 | indirect who | the lending specialist we interviewed in the sim wasn't a real human | `a000000f-0000-4000-8000-000000000000` | `/home/dev/hackathon` | L3 |  | L4 | right |

The set holds 22 queries: 11 fact, 2 why, 4 context, 3 who, 2 indirect who. Row 5 and rows 19 and 21 have a primary node whose prompt ("lets take 1") carries no meaning on its own; the answer is only in the reply, so they test whether replies, not just prompts, are indexed. Row 8's answer spans two replies of its node.

## Expected pointers

`tests/recall/test_validation_set.py` checks every row against the pairing rule in design §7: the session is in the top 10 of the first message, the best-message window of the session comes from the primary node or an also-correct node, and the output holds the `jsonl:` pointer of the primary node. The fake `claude` replays the recorded verdicts in `tests/_fixtures/examples/haiku/judgements.json`, which mark the labelled session and nodes `yes` and every other session `no`.

## Typed-prompt filter decisions

The sample showed records that the typed-prompt rule in the design (§2) lets through. Only real dialogue is indexed:

- `[Request interrupted by user]` and `[Request interrupted by user for tool use]` records are dropped.
- `<ide_opened_file>` and `<ide_selection>` blocks are stripped; the text the user typed after them is kept.
- `<bash-input>` and `<bash-stdout>` records are dropped.
- A `<task-notification>` record does not end a node. The reply that answers the prompt can come after it.
- `Stop hook feedback:` records and `Another Claude session sent a message:` records (`<agent-message>` subagent hand-backs) are dropped.
