# session-recall plugin design

> *We can remember it for you wholesale.*
>
> — Philip K. Dick, "We Can Remember It for You Wholesale", *The Magazine of Fantasy & Science Fiction*, April 1966; the story behind the film *Total Recall* (1990).

Design agreed in a grilling session on 2026-12-01. It builds on `research/page-index-capabilities.md` and `research/session-history-search.md`. Numbers marked "measured" were run on this Mac (i7-4870HQ, macOS 12) during that session. Everything else is an estimate.

## 1. Goal

A Claude Code plugin that finds previous Claude sessions related to what the user is asking about, and gives Claude paths and line ranges to read.

- **Explicit mode:** the user runs `/session-recall <query>`. The user can wait and sees progress.
- **Interactive mode:** every typed prompt in the main conversation starts a recall in the background (section 5); the result reaches Claude in the same turn, at its next tool call or when it finishes a text-only answer.

## 2. Corpus

- **Scope:** sessions from all projects under `~/.claude/projects/`. Sessions from the current project get a score boost (tunable, section 5, step 4).
- **Skipped:** headless runs (records with `entrypoint` `sdk-*`), subagent transcripts, and sessions with 1 or fewer typed prompts. A headless run or a session with fewer than 2 typed prompts that has no `meta.json` is recorded in `skipped.json` (section 8, Storage), and `status` shows the count after the indexed count, for example `sessions indexed: 896 (6,638 noninformative skipped)`; the record holds the JSONL's mtime and size, so a later pass does not parse that JSONL again until it changes; a JSONL deleted during a pass is not recorded.
- **Typed prompt:** a `type: user` record that is not `isMeta`, `isCompactSummary` or `isSidechain`, whose content is text and not `tool_result` blocks, and that is not a system wrapper (`<task-notification>`, `<local-command-stdout>`, `<local-command-caveat>`, or `<command-name>` with no arguments). A slash command with arguments counts. Only real dialogue counts: `[Request interrupted by user…]`, `<bash-input>`/`<bash-stdout>`, `Stop hook feedback:` and `Another Claude session sent a message:` records are not typed prompts. `<ide_opened_file>` and `<ide_selection>` blocks are stripped, and the text typed after them is the prompt. Records that are not typed prompts stay inside the current node, so a reply after a task notification still belongs to the prompt before it.
- **Indexed text:** the user's typed prompts, Claude's text replies, and the file paths from tool calls. Paths come from explicit fields (Read, Edit, Write, Grep) and from Bash commands by regex. Tool results are dropped to save tokens.
- **Retention:** setup raises `cleanupPeriodDays` in `~/.claude/settings.json` to the larger of its current value and 9999, without asking. If a JSONL file still disappears, the session's data is deleted with it (section 3, Indexing algorithm, step 9).

## 3. Indexing pipeline

**Indexing algorithm.** The daemon runs these steps for every session it is handed. Steps 1 to 4 decide what to do; the per-session steps below, and section 4 for the triggers, give the details.

1. **Trigger** (section 4). One of: the async Stop hook after each turn of the current session; the 5-minute sweep, for every JSONL whose modification time changed or whose file is gone; setup's keyword indexing of all history, newest first; `/session-recall index [period|session-id]`; 3 minutes after the session's last turn ended with no new typed prompt, which queues step 8 only; a recall result that points into the session, which adds it to the wanted map (`wanted.json`, section 8, Storage) and queues steps 6 to 8 for it, skipping steps 2 to 5 because its mirror and tree already exist.
2. **Gone file.** If the JSONL no longer exists, go to step 9.
3. **Skip.** Leave out the sessions that section 2 skips. A session enters once it has its second typed prompt.
4. **Unchanged.** If the JSONL modification time and size both equal the ones in `meta.json`, stop.
5. **Mirror and tree** (steps 1 and 2 below), built from the whole JSONL in one pass with no LLM call, keeping the summaries already in `tree.json` by node id. A node whose prompt `uuid` is already indexed in another session is left out, so a forked session (`--fork-session`) does not index its copied nodes twice; the session created first, by its first record's timestamp, keeps them. Real forks copy records with identical timestamps, so ties are common. On a tie, the older JSONL file by birth time wins. Where birth time is unavailable, the lower session id wins. The fork's `meta.json` lists the sessions that hold its skipped nodes under `forked_from`. When an original is indexed after its fork, each shared node moves to the original. The fork's mirror and tree are rebuilt without it, with no LLM call, the summary is kept by node id, and the fork's `forked_from` names the original. Its vector rows and keyword documents move as in the step 9 hand-off.
6. **Keyword documents and vectors** (step 3 below). Keyword documents are written for new and grown nodes. Vectors are made, in the background embedder (section 8), only for a session that qualifies: it has a typed prompt after setup, or it is in the wanted map (section 4, Vectors on the go). For such a session every message not yet embedded (by JSONL line) is embedded, so the first qualifying run embeds the whole session, including the part before a resume, and later runs embed only new messages. Every other session stays keyword-only.
7. **Commit.** A new session first gets its index in `sessions.json`, so every later write can name it. Then write in this order, each file swapped in as section 8 (Storage) describes: mirror, tree, vectors (when step 6 made any), the keyword index commit, then `meta.json` (JSONL path, project, modification time, size, last typed prompt time, and the flags `vectors` and `summarized`), which marks the session complete. A pass over several sessions (setup, `/session-recall index` with no session id or with a period) commits sessions in groups: the daemon writes mirror, tree and vectors for each session of a group, makes one keyword index commit for the whole group, then writes the `meta.json` of each. A group holds at most 16 sessions and is closed early when no finished session is waiting, so a group of one is the usual case outside setup; one commit costs about 66-90 ms of disk wait however few documents it holds, and 129 ms for 40 sessions. The Stop hook and a single session id commit a group of one. A crash before meta leaves folders without meta, which startup deletes, and the sessions' `sessions.json` entries are reused when they are indexed again. The first time a session is indexed, and the first time it gets vectors, the daemon writes an index record to the usage ledger (section 8.1). For a session in the wanted map, its `vectors` entry is cleared once meta is written, also when step 6 had nothing to embed.
8. **Summaries.** For the session's closed nodes that have no summary, if the session has a typed prompt after setup or is in the wanted map: run the batched Haiku call (step 4 below), then `meta.json` sets `summarized`, and the ledger gets the Haiku call records and, the first time, an index record. Failures follow section 3.1. The session's `summaries` entry in the wanted map is cleared when this step ends: after the call succeeds, when no closed node lacks a summary, or when section 3.1 marks the session failed. The session leaves the map when both entries are clear.
9. **Delete.** When the JSONL is gone, first hand its shared nodes to its forks: for each node of the session, the earliest remaining session (created first, by the step 5 order) whose `forked_from` names it and whose JSONL holds the node's prompt `uuid` takes the node. That session's mirror and tree are rebuilt from its own JSONL as in step 5 (no LLM), keeping the copied node summary by node id; the node's vector rows are copied with their lines re-keyed by message `uuid` to the fork's JSONL lines (each chunk keeps its `char_start`), and its keyword documents are added from those lines. A node already in the fork's tree is not copied again, so a rerun after a crash adds nothing twice. The fork is committed in the step 7 order, so no Haiku call or embedding runs. Then delete the session folder, drop the session from `sessions.json` and from the wanted map, drop its queued embedding and summary work, and delete its keyword documents by `sid`. Vectors the embedder returns later for a session no longer in `sessions.json` are discarded. The sweep then compacts the vector segments (section 8, Storage), and the daemon's startup cleanup there removes what an interrupted run leaves, so no partial session remains.

Per session:

1. **Mirror.** Convert the JSONL to `mirror.md`. Each typed prompt becomes a `#` heading. Below it go Claude's replies and a `Files:` line with paths. Markdown headings inside prompts and replies are escaped, so only typed prompts become nodes. The mirror records the JSONL line range of each node in a marker comment under its heading (`<!-- node 4 · jsonl L62-111 · 2026-09-25 20:16+0200 -->`). Each Claude message starts with a marker carrying its own JSONL line and local time (`<!-- claude · jsonl L97 · 2026-09-25 20:17+0200 -->`), which the pairing rule and the dated excerpts in section 7 use.
2. **Tree.** The mirror builder writes `tree.json` in the same pass, with no LLM call. It uses PageIndex's markdown tree algorithm (`pageindex/page_index_md.py`, MIT licence, attributed) ported into the plugin, with nodes taken from the typed prompts the builder already knows. PageIndex's own parser is not used: it makes nodes from bold-only lines and hides headings after an unclosed code fence. Each node has `node_id`, `title`, a mirror line range, a JSONL line range and `message_uuids`, the `uuid` of each of its messages by JSONL line, which the step 9 hand-off uses to re-key vector rows.
3. **Chunk vectors.** Split each node into 512-token chunks with a 64-token overlap. Chunks never cross a message boundary: the prompt and each Claude message are split separately, so every chunk belongs to one message, which the pairing rule (section 7) needs. Each chunk's id records its message's JSONL line and where the chunk starts in the message text (`char_start`), which the stand-in window (section 6.2) uses. Embed them with `nomic-embed-text-v1.5` through fastembed, prefixed with `search_document:`. Queries use `search_query:`. The model was trained on 2,048 tokens (`max_position_embeddings: 2048`, `rotary_scaling_factor: null`), so 2,048 is the hard ceiling. Longer queries are cut to 2,048 tokens. When a node grows after its chunks were stored, only its messages not yet embedded (by JSONL line) get chunks, appended to a new segment; its earlier chunks stay. Vector ids are dropped only when a session is deleted.
   **Keyword index.** In the same step, every typed prompt and Claude text message goes into a tantivy index as one document: `body` (the first 4,000 characters, `en_stem` tokenizer, not stored), `sid` (raw, stored), `line` (the JSONL line, stored) and `key` (`<sid>:<line>`, raw). Every add is preceded by a delete of its `key`, so a write repeated after a crash replaces the document instead of adding a second one. Messages never change once written, so a growing node only adds documents; deleting a session deletes by `sid`. The index lives on disk as segment files that tantivy memory-maps, so RAM holds only the pages in use. Measured 2026-12-01 on the 4-month corpus (1,550 sessions, 57,680 messages): built in 21 s, 12 MB on disk, 5 ms median query, 91 MB peak process memory.
4. **Summaries.** Make one batched Haiku call per session for its unsummarized closed nodes, split into several calls by node when its input passes 100K tokens (`summary_split_tokens` 100000). It returns `{node_id: summary}` for the nodes and a one-paragraph `session_summary` for the whole session, rewritten each time with the earlier session summary as input, validated against `--json-schema` and the tree's node ids. The summaries are written into `tree.json`. The node and session summaries feed the Haiku search (section 6.2); a stand-in header without them missed a long session in testing (measured, section 6.4).

### 3.1 Haiku calls

`claude -p --no-session-persistence --model haiku --safe-mode --effort medium --system-prompt '<task prompt>' --tools '' --output-format json`, using the subscription login. The search runs the same flags with stream-json input and output instead (section 6.2). The input goes in on stdin, because `--tools` takes a list and swallows a prompt given as an argument.

- `--safe-mode` turns off CLAUDE.md, auto-memory, skills, plugins, hooks and MCP servers. Auth still works. So the indexer cannot trigger itself, and other plugins add no time or tokens.
- `--system-prompt` replaces the default system prompt, and `--tools ''` removes the tool definitions. The summary call needs neither.
- `--no-session-persistence` writes no JSONL, so indexing runs do not pollute the corpus.
- `--json-schema` fixes each task's output shape. With `--output-format json` the answer is in `structured_output`, next to `usage` (input, cache-write, cache-read and output tokens) and `total_cost_usd` (probed 2026-12-01: `modelUsage.<model>.costBasis` is `list`). The runner records both in the usage ledger (section 8.1).
- The runner removes inherited Claude Code session variables (`CLAUDECODE`, `CLAUDE_CODE_SESSION_ID`) from the child's environment.
- Failures: on a rate or usage limit, pause until the reset time. On an expired login or a missing CLI, pause all Haiku work and report it in status and at session start. On a timeout, kill the call and retry once. A retry that also times out marks the session failed, as malformed output does. On malformed output or unknown node ids, retry once, then mark the session failed.
- The call timeout is a plugin config value (`haiku_timeout_s` 120, in seconds).
- While Haiku work is paused by a rate limit or a usage limit, searches wait for the reset. Explicit search prints its hybrid top 10 at once (section 5, step 6), then waits up to its command timeout. An interactive search waits in the queue, and a newer prompt still kills or supersedes it (section 5, step 2).
- A missing `claude` CLI or an expired login does not make searches wait. Explicit search prints its hybrid top 10, then `claude CLI not found` or `claude login expired: run claude /login`. An interactive search skips the Haiku stage: it writes no pending result and removes its `.running`.

Overhead of a minimal call that replies "ok" (measured):

| Flags | Input tokens | Time |
|---|---|---|
| `--settings '{"disableAllHooks":true}'` | 33,456 | 4.8 s |
| `--safe-mode` | 17,282 | 3.0 s |
| `--safe-mode --system-prompt … --tools ''` | 579 | 3.2 s |

A probe question confirmed that `--safe-mode` drops both the auto-memory section and the user CLAUDE.md. The `disableAllHooks` variant still had both.

Hook events counted with `--include-hook-events` (measured): 13 without `--safe-mode` (SessionStart, UserPromptSubmit, Stop), 0 with it. A UserPromptSubmit hook passed in through `--settings` did not run under `--safe-mode` either.

`--bare` does not work on a subscription. Its help says "Anthropic auth is strictly ANTHROPIC_API_KEY or apiKeyHelper via --settings (OAuth and keychain are never read)". With a fake `CLAUDE_CODE_OAUTH_TOKEN`, `--bare` printed `Not logged in · Please run /login`. Without `--bare`, it printed `401 OAuth access token is invalid`. So `--bare` never reads the token (measured).

## 4. Triggers

- **Setup, keyword index:** setup indexes all history newest first, with no LLM call and no embedding: mirror, tree and keyword documents for every session (section 3, steps 5 and 7). Measured 2026-12-02 on this Mac: parsing all 9,339 session files (5.77 GB) took 75 s, and the keyword index over the 1,550 sessions that pass section 2 (57,680 messages) built in 21 s, so the run takes about 2 minutes serially. Setup runs this pass at full speed (section 8, Index workers): one worker process per logical CPU, so it uses every CPU while it indexes. When setup is stopped or times out, every session indexed so far stays searchable, because the finish record is written before the pass; rerunning setup or `/session-recall index` continues, because the unchanged check (section 3, step 4) skips sessions already indexed.
- **Every turn:** an async Stop hook adds the current session's new messages to the keyword index and embeds them.
- **Vectors on the go:** a session gets vectors once it has a typed prompt after setup, or once a recall result (section 5, step 8) points into it, which puts it in the wanted map. From then on every message of it not yet embedded is embedded (section 3, step 6) by the capped background embedder (section 8). Sessions in the wanted map go to the front of the embedding queue, so their next recall uses fused ranking and best-message stand-ins. The embedder takes a session's messages in batches, and new Stop-hook text goes before a wanted session's next batch, so a long recalled session does not hold back the vectors of other sessions' new turns. A session of average size (about 22K tokens with the overlap) takes about 50 s at the capped rate. Old sessions no recall has pointed into stay keyword-only.
- **Node summaries:** a session's closed nodes are summarized in one batched call once 3 minutes have passed since its last turn ended (its last Stop) with no new typed prompt, not at each new prompt. Counting from the end of the turn keeps a long-running turn from being summarized while Claude still adds to it. A node is closed once the next prompt has started; the last node closes with that wait. Until then the nodes enter the search with stand-ins (section 6.2). Only sessions with a typed prompt after setup, and sessions a recall points into, are summarized.
- **Recalled sessions:** when a recall result points into a session, the daemon adds it to the wanted map with the work it still lacks (`vectors`, `summaries` or both) and puts it at the front of the embedding and summary queues. The map is a file, so a crash or idle exit loses no request: at startup the daemon requeues every session in it, at the front. Its next recall reads Haiku's summaries instead of stand-ins.
- **Sweep:** every 5 minutes the daemon compares JSONL modification times and sizes. This catches crashed sessions and missed Stop hooks.
- **No history backfill.** Neither vectors nor summaries are made for history in advance. History is about 34M tokens to embed: the dialogue of 4 months, about 30M tokens, plus 14% for the 64-token overlap. Embedding speed was measured 2026-12-01 on the i7-4870HQ (4 cores, 8 logical CPUs), 30 s per setting on real 512-token chunks, with desktop apps running:

  | Setting | Speed | Machine CPU | Worker RAM | 34M tokens take |
  |---|---|---|---|---|
  | 1 process × 2 threads (the 30% cap) | 409–429 tokens/s | 25–35% | 1.4 GB | about 22–23 h |
  | 1 process × 4 threads | 482–565 tokens/s | 64–67% | 1.4 GB | about 17–20 h |
  | 2 processes × 2 threads | 474 tokens/s | 68% | 2.8 GB | about 20 h |
  | 8 processes × 1 thread | 516 tokens/s | 98% | about 11 GB | about 18 h |
  | **4 processes × 2 threads (full speed)** | **539–741 tokens/s** | **98%** | **about 5.6 GB** | **about 13–17 h** |

  Even at full speed that is 13 to 17 hours of the whole machine, and summarizing all history would spend Haiku quota on sessions that may never be recalled. The keyword index finds every target of the validation set in its top 30 (section 6.1), so explicit recall works over all history from the first minutes; vectors and summaries then build up where recall points.
- **Targeted indexing:** `/session-recall index [period|session-id]` builds or updates the keyword index (mirror, tree and keyword documents) for a chosen range, or with no argument for every session not yet indexed. `period` is a month, `YYYY-MM`, or a relative span, `Nd`, `Nw` or `Nm` (for example `30d`). It makes no vectors and no summaries. With no flag, the skill asks `30% load` or `100% load`, then whether to monitor until done or run silent in the background; it runs the command in the background either way and, to monitor, watches a status file (`SESSION_RECALL_INDEX_STATUS`) as it does for setup, and the command prints one progress line per session finished (section 8, Index workers), then the summary line and, when the pass ends without error, the banner `Indexing finished. Search your earlier sessions now, for example: /session-recall where did we decide the retention period`, which it also writes to the status file. `--capped` and `--full` skip the load question, and a single session id runs capped. `/session-recall status` shows the number of sessions indexed, with the number of sessions indexing skipped as noninformative in parentheses (`sessions indexed: 896 (6,638 noninformative skipped), with vectors: 0, summarized: 0`; no parentheses when there are none), with vectors and summarized. The daemon records a skip at its two indexing points, the group commit of a pass and the single-session indexing of the sweep, the Stop hook and `index <session-id>`; only a session with no `meta.json` is recorded, a later pass that indexes it removes the record, and the sweep removes the record of a session whose JSONL is gone. The sweep reaches only sessions newer than setup, so `index` or `setup` records the older ones.
- **Interactive switch:** `/session-recall interactive off` and `on` turn interactive recall off and on for every project and session; `/session-recall interactive status` prints the state. The state is the marker file `interactive.off` in the data folder, so the bash hook wrapper reads it with `test -f` and starts no Python. While it exists, the UserPromptSubmit recall trigger, the PreToolUse hook and the sync Stop hook do nothing, and the daemon starts no interactive search and writes no pending file, so a search in flight when the user switches off leaves no result. Turning it off also deletes every pending result and `.running` marker. Indexing, vectors, summaries, explicit search (also in subagents) and the async Stop hook run as before. `/session-recall status` shows the state.
- **Index switch:** `/session-recall index off` writes the marker file `index.off` in the data folder and sends a running daemon the `exit` request, which ends it and its embedder and workers (a running index pass stops after the group it is committing, so the daemon releases its lock at once); `on` removes the marker. Both read and write the marker themselves and start no daemon. `index status` is a shortcut for `status`, which prints `indexing: on` among its lines; while the marker exists it prints the refusal below. While the marker exists, the hook wrapper exits 0 for every event before it starts Python (so no hook starts the daemon), and the skill's search, `index` and `status` commands print `session-recall: indexing is off: run /session-recall index on.` and do not start it. `interactive.off` is independent of it.

## 5. Recall algorithm

Recall has one path in both modes: hybrid ranking chooses candidate sessions, and Haiku judges them. The modes differ in the trigger, the number of candidates and how the result reaches Claude.

| | Interactive | Explicit |
|---|---|---|
| Trigger | every typed prompt in the main conversation, through UserPromptSubmit | `/session-recall <query>`, in the main conversation or a subagent |
| Candidates | top 3 | top 30 |
| Haiku search | single level: one message with every prompt node of the 3 sessions | two levels: sessions, then the prompt nodes of the kept sessions |
| Result | at most 3 sessions, 2 pointers each | at most 5 sessions, 3 pointers each |
| Delivery | pending file, injected into the main conversation by PreToolUse, Stop or the next prompt | printed by the skill into the context that ran it |

The rule behind the search row: with 3 candidates or fewer, Haiku gets every prompt node at once; with more, it judges sessions first. A session level over 3 candidates would cost a 4 to 5 s round trip and prune almost nothing. Both counts are config values (`interactive_candidates` 3, `explicit_candidates` 30), and the rule follows the count, not the mode.

**Main conversation and subagents.** Interactive recall belongs to the main conversation only: it starts from the user's typed prompt there, and its result is delivered there. The main Claude passes on to its subagents whatever they need, in the task prompts it writes. Explicit recall works in both: a subagent can run the `/session-recall` skill and gets the result back in its own context, so the main conversation can send several subagents to look up earlier sessions on given topics. Probed with one general-purpose subagent in `claude -p` and in an interactive session (Claude Code version in section 8.2, 2026-12-01):

| | Main conversation | Subagent |
|---|---|---|
| Interactive trigger | UserPromptSubmit on the user's typed prompt starts a search (step 1) | none: a subagent's task prompt fires SubagentStart, not UserPromptSubmit |
| Tool call while a result is pending | PreToolUse claims and injects it | PreToolUse fires with the main `session_id` plus `agent_id` and `agent_type`; the hook skips any call with `agent_id`, so the result stays pending for the main conversation |
| End of turn | Stop waits up to 15 s and delivers a `yes` result | SubagentStop fires (with `agent_id`); the plugin registers no SubagentStop hook, so a finishing subagent neither waits for nor takes the result |
| Explicit recall | `/session-recall <query>`, result printed into the main conversation | the subagent runs the skill through its Skill tool and gets the printed result in its own context; it needs the Skill tool, which general-purpose subagents have |
| Hand-back | in an interactive session a subagent runs in the background, so the main turn can end (Stop fires) while it works; its report then reaches the main conversation as a UserPromptSubmit whose prompt starts with `<agent-message from="<agent_id>">` (a Monitor event likewise arrives as a `<task-notification>` prompt), which is not a typed prompt and starts no search | |

In both probes a PreToolUse `additionalContext` on a subagent's tool call reached the subagent's context, so skipping `agent_id` calls is what keeps the result in the main conversation. Claude Code also fires SubagentStop for its own internal agents, with an `agent_id` that had no SubagentStart; the plugin hooks neither event.

**Steps**

1. **Trigger.**
   - Interactive: the sync UserPromptSubmit hook is a thin daemon client. It first injects a result left over from the previous prompt, if any (step 9); this also happens on a subagent hand-back, which is a main-conversation turn. It then checks the gates: a real typed prompt, deduplicated by `prompt_id`, and not a subagent hand-back (a prompt starting with `<agent-message`, which the JSONL stores as `isMeta`, or a `<task-notification>` prompt); not a headless run; 5 words or more. A subagent's task prompt never reaches this hook (Main conversation and subagents, above). If they pass, it sends the prompt and `session_id` to the daemon and returns at once. It injects nothing else; the search runs in the daemon's background, not in an `async` hook. If the daemon is not reachable, the hook starts it (section 8) and this prompt gets no recall.
   - Explicit: the skill sends the query and the current session id (`CLAUDE_CODE_SESSION_ID` from its command's environment) to the daemon and waits, showing progress, under a long command timeout. In a subagent that id is the main session's, which step 4 leaves out. Explicit requests run concurrently, each with its own `claude -p`, so several subagents can search at once; the kill rule of step 2 applies only to interactive searches.
2. **Mark the search.** Interactive only: the daemon writes `pending/<session_id>.running`, which the Stop hook watches (step 9). If a search for this session is still running, the daemon first kills its `claude -p` and drops its result: the new prompt is what the user is on now, and the old result could only arrive labelled as one prompt old. A killed call is recorded in the ledger as failed with the token counts it reported, if any.
3. **Embed the query** in the daemon, with the prefix and 2,048-token cut of section 3 (Chunk vectors), with the model already loaded: 38 ms for 13 words and 84 ms for 60 words (measured, median of 5), off the prompt's critical path.
4. **Hybrid ranking** (section 6.1) over all indexed sessions, for query q, session s and current project P:

   ```
   v(s)      = max over chunks c of s: cos(q, c) + 0.05 · [project(s) = P]
   k(s)      = max over messages m of s: BM25(q, m) · (1.05 if project(s) = P else 1)
   fused(s)  = 1/(60 + rank_v(s)) + 1/(60 + rank_k(s))       (second term 0 without a keyword hit)
   decay(s)  = 0.68 + 0.32 · 0.5^(age_days(s) / 90)         age = now − last typed prompt of s
   final(s)  = fused(s) · decay(s)                           candidates are the top sessions by final(s)
   ```

   Interactive mode leaves out the current session and sessions already injected in this conversation. A session counts as injected once the daemon has written it into a pending result for this conversation, whether or not it was delivered. That list lives in `pending/<session_id>.injected`, so it survives a daemon restart. Explicit mode leaves out the current session too, also when a subagent runs it: the main conversation already holds that session and passes on what a subagent needs, and its hits would take candidate slots from other sessions.
5. **Threshold.** Interactive only, and only when every candidate of step 6 has vectors: if the best chunk cosine over the sessions left after these exclusions (vector rank 1, not the fused rank 1) is below the interactive threshold (`interactive_threshold`, set in section 9), stop. A keyword-only candidate has no cosine, so when any candidate lacks vectors the threshold is skipped and Haiku's `needs_past` answer (section 6.2) is the only gate. On stop: remove the `.running` file, inject nothing, write no ledger record.
6. **Take the candidates:** the top sessions by final score, as many as the table above gives for the mode. Explicit mode prints its top 10 at once, with date, project, first prompt and final score, before Haiku runs.
7. **Haiku search** (section 6.2), in one `claude -p` process per question, at one or two levels by the level rule after the table above. If the call fails (timeout, error, malformed output after its one retry), the daemon kills the process, records the failed call in the ledger and, for an interactive search, removes `.running` and writes no pending file; an interactive prompt gets no recall and is not retried later, and an explicit request prints the failure. A rate-limit or usage-limit error is not a failure: the search waits for the reset (section 3.1).
8. **Select the result** (section 6.3): `yes` nodes become pointers, with the `maybe` fallback, the per-mode caps and the pairing-rule excerpts. Interactive only: if Haiku answered `needs_past: false` (section 6.2), there is no result; the daemon removes `.running`, writes no pending file and keeps the call record in the ledger.
9. **Deliver.**
   - Explicit: the skill prints the result in the format of section 7 into the context that ran it, the main conversation or a subagent, which reads it and answers.
   - Interactive: the daemon writes `pending/<session_id>.json`, then removes `.running`. The first of these delivers it:
     - **Next tool call.** A sync PreToolUse hook runs `test -f` on the pending file at every tool call, so the common case starts no Python. If the file exists, the hook claims it with an atomic rename into `delivered/` and injects it as `additionalContext`, so parallel tool calls deliver it once. Every delivery (PreToolUse, Stop, UserPromptSubmit) also sets `"suppressOutput": true`. An interactive session with the flag on and off (Claude Code 2.1.311, 2026-12-02) showed that the terminal prints no `additionalContext` for PreToolUse and UserPromptSubmit either way, and prints Stop `additionalContext` under `Stop hook feedback:` either way; the hooks documentation describes no way to hide it. So Stop injects one short line naming the delivered file (next step) and the result text stays in that file. A subagent's tool call never takes the result (Main conversation and subagents, above).
     - **End of a text-only answer.** A sync Stop hook runs `test -f` on `.running` and the pending file, so a turn with no search in flight starts no Python. Otherwise it polls until the pending file appears, `.running` disappears with no result (threshold stop or failed search, then it exits 0 at once), or 15 s pass (hook `timeout` 20). It claims a result the same way and returns `{"hookSpecificOutput": {"hookEventName": "Stop", "additionalContext": "session-recall: historical context from past sessions is in <delivered file>. Read it only if useful."}}`. Claude reads the file and answers again in the same turn, without the user typing. It delivers only a result with at least one `yes` node, because Claude replied even to an irrelevant result with "my earlier answer stands"; a `maybe`-only result waits for the next tool call or prompt. The next Stop carries `stop_hook_active: true` and the hook exits 0, so it cannot loop. Probed in `claude -p` and in an interactive session (2026-12-01), where the terminal labels it `Stop hook feedback:`: `additionalContext` made Claude answer again with no `stop-hook-error` notification, while `decision: block` did the same but raised "Stop hook error occurred". This hook is separate from the async Stop hook that indexes new text. A finishing subagent fires SubagentStop, not Stop, and takes nothing (Main conversation and subagents, above).
     - **Next prompt.** If neither hook took it (no main-conversation tool call followed, and the Stop wait timed out or the result had only `maybe` nodes), the next UserPromptSubmit injects it in step 1, labelled `for your previous question: "<question>"` (section 7). A result more than one typed prompt old is dropped; a subagent hand-back does not count as a prompt.
10. **Ledger.** The daemon writes the Haiku call records as the search runs, and a recall record once the agent received the result (section 8.1); it then deletes the claimed file in `delivered/`.

**Injection rules (interactive)**

The gates of steps 1, 4 and 5 and the caps in the table above decide what is injected. Hook output is capped at 10,000 characters. Over the cap, Claude sees only a 2,000-character preview.

**Timing.** Interactive: one Haiku message after embedding, estimated at about 5 to 7 s from the prompt (a single call measured 5.6 to 6.3 s; the validation run's 28 single-level searches averaged about 5.6 s each, 4 at a time); not measured end to end. Explicit: the two-level search over 30 candidates takes the time measured in section 6.4.

**Why not `asyncRewake`.** This was tested with `claude -p` on 2026-12-01.

- During a tool call, the rewake output arrived attached to that tool's result.
- During a text-only answer, the answer was not interrupted. Instead Claude was woken into a new turn and wrote an extra reply nobody asked for.
- The rewake turn fired UserPromptSubmit again, which loops without a guard.
- Claude received the output framed as `Stop hook blocking error from command "UserPromptSubmit": …` and treated it as an error notice.

The pending file with PreToolUse and Stop delivery reaches Claude within the same turn without these problems.

## 6. Search details

### 6.1 Hybrid ranking

Vector search and keyword search each rank the sessions; the ranks are fused. The project boost changes each session's score before ranking, so it acts by moving the session's rank in each list. The recency decay multiplies the fused score, so it moves the session's rank in the fused order by a fixed amount. The formula is in section 5, step 4; this section gives the reasons for each part.

- **Keyword rank:** the query goes to the tantivy index as a BM25 query with punctuation stripped, so quotes, colons and brackets in a prompt cannot break tantivy's query syntax; top 500 messages.
- **Recency decay:** a multiplicative decay function on the fused score, exponential with a floor: half-life 90 days, floor 0.68. A session's age is the time since its last typed prompt, so a session resumed weeks later counts from the resume. The weight is 1.0 at 0 days, 0.84 at 90 days, 0.70 at one year and never below 0.68. Applied after fusion, the decay is a fixed rank shift: an old session ranked first in both lists ties with a new session ranked `61/decay − 60` in both, so a 5-year-old perfect match equals yesterday's 30th match (12th at 90 days). Before fusion its effect would depend on how bunched each list's scores are, so it would differ between the vector and keyword lists and between corpora. Both values are config (`decay_half_life_days` 90, `decay_floor` 0.68).
- **Fusion:** reciprocal rank fusion (`fused(s)` in the formula). A session has vectors when the `vectors` flag in its `meta.json` is set; indexing a session whose vector rows are already in the store sets it; ranking, stand-ins and the interactive threshold all use that flag. A session without vectors has no vector rank, so its fused score is its keyword term alone; a session with vectors that also matches the keywords ranks above it. The interactive threshold tests the raw best chunk cosine, with no boost or decay, not the fused score.

- **Best message:** the same fusion, one level down, picks the message that best answers the query inside a session (for its stand-in, section 6.2) or inside a node (for the pairing rule, section 7). Messages are the typed prompt and Claude's text messages, each identified by its JSONL line, which both lists share: every chunk belongs to one message, and every keyword document is one message. The vector list ranks the scope's messages by their best chunk cosine; the keyword list ranks those among the query's top 500 BM25 hits by score. The fused score is `5/(10 + rank_v(m)) + 1/(10 + rank_k(m))`, a term being 0 when the message is not in that list. The node is picked first: `node(n) = max fused(m) + 0.5 · second-highest fused(m)` over the messages of node `n`, because the answer usually sits next to another message on the same topic, while a typed prompt that restates the question scores high alone. The highest `fused(m)` inside the winning node is the best message; a tie goes to the earlier node and the earlier message. A scope without vectors uses the keyword list alone, and one with no keyword hit the vector list alone. Project boost and recency decay are left out, because every message in a session shares the same project and age.
  The constants come from the validation set (section 9) on 2026-12-02: with the session formula's `1/(60 + rank)` at message level, the stand-in window of 4 of the 22 rows (2, 11, 18, 22) came from outside the labelled node, and no value of the constant alone, no tie rule and no vector weight fixed more than one of them. A grid of 2,625 settings over the constant (3 to 15), the vector weight (1.5 to 5), the second-message share (0.2 to 0.8), a typed-prompt discount and the tie rule found 38 that put all 22 windows in a labelled node; `10 / 5 / 0.5` has the widest worst-row margin among those without a prompt discount, 0.9% on row 2. The region is narrow, so these numbers fit the labelled rows and a held-out set is the check that they hold.

Measured 2026-12-01 on 26 questions: keyword alone over the full corpus put all 26 targets in its top 30, 16 in its top 3 and 24 in its top 10. On a 57-session sample, vectors alone missed 3 targets from the top 1 and fusion found all 26 at rank 1. Vectors over the full corpus were not measured: embedding it takes 13 to 17 hours (measured, section 4). So the fused rank of the targets, which sets the interactive candidate count, was estimated from a sample instead (section 9). The recency decay was not part of these measurements.

### 6.2 Haiku search

The search follows PageIndex: Haiku reads a structure of short descriptions and picks what likely holds the answer. Sessions without summaries are not summarized on the spot; they enter with stand-in text, and a session the result points into is queued for its summaries and vectors (section 4).

**One process per question.** The daemon starts one `claude -p` and sends each level as a user message, so the CLI starts once and a second message reads the first from the prompt cache. Two messages in one process took 8.0 to 9.6 s against 11.3 to 12.7 s for two separate calls (measured). The process is closed after the last answer, so no question sees another's context.

```
claude -p --no-session-persistence --model haiku --safe-mode --effort medium
       --system-prompt <SEARCH_PROMPT> --tools '' --json-schema <PICKS_SCHEMA>
       --input-format stream-json --output-format stream-json --verbose
```

- `--effort medium`, with thinking on, is pinned for every Haiku call of the plugin. Haiku writes about 150 to 240 thinking tokens even for a one-line answer.
- `PICKS_SCHEMA` is the same for every message: `{"needs_past": true | false, "picks": [{"id": "<item id>", "verdict": "yes" | "maybe"}]}`. Items left out count as no.
- `SEARCH_PROMPT`: "You filter past Claude Code sessions for a question. Each message gives the question and a list of items (sessions or prompt nodes), each with an id. First set needs_past: true if the question asks about, or depends on, earlier work, decisions, findings or people from past sessions, explicitly or implicitly (why, who, what, how, or a statement that points at them); false for a request about the current task only. Then return only the items that likely contain the answer, with verdict yes or maybe. Prefer yes for the best matches."
- `needs_past` is the interactive gate for prompts that need no recall. In interactive mode a `false` answer ends the search with no result (section 5, step 8), whatever the picks. Explicit mode ignores it, because the user asked for recall.
- Each message is one stdin line, `{"type": "user", "message": {"role": "user", "content": "<body>"}}`, whose body is the JSON `{"question": "<prompt>", "items": [...]}`. The daemon then reads stdout lines until an event with `type: result`, takes `structured_output` from it, and only then sends the next message; it closes stdin after the last answer. `--output-format stream-json` needs `--verbose` in print mode. Each `result` event's `usage` goes to the usage ledger as its own call record (section 8.1). The runner strips inherited session variables from the child's environment, as for every Haiku call (section 3.1).
- With 3 candidates, item ids still follow the session numbering, so a node of the second candidate is `s1n<j>`; item numbers are positions in the candidate list, mapped back to session ids by the daemon.

**Session item** (two-level only, message 1): `{"id": "s<i>", "project": ..., "date": ..., "prompts": <count>, "summary": <session_summary>}`. A session with no summary yet gets a stand-in of at most 600 characters: its first 3 prompts, then about 300 characters of its best message (section 6.1), read from the mirror by its JSONL line, because the keyword index does not store `body`. The cut is centred on the first query term found in the message after stemming; with none found, it starts at the `char_start` of the message's best chunk when the message has vectors, or else at the message start. Haiku's `yes` and `maybe` sessions go on to message 2. If it keeps none, the search ends with no result.

**Node item** (single-level message, or two-level message 2): one per prompt node of each session in the message, `{"id": "s<i>n<j>", "text": "<prompt, 200 chars> -> <node summary>"}`. A node with no summary yet uses its longest Claude reply, cut to 300 characters. Testing sent up to 328 nodes (69K tokens) in one message. If the message would pass 100K tokens, sessions are dropped until it fits: in two-level search the `maybe` sessions first, then the lowest final score; in single-level search the lowest final score.

**Levels.** A third level, groups of 5 prompts between session and prompt, was tested and dropped: on 9 questions over long sessions it found 6 answers where two levels found 7, and took 12.7 s against 10.8 s on average, because every extra message costs a round trip of 3 to 5 s while the input size barely matters (a 69K-token message took 4.4 s).

### 6.3 Result

The `yes` nodes become pointers. When there is no `yes`, at most one `maybe` node per session is used, marked "possible". Unknown ids are dropped; if none of the returned ids is known, the message is retried once. The per-mode caps are in the section 5 table; sessions are taken by final score, and nodes in the order Haiku returned them. Each pointer carries the excerpts of the pairing rule (section 7).

### 6.4 Measured

2026-12-01, `--effort medium`, stand-in summaries cut from prompt and reply text, two-level search over 30 candidates: message 1 about 5.8K tokens in 3.6 to 6.6 s, message 2 11K to 69K tokens in 3.8 to 7.4 s, 8.4 to 12.4 s end to end. On 9 questions over sessions of 30 to 270 prompts it found 7 answers; both misses were dropped at the session level, one of them because the stand-in header of a 270-prompt session showed only its first prompts. Single-level search over 3 candidates is timed in section 5 (Timing).

## 7. Output format

The same format is used in both modes. Example of a late delivery, built from real records in the validation set. The question is made up, and the one-line summaries are hand-written stand-ins for Haiku's:

```
session-recall: historical context from past sessions, for your previous question: "why do slow scenarios show up as ERROR in the claudezero test runner?"
Now: 2026-12-01 14:05+0100. These are records of earlier conversations, newest first, not current facts. Code, files and decisions may have changed since, and a later record may replace an earlier one. Treat them as a starting point and check what still holds before you rely on them. Read only if useful.

1. 2026-09-25 20:16+0200 · /Users/ivan/Repos/kimai/kimai-playwright-src · session "can you find another paper for QA human tests I dont like this one"
   jsonl: /Volumes/Home/.claude/projects/-Users-ivan-Repos-kimai-kimai-playwright-src/338bcddd-13a1-48d6-aec1-b5fb5b6e5257.jsonl (L62-111)
   mirror: /Volumes/Home/.claude/session-recall/sessions/338bcddd-13a1-48d6-aec1-b5fb5b6e5257/mirror.md (L31-49)
   Picked the Leotta et al. EASE 2024 paper to replace the Garousi citation in time-comparison.md
   - 2026-09-25 20:16 asked (jsonl L62): "lets tak 1"
   - 2026-09-25 20:17 longest (jsonl L97): "Found real source. … Real paper: M. Leotta, H. Z. Yousaf, F. Ricca, B. Garcia, …"

2. 2026-09-03 23:12+0200 · /Users/ivan/Repos/claudzero/claudezero · session "can you implement the tasks/ISSUE-058c"
   jsonl: /Volumes/Home/.claude/projects/-Users-ivan-Repos-claudzero-claudezero/e83b404f-2374-44e4-830f-f09111df25fe.jsonl (L1075-1462)
   mirror: /Volumes/Home/.claude/session-recall/sessions/e83b404f-2374-44e4-830f-f09111df25fe/mirror.md (L180-235)
   Added evidence lines to all 46 ISSUE-058c criteria and fixed wallclock budgets sized per command instead of per script
   - 2026-09-03 23:12 asked (jsonl L1075): "why haven't you added > YYYY-MM-DD HH:MM±HHMM <short evidence> below each ac?"
   - 2026-09-03 23:24 hit (jsonl L1313): "Confirmed a real, reproducible bug: `M-001`'s `CLAUDEZERO_WALLCLOCK_BUDGET=55s` was derived from the original per-command budget text …"
   - 2026-09-03 23:37 longest (jsonl L1459): "… markers were sized for "longest single command" (the old per-block model), not "whole script total" …"
```

**Historical frame.** Recalled records may be outdated, and the same question may have had different answers over time. The output says so: it starts with the `session-recall:` tag (the plugin and skill name), states the current time, and tells Claude to treat the records as a starting point and check what still holds. The header names the question it answers. A same-turn delivery and explicit mode use `for "<question>"`, and a delivery at the next prompt uses `for your previous question: "<question>"`.

**Items.** Each item is one pointer, sorted newest first by the time of its prompt, so a later answer comes above an earlier one. Items are not grouped by session, and each repeats its session's paths. Each excerpt carries the local time of its JSONL record. Inside an item the excerpts stay in conversation order: `asked`, then `hit`, then `longest`.

The mirror is cheap to read. The JSONL range is there for when Claude needs the tool results the mirror leaves out. Real output uses full absolute paths.

**Pairing rule.** Each pointer carries excerpts of the dialogue, so Claude sees the question and its answer without opening a file. The hit is the node's best message (section 6.1), found with the same fusion of vector and keyword ranks as the session stand-in. A node with no vectors and no keyword hit takes its prompt as the hit.

- The hit is the node's prompt: the pointer carries the prompt (`asked`) and the node's longest Claude message (`longest`).
- The hit is a Claude message: the pointer carries that message (`hit`), the node's longest Claude message if it is a different one (`longest`), and the node's prompt (`asked`).

The longest message is used because it is usually Claude's full answer or closing summary. The first message after a prompt is often a status line ("Checking repo…"), and the last one is often a follow-up question. On the validation set, the longest message holds the answer in 22 of 22 queries, the first in 12 and the last in 17. A short answer is still delivered when the search hits it, as `hit`. Excerpts are trimmed so the whole output stays under 10,000 characters: 6 pointers with 3 excerpts each leave about 400 characters per excerpt.

## 8. Runtime and storage

- **Platforms.** The plugin runs on macOS, Linux and Windows. On Windows, Claude Code runs hooks through Git Bash, so the hook wrappers are bash on every system. Where a system needs its own mechanism, this section names it per system.
- **Daemon.** One per user. On macOS and Linux it listens on a unix socket in `~/.claude/session-recall/`, created with mode 0600. If that path exceeds the socket path limit (104 bytes on macOS, 108 on Linux), the socket goes into a private folder with a short path: `$XDG_RUNTIME_DIR/session-recall/` on Linux when that variable is set, otherwise `session-recall-<uid>/` under the system temp folder, created with mode 0700. The daemon and the hooks use that folder only when its owner is the user and its mode is exactly 0700, so another local user cannot plant a socket there and read the prompts sent to it. Python 3.9 on Windows has no unix sockets, so there the daemon listens on `127.0.0.1` on a free port and writes the port and a random 32-byte token to `~/.claude/session-recall/daemon.json`, which only the user's profile can read. Every request carries the token, and the daemon drops a connection without it. Any hook that cannot reach the daemon starts it in the background under a lock on `~/.claude/session-recall/daemon.lock`: `fcntl.flock` on macOS and Linux, `msvcrt.locking` on Windows. A leftover socket file or `daemon.json` from a crash does not count as running; only a connection that answers counts. The daemon keeps the model and vector matrices in RAM, serves queries, runs the indexing workers, the interactive and explicit searches and the sweep, and exits after 5 minutes with no queries and an empty queue. When the daemon is down, the hook injects nothing instead of blocking. The daemon reports its plugin version. A hook that sees a version other than its own tells the daemon to exit, starts the new one, and injects nothing that turn. The 3-minute and 5-minute timers are config values, so tests can shorten them.
- **Background embedder.** Background embedding (section 4, Vectors on the go) runs in one child process, never in the daemon, capped at 30% of the whole machine (about 2.4 of 8 logical CPUs). The cap comes from three parts: onnxruntime limited to 2 threads, a duty cycle that sleeps after each batch until the child's own CPU time (`time.process_time()`) averages 30% or less of wall time × `os.cpu_count()`, and a low scheduling priority: `nice` plus `taskpolicy -b` on macOS, `os.nice(19)` on Linux, and `IDLE_PRIORITY_CLASS` (a `subprocess` creation flag) on Windows. Sessions in the wanted map go to the front of its queue, behind new Stop-hook text (section 4, Vectors on the go).

  The child returns vectors to the daemon over a pipe, which the daemon saves, so the daemon stays the only writer. It exits when that pipe reaches end of file, so a killed daemon leaves no worker behind. Query embedding runs in the daemon at normal priority and uncapped, so it runs ahead of the low-priority child.
- **Index workers.** The keyword indexing runs in two modes. **Full speed** runs from setup's history pass and when the user picks `100% load` for `/session-recall index`: the daemon starts `max(1, os.cpu_count())` worker processes, one per logical CPU Python reports and at most one per session still to index. The count is read at the start of each full-speed run and the code has no operating-system specific call. A worker parses in pure Python, which holds the GIL, so it uses one CPU whatever its thread count, and only more processes put more CPUs on the parse; workers set no thread count. The 2 threads per process of the embedding measurement (section 4, No history backfill) belong to onnxruntime, which runs outside the GIL, and apply to the embedder only. **Capped** is the mode of every other caller (the 5-minute sweep, the Stop hook, `index` with `30% load`, `--capped`, a single session id): one worker at the background embedder's low scheduling priority (above), under the same 30% cap, which is the sum over the worker and the daemon's commits (a duty cycle on their CPU time).

  A worker only runs `indexer.prepare` (read and parse one JSONL, no write) and returns the nodes over a pipe; the daemon commits (fork resolution, mirror, tree, keyword documents, `meta.json`, section 3, step 7), so it stays the only writer. The daemon commits finished sessions in groups of at most 16 with one keyword commit per group (section 3, step 7), so the serial writer pays the commit's disk wait once per group and not once per session. Sessions are handed out newest first and committed in that order, a group being a run of consecutive sessions, so the index equals the serial one, a stop leaves no gap behind the date reached (the date and the count advance when a group's `meta.json` writes are done), and a rerun continues because the unchanged check skips the committed sessions. Workers end when their pipe closes, so a stopped or killed setup, whose connection the daemon sees close at the next session, leaves none behind. `index` for a period or every session asks the daemon for the per-session progress parts that setup uses, so a client that goes away stops the pass.
- **Python.** The plugin ships no Python. It runs on any Python 3.9 release (3.9.x); section 8.2 lists where it comes from on each system, and **None found** below gives the install fix. Setup searches for the interpreter once and builds the venv from it. Hooks and the daemon then run the venv's own `python` by its fixed path, so they never search. The search has no cache: its result is the venv.

  **Search order.** Setup takes candidates in this order and accepts the first one that passes every check that applies to it:

  1. **Override.** `SESSION_RECALL_PYTHON`, if set and not empty. Naming an interpreter is the user's explicit trust decision, so it skips the path check below. It must still be an executable, non-empty file and pass the probe. If it fails, setup prints `SESSION_RECALL_PYTHON=<value> is not Python 3.9, ignoring it` and goes on to step 2.
  2. **`python3.9`, then `python3` on `PATH`.** Linux distributions and the Windows installer often name a non-default Python `python3.9`, so that name is tried first. For each `PATH` entry, in order, the candidate is `<entry>/python3.9`; then the same walk runs for `<entry>/python3`. Empty and relative entries (`""`, `.`, anything not starting with `/`) are skipped, because they would point into whatever folder setup runs in. Unlike a shell lookup, a candidate that fails a check does not end the search: setup moves on to the next entry.
  3. **`python` on `PATH`.** The same walk for `<entry>/python`.
  4. **Fixed paths.** Hook and skill environments can have a stripped `PATH`, so setup then tries `/opt/homebrew/bin/python3.9`, `/opt/homebrew/bin/python3`, `/usr/local/bin/python3.9`, `/usr/local/bin/python3`, `/usr/bin/python3.9` and `/usr/bin/python3`, in that order.

  **Checks for steps 2–4,** in this order. A candidate that fails one is rejected with that reason:

  1. **Exists.** The path is an executable file (`-x`) and not empty (`-s`).
  2. **No `..`.** The path, as written, has no `..` component (`/../` inside or `/..` at the end). A textual prefix check could otherwise be fooled by `/usr/bin/../../tmp/x/python3`.
  3. **Trusted location**, passed by either rule:
     - **Known prefix:** the path, as written, starts with `/usr/bin/`, `/usr/local/bin/`, `/opt/homebrew/bin/` or `/opt/homebrew/opt/`. These folders are writable only by root or the admin who installed Homebrew.
     - **Owned and closed:** the path is resolved through every symlink to its real file. Both the real file and its folder are owned by the effective user (`-O`), and neither is writable by group or others: the group and other digits of the octal mode (`stat -f '%Lp'` on macOS, padded to three digits) are not 2, 3, 6 or 7. This admits version-manager shims (asdf, pyenv, mise) under the user's home and rejects a planted `python3` in `/tmp` or another user's folder. It never runs the binary.
  4. **Probe**, applied to every candidate including the override: `<candidate> -c 'import sys; sys.exit(0 if sys.version_info[:2] == (3, 9) else 1)'`, with a 10-second timeout, must exit 0. The probe uses Python code because a shell would also accept a bare `-c ''` and exit 0. The binary runs only after it has passed checks 1–3.

  **None found.** Setup prints each candidate it tried with the check that rejected it, then the fix for the system it runs on, and always the option to set `SESSION_RECALL_PYTHON=/path/to/python3.9`:
  - **macOS:** run `xcode-select --install` when `xcode-select -p` fails, because without the Command Line Tools `/usr/bin/python3` is only a stub that opens an install dialog.
  - **Linux:** install Python 3.9 from the distribution if it still packages it (for example `python3.9` and `python3.9-venv`), or with pyenv or uv.
  - **Windows:** install the Python 3.9 release named in section 8.2 from python.org. Setup then stops; every hook stays a no-op.

  **Hooks never block.** Every hook command is a shell wrapper that runs the venv's `python` only if that file exists and is executable, and always ends with exit status 0, also when Python is missing, crashes or its output cannot be written. Claude Code treats a non-zero PreToolUse status as a failed tool call, so a broken plugin would otherwise block every tool use. Diagnostics go to the plugin log, not to stderr.

  On this Mac the search finds no `python3.9`, rejects the asdf `python3` on `PATH` (3.12.10, by the probe) and `/usr/local/bin/python3` (3.15.0, by the probe), and accepts `/usr/bin/python3` (3.9.6).

  **Linux and Windows.** The search above is the POSIX search. These rules add what Linux and Windows need.

  - **Detecting the system.** Windows means Claude Code runs hooks through Git Bash, MSYS2 or Cygwin: `$OSTYPE` starts with `msys` or `cygwin`, or `uname -s` starts with `MINGW`, `MSYS` or `CYGWIN`. Anything else follows the POSIX rules above.
  - **Finding bash for the hook wrapper.** The hook command tries `bash`, `/bin/bash`, `/usr/bin/bash`, `/usr/local/bin/bash` and `/opt/homebrew/bin/bash` in turn and runs the wrapper with the first that exists. If none exists, it exits 0. When `${CLAUDE_PLUGIN_ROOT}` does not hold the wrapper (a stale root after an update), it uses the highest-versioned sibling folder named `<major>.<minor>.<patch>`.
  - **Linux.** The POSIX rules apply unchanged, with one more known prefix, `/home/linuxbrew/.linuxbrew/bin/`, and one more fixed path at the end, `/home/linuxbrew/.linuxbrew/bin/python3`. The mode for the ownership rule comes from GNU `stat -c '%a'`, which can print fewer than three digits (`2` for mode 0002), so it is zero-padded to three digits before the group and other digits are read; the same code tries `stat -c '%a'` first and `stat -f '%Lp'` second, so it works on both systems. Symlinks resolve with `realpath`, then `readlink -f`, then `cd -P` into the parent folder and `pwd -P`, for systems that lack the first two.
  - **Windows candidates.** Each `PATH` entry is tried as `<entry>/<name>`, `<entry>/<name>.exe`, `<entry>/<name>.bat` and `<entry>/<name>.cmd`. After `python3.9`, `python3` and `python`, the search tries the `py` launcher, which is called with `-3.9` in front of the script arguments, so it starts an installed 3.9 even when a newer Python is the default. The ownership rule is skipped, because Git Bash fakes file owners and modes. The trusted locations are, in Git Bash path form (`/c/...`, any drive letter):
    - `/<drive>/Program Files/Python<digits>/…` and `/<drive>/Program Files (x86)/Python<digits>/…`, where `Python` is followed by `2` or `3` and then digits only, so a folder named `Python3-evil` does not match
    - `/<drive>/Python3<digits>/…`
    - `/<drive>/Users/<user>/AppData/Local/Programs/Python/…`
    - `/<drive>/Users/<user>/AppData/Local/Microsoft/WindowsApps/…`
    - the shims `/<drive>/Users/<user>/AppData/Local/mise/shims/…` and `/<drive>/Users/<user>/.pyenv/pyenv-win/shims/…`
    - exactly `/<drive>/Windows/py.exe` and `/<drive>/Windows/pyw.exe`
    - any path containing a `WindowsApps` folder, matched without regard to case
    - `%RUNNER_TOOL_CACHE%\Python\3.9.*\x64\python.exe`, only when the environment variable `RUNNER_TOOL_CACHE` is set (GitHub Actions sets it); its value goes through `cygpath -u` before the prefix match. Any local user can create `C:\hostedtoolcache`, and Windows has no ownership rule.
  - **Microsoft Store stubs.** A candidate inside a `WindowsApps` folder may be a real Store install or an alias stub that only opens the Store. It counts as real only if a `timeout` command exists and either check passes, each with a 2-second limit and a 1-second kill grace: (1) running it with `-c 'import sys; open(sys.argv[1], "w").write("ok")' <temp file>` writes `ok` into a temp file, whose path goes through `cygpath -w` when available; or (2) its `--version` output starts with `Python <digit>` and contains none of `not found`, `install`, `store` or `Microsoft`.
  - **No console window.** When standard output is not a terminal, a hook started through `python.exe` or `python3.exe` runs `pythonw.exe` from the same folder instead, and `py.exe` is swapped for `pyw.exe`. This stops a console window flashing at every hook. The swap happens only if the twin is an executable, non-empty file in a trusted location, is not inside `WindowsApps`, and runs `-c ""` successfully within 2 seconds.

  The plugin has its own venv at `~/.claude/session-recall/venv`, so packages installed elsewhere on the machine never mix with its own:
  - The venv is created with `python -m venv` without `--system-site-packages`, so the interpreter's site-packages stay invisible. A venv also turns off the user site-packages (`~/Library/Python/3.9`).
  - Hooks and the daemon start the venv's `python` with `-E -s`: `-E` ignores `PYTHONPATH`, `PYTHONHOME` and the other `PYTHON*` variables, and `-s` keeps the user site off. `-I` is not used, because it also drops the script's folder from `sys.path`, and the plugin imports its own modules from there.
  - pip runs as the venv's `python -m pip`, never a `pip` found on `PATH`.

  Setup builds the venv from that interpreter with the packages of section 8.2. The venv's interpreter is `venv/bin/python` on macOS and Linux and `venv/Scripts/python.exe` on Windows. With Python 3.9 and `--only-binary=:all:`, the same 40 packages resolve on every system and CPU in section 8.2 (checked 2026-12-01), and onnxruntime's wheels set the version floors listed there. All plugin code must run on Python 3.9: no `match`, and no `X | Y` type unions evaluated at runtime. fastembed 0.7.4 on Python 3.9.6 gives the same nomic-embed-text-v1.5 vectors as fastembed 0.9.1 on 3.12 (measured 2026-12-01 on 3 texts, one past 512 tokens: largest difference 1.05e-7, cosine 1.0). The embedding model is downloaded with retries into `~/.claude/session-recall/models` (Setup, below).
- **Setup.** Neither `/plugin install` nor `npx skills add` has an install hook, so setup is an explicit foreground command, `/session-recall setup`, which the user runs once. Until setup has written its finish record (after step 4 and the daemon start, before the history pass), SessionStart adds the notice `session-recall: not set up yet. Run /session-recall setup (downloads a 547 MB model from Hugging Face and indexes your past sessions by keyword).`, every other skill command prints the same line, and every other hook does nothing. The command runs these steps in the chat, and each prints what it does:
  1. **Python.** Finds Python 3.9 (the Python bullet above) and builds the venv, printing each installed package with its version. While pip installs, it prints a progress line for each package it meets, in the bar style of the keyword index (`━━━╸────────────────────────── 10% · numpy package · completes in about 1m 34s`), the packages together 90% of the bar, each an equal part (1/41 of it, the package count of section 8.2), and 100% only when pip exits 0, and keeps pip's whole output in `pip.log`.
  2. **Model.** Before it starts, it prints the source, revision, file list, total size and destination folder. It then prints a progress line every 5% in the bar style of the keyword index, for example `━━━╸────────────────────────── 10% · 20/512 MB · completes in about 8m 59s` (MB done of total, time left), and at the end the sha256 result and the final path. The files come from `https://huggingface.co/nomic-ai/nomic-embed-text-v1.5` at the pinned revision, with the file list, sizes and sha256 values from section 8.2. The plugin's own downloader fetches them with HTTP range requests into `~/.claude/session-recall/models`, in the Hugging Face cache layout (`models--nomic-ai--nomic-embed-text-v1.5/` with `refs/main` and `snapshots/<revision>/`). Every file is moved into place only after its sha256 passes. fastembed then loads the model with `cache_dir` set to that folder and `local_files_only=True`, so it never downloads anything itself (tested 2026-12-01: it loaded a copy of the cache folder offline and returned 768-dim vectors).
  3. **Retention.** Raises `cleanupPeriodDays` and prints the old and new value.
  4. **Hooks (skills install only).** When setup runs without `${CLAUDE_PLUGIN_ROOT}` (an `npx skills add` install), it writes every hook of the plugin's `hooks/hooks.json` into the `hooks` block of `~/.claude/settings.json`, with the same bash wrappers pointing at the skill's folder, and prints each entry it adds. Each entry carries a `session-recall` marker in its command, so a rerun replaces its own entries and leaves every other hook and settings key in place. Under a plugin install it writes nothing, so hooks never run twice.
  5. **Daemon, finish record, keyword index.** Starts the daemon, then writes the finish record, then indexes all history newest first (section 4, Setup, keyword index). The finish record is the gate every hook and skill command reads; it means "ready to search what is indexed", not "history fully indexed". A rerun keeps its first record time, which is the time a typed prompt must pass to count as after setup. Before the first progress line setup prints `Now the plugin indexes the previous <n> sessions, newest first.` and `Stop whenever the reach is good enough, because search would work on what is indexed so far. Run /session-recall index later to index the rest.` Progress is a pip-style line: a 30-cell bar (`━` filled, `╸` at the edge, `─` for the rest), the percent, sessions done of total, the date reached and the estimated time left (elapsed divided by the fraction done, shown as time left only, from 5% on), for example `━━━━━━━━━━━━━╸──────────────── 45% · 2,205/4,900 sessions · reached 2026-10-13 · completes in about 5m 50s`. On a terminal the line is redrawn in place; otherwise a new line comes at every 5% and at 100%. A stop by the user (SIGTERM from the Stop Task button, SIGINT from Ctrl-C) ends setup with the sessions indexed of the total, the date reached and the rerun commands; a hard kill prints nothing and leaves the same state, because a session is committed only when complete. The daemon's sweep and the Stop hook may index sessions while the pass runs; the pass counts those as unchanged. The `setup` instructions in `SKILL.md` tell the agent to run setup as a background command whose full output goes to a log file and whose environment variable `SESSION_RECALL_SETUP_STATUS` names a short status file, and to start a Monitor on the status file that checks it every 10 seconds and emits one fixed `progress update` event when its checksum changed since the last check, so the chat gets at most one update per 10 seconds (`prev=; while :; do s=$(cksum < <file>); [ "$s" != "$prev" ] && echo "progress update"; prev=$s; sleep 10; done`, 30-minute deadline). The status file holds one line per step or message and, last, only the latest progress bar line, with an empty line between every two lines and the step in front of each progress line (`2/5 ━━╸─── 10% · …`): the five `Step n/5: <verb phrase>` lines with the name only (`build Python 3.9 venv`, `download embedding model`, `raise retention`, `add hooks`, `index sessions by keyword`) (`setup.sh` writes the first, `setup.py` the rest), the two history hint lines, and the closing banner or the `Setup stopped` message; a step line replaces the bar line before it, and a failure the log explains ends it with `Setup stopped. See the full log for the reason.` On each event the agent reads the status file, prints unchanged and with no comment each non-bar line it has not printed yet and then the last line when it is a bar line different from the one it printed last, and stops the Monitor after a line starting with `Setup finished` or `Setup stopped`. The plugin log keeps every detail (packages, model plan and checksums, retention, hooks), and the agent reads it when the user asks for details. When the history pass completes, setup ends with `Setup finished. Search your earlier sessions now, for example: /session-recall where did we decide the retention period`. A Monitor event reaches `UserPromptSubmit` as a `<task-notification>` prompt, which is not a typed prompt and starts no search.

  A skill command times out after 10 minutes, and the download may take longer. Every step skips work that is already done, and the download resumes from its partial file, so when a run times out the skill runs the command again and it continues where it stopped.
- **Headless runs.** Every hook exits at once when `CLAUDE_CODE_ENTRYPOINT` starts with `sdk-`.
- **Distribution.** One repo with a Claude Code plugin manifest. `/plugin install` gives both modes. `npx skills add` finds the skill through that manifest. Both installs keep their data in `~/.claude/session-recall/`. Uninstalling the plugin leaves this folder in place. `SESSION_RECALL_DATA=<dir>` replaces this folder everywhere. Tests and the smoke CI set it to a temp folder; real users never set it. `npx skills add` installs no hooks, so `/session-recall setup` writes them itself (Setup, step 4), as token-optimizer does where plugin hooks are missing; after setup both installs give both modes.
- **Storage.** Files only. The daemon is the only writer. Each write goes to a temp file and is swapped in with `os.replace`. There is no SQLite. A session is written in the order of section 3 (Indexing algorithm, step 7). At startup the daemon deletes every `pending/*.running`, session folders without `meta.json`, and vector ids, keyword documents and wanted-map entries whose session is not in `sessions.json`, then requeues the wanted map.

```
~/.claude/session-recall/
  sessions/<session_id>/
    mirror.md          # dialogue + file paths
    tree.json          # node tree + summaries
    meta.json          # jsonl path, project, mtime, size, last typed prompt time, flags: vectors, summarized
  vectors/
    chunks-NNN.npy     # float32 segments of at most `segment_rows` rows (32,768, about 100 MB), append = new segment
    chunks-NNN.ids.npy # (session_idx, node_id, line, char_start)
  keyword/             # tantivy index segments (body indexed, sid + line stored, key)
  sessions.json        # session_idx -> session_id
  wanted.json          # session_id -> {vectors, summaries}: work a recall asked for, until done
  skipped.json         # {session id: [JSONL mtime_ns, size, status line]} of the sessions skipped as noninformative (headless run, fewer than 2 typed prompts); a JSONL with that mtime and size is not parsed again; written after the meta.json writes of a group
  pending/<session_id>.json         # result; <session_id>.running while a search is in flight
  pending/<session_id>.injected     # sessions written into a pending result for this conversation
  delivered/<session_id>-<n>.<pid>.<delivery>.json   # claimed pending results (delivery: tool, stop or prompt), until the daemon logs them
  usage.jsonl          # usage ledger, append-only
```

Everything except the summaries can be rebuilt locally from the JSONL files. After a session is deleted (section 3, Indexing algorithm, step 9), the sweep compacts the segments. A segment with fewer than `segment_rows` rows (default 32,768, about 100 MB at 768 float32 values a row) is small. When more than `max_segments` (default 64) segments are small, the sweep reads the rows of all small segments in number order and writes them again as full segments of `segment_rows` rows plus one segment with the remainder. Full segments are never rewritten, so the number of segments is not limited and grows with the index (about 2.1M chunks, 6.4 GB, per 64 full segments); only the small ones are bounded. An append of more than `segment_rows` rows is written as several segments.

**Vector search memory.** The daemon does not hold the vectors in RAM. A search opens one segment at a time as a read-only memory map (`numpy.load(..., mmap_mode="r")`), scores its rows against the query (`rows @ query`), keeps the best chunk cosine per session across segments, and releases the map before it opens the next, so the pages of the file load on demand and the operating system can evict them. The resident vector data of a search is therefore at most one segment, about 100 MB (32,768 × 768 × 4 bytes) plus its id array, whatever the size of the index; the rest is page cache the system can reclaim. A segment from an older version with more rows than `segment_rows` is scored in slices of that size. Releasing the map before the next segment, and before the search returns, lets `os.replace` swap a segment on Windows, which refuses to replace a mapped file. A cold search reads the files from disk; a warm one reads the page cache.

### 8.1 Usage stats

Haiku use has no cap, so the plugin keeps a usage ledger and reports it on request.

**Ledger.** `usage.jsonl`, append-only, written only by the daemon. Three record kinds:

- **Haiku call:** time, `purpose` (`index` or `recall`), task (summary or search; a search records one call per message, one for interactive and two for explicit), mode (interactive or explicit), session ids, the four token counts from `usage`, `total_cost_usd`, and whether the call failed or was a retry. Failed calls are recorded too, because they still use tokens.
- **Recall:** written once the agent receives a result, after every filter and the stale-result drop. It records time, mode, delivery (explicit, tool call, stop or next prompt), sessions, items and characters, plus estimated tokens. The daemon writes it when it returns explicit output. For an interactive result, it writes it when it finds the file in `delivered/`. Results dropped as stale are never delivered, so they are not counted.
- **Index:** time, session id, the new status (`keywords`, `vectors` or `summarized`) and the session's message count (typed prompts plus Claude text messages in the mirror), written when a session reaches that status.

**Prices.** The plugin keeps no price table. Each call's `total_cost_usd` comes from the `claude` CLI at call time, at list prices, and is stored with the call. So when prices change, old records keep the price of their day, and new records use the new price once the CLI knows it. The raw token counts are stored too, so totals can be recomputed. On a subscription no per-token bill exists, so the price is shown as "at API prices". Injected context gets no price, because it depends on the main session's model. Its tokens are estimated with the embedder's tokenizer, which differs from Claude's, so the figure is shown with `~`.

**`/session-recall stats [YYYY-MM|all]`.** Reads the ledger and spends no tokens. The default is the current calendar month. Example:

```
session-recall stats · December 2026 (1–31 Dec)

Recall
  items recalled  97 from 58 sessions (~52K tokens)
  Haiku           38 calls · 384K in · 6.7K out · $0.42

Indexing
  sessions        412 (18.6K messages)
  Haiku           126 calls · 3M in · 188K out · $3.71
  failed/retried  2 / 3

Total Haiku $4.13 at API prices; on a subscription it counts against your plan quota.
```

- **items recalled:** pointers the agent received, and the distinct sessions they came from. The bracket gives the estimated tokens of the injected text.
- **in:** input, cache-write and cache-read tokens added together. **out:** output tokens.
- **sessions:** distinct sessions indexed in the period. The bracket gives their messages: typed prompts plus Claude text messages, the dialogue the index covers.
- Numbers below 1,000 are exact. Larger ones use K and M with one decimal, and a trailing `.0` is dropped (6.7K, 52K, 3M).

### 8.2 Dependencies

**Python packages.** Setup installs two pinned packages into the plugin's venv (section 8, Python); pip resolves the rest. Versions are the ones resolved on Python 3.9.6, macOS x86_64, on 2026-12-01. This section is the one place that names versions; the measurements dated 2026-12-01 elsewhere in this document used the versions listed here.

| Package | Version | Role | Installed as |
|---|---|---|---|
| `fastembed` | 0.7.4 | embedding wrapper for nomic-embed-text-v1.5; the last release that supports Python 3.9 | pinned |
| `tantivy` | 0.25.1 | keyword index: BM25 ranking, `en_stem` tokenizer, memory-mapped segments; cp39 wheels for macOS (arm64, x86_64), manylinux_2_17 (x86_64, aarch64) and win_amd64 | pinned |
| `onnxruntime` | 1.19.2 | runs the ONNX model; its thread count sets the embedder's CPU use; its wheels set the platform floor | dependency of fastembed |
| `tokenizers` | 0.22.2 | the model's tokenizer; counts tokens for the 512-token chunks and the 2,048-token query cut | dependency of fastembed |
| `numpy` | 2.0.2 | vector segments (`.npy`, memory-mapped) and brute-force cosine | dependency of fastembed |
| `huggingface_hub` | 1.8.0 | the Hugging Face cache layout that fastembed loads with `local_files_only=True` | dependency of fastembed |
| `py_rust_stemmers`, `mmh3`, `loguru`, `pillow`, `requests`, `tqdm` | 0.1.5, 5.2.0, 0.7.3, 10.4.0, 2.32.5, 4.70.1 | fastembed internals (sparse models, image models, logging, progress); the plugin does not call them | dependency of fastembed |
| the rest | | transitive dependencies of the packages above (for example `protobuf`, `sympy`, `httpx`, `PyYAML`) | dependency |

The plugin's own code uses only the standard library besides these: `socket`, `subprocess`, `multiprocessing`, `fcntl` (macOS, Linux), `msvcrt` and `ctypes` (Windows), `json`, `os` and `time`.

**Model and services.**

| Dependency | What | Used for |
|---|---|---|
| Hugging Face Hub | `nomic-ai/nomic-embed-text-v1.5`, revision `e9b6763023c676ca8431644204f50c2b100d9aab`: 5 files, 547 MB: `onnx/model.onnx` (547,310,275 bytes, sha256 `147d5aa88c2101237358e17796cf3a227cead1ec304ec34b465bb08e9d952965`), `tokenizer.json` (711,396 bytes, sha256 `d241a60d5e8f04cc1b2b3e9ef7a4921b27bf526d9f6050ab90f9267a1f9e5c66`), `tokenizer_config.json` (1,191 bytes, sha256 `d7e0000bcc80134debd2222220427e6bf5fa20a669f40a0d0d1409cc18e0a9bc`), `special_tokens_map.json` (695 bytes, sha256 `5d5b662e421ea9fac075174bb0688ee0d9431699900b90662acd44b2a350503a`) and `config.json` (2,538 bytes, sha256 `9ab00bd92cee80a569f708140b7b6c1661a65891ff3765b1519e181ba2f2c92b`); the sha256 values match the Hugging Face git-blob ETags at that revision | downloaded once by setup into `~/.claude/session-recall/models` with HTTP range resume, every file checked against its sha256 before it moves into place; no network use after that |
| Claude Code CLI | `claude` on `PATH`, logged in with the user's subscription; probed with 2.1.311 | hooks, the skill, and every Haiku call (`claude -p --model haiku`, section 3.1) |
| PageIndex | `pageindex/page_index_md.py`, MIT licence | ported into the plugin with attribution (section 3, Tree); not installed |

**Operating system.**

| | macOS | Linux | Windows |
|---|---|---|---|
| Version floor | 11 or newer (`macosx_11_0` onnxruntime wheels), so macOS 12 and the Command Line Tools Python are covered | glibc 2.27 or newer (`manylinux_2_27` onnxruntime wheels) | x86_64 |
| CPU | arm64, x86_64 | x86_64, aarch64 | x86_64 |
| Python 3.9 | `/usr/bin/python3` (3.9.6) from the Xcode Command Line Tools | from the distribution (`python3.9`, `python3.9-venv`), pyenv or uv | 3.9.13 from python.org, the last 3.9 release with a Windows installer; a real Microsoft Store install also passes |
| Shell for hooks | bash | bash | Git Bash, which Claude Code uses for hooks |
| Shell tools | `test`, `nice`, `taskpolicy` | `test` | `test`, `timeout`, `cygpath` (optional, Store-stub check) |
| Daemon transport | unix socket, mode 0600 | unix socket, mode 0600 | `127.0.0.1` port with a token in `daemon.json` |
| File lock | `fcntl.flock` | `fcntl.flock` | `msvcrt.locking` |
| Low priority | `nice` plus `taskpolicy -b` | `os.nice(19)` | `IDLE_PRIORITY_CLASS` |

## 9. Validation

The validation set is `docs/session-recall-validation-set.md`: 22 queries from sessions across August to November 2026, labelled by the user on 2026-12-01. Each names its session, a primary node and other nodes that count as a hit, by the JSONL line of the typed prompt. The query types are fact, why, context (a query that shares no keywords with the session it should find), who, and indirect who (a statement that leads to a person without naming them).

**Defaults, not fits.** No user's session history is known in advance, so validation does not fit values to the author's corpus. It picks safe defaults: each value lets every labelled query in the author's corpus pass with a margin, and the margin is what carries it to other corpora. The values are educated guesses. One run takes about 15 minutes on the author's machine (i7-4870HQ), uses scripts over the raw JSONL, and can run before the plugin is built.

It sets:

- the interactive cosine threshold,
- the interactive candidate count (`interactive_candidates`: 3, 5 or 8),
- a check on the project boost, the keyword boost and the recency decay (section 5, step 4): they stay as picked unless one of them pushes a target out of the candidates,
- the share of typed prompts above the threshold, which sets the daily cost estimate (section 10).

**Run (about 15 minutes).**

1. **Keyword index, about 30 s.** Build the tantivy index over the whole corpus as in section 6.1 (measured, section 3).
2. **Vectors, about 6 min.** Embed real chunks as section 3 cuts them, with the model's own tokenizer: for each target, only its labelled nodes, then whole random other sessions until the budget ends. A target scored on its labelled nodes alone scores no higher than on its whole session, so its estimated rank is pessimistic, which is the safe side.
3. **Reworded queries, about 1 min.** One Haiku call writes a variant of each query that avoids its session's distinctive words, so the ranks also cover a user who remembers the idea but not the words.
4. **Ranks, seconds.** For each query and variant, estimate the target's final rank: the keyword rank is exact; the vector rank counts each sampled non-target session as (other sessions in the corpus / other sessions sampled). The current session, project and session ages are set as at query time.
5. **Threshold.** Take 200 random typed prompts as everyday prompts, each with its own session left out. Set the threshold to the lowest best cosine among the target queries and variants, minus 0.02, and record the share of the 200 above it.
6. **Candidate count and boosts.** Set `interactive_candidates` to the smallest of 3, 5 and 8 that holds every target's estimated final rank, plus one step of margin. Before going above 3, weigh the cost: the level rule then gives interactive mode two levels, one more Haiku round trip (section 5), and the single-level message grows with every session (up to 69K tokens measured for 8 sessions). Recompute the ranks with each boost and the decay turned off; flag any that costs a target its place.
7. **Haiku check, about 2 min.** Run the single-level interactive search for each query over its candidates, with node texts built as section 6.2 does before summaries exist, and count how many return the labelled node as `yes`.
8. **Everyday prompts, about 5 min.** Run the same single-level search on 50 of the 200 everyday prompts of step 5, each over its own top 3 candidates. Record the share answered `needs_past: true` and the share that would be delivered (needs_past and at least one `yes` node), which is how often a text-only answer gets a second answer through Stop. Step 7 must still count the labelled node as `yes` with `needs_past: true`.
9. **Record** the values, the ranks and the date in the validation log below.

**Validation log.**

- 2026-12-01: runtime checks completed, recorded in section 10 as closed: model load and query-embedding latency, the model download on the section 8.2 Python, Stop `additionalContext` and `--resume` in an interactive session. The 10-minute run followed the same day (next entry).
- 2026-12-01: 10-minute run on real 512-token chunks (i7-4870HQ; 649 s, the embedding step ran 168 s over its budget because a session is finished once started). 28 queries (22 labelled rows and 6 generated questions over long sessions) plus 28 reworded variants, 18 target sessions, 32 labelled nodes (121 chunks), 23 of 1,532 other sessions embedded whole (721 chunks), so each sampled session stands for 67. Haiku cost $0.004 for the variants and $0.13 for the 28 searches.
  - **Threshold: 0.59** (`interactive_threshold`). The lowest best cosine of a target was 0.608 (a generated question about mail-server signature checks), minus 0.02. An estimated 98% of everyday typed prompts of 5 words or more pass it, so with real chunks the cosine does not separate questions about the past from everyday prompts in this corpus. In practice the gate is the 5-word rule, and Haiku decides relevance by returning no `yes` node.
  - **Daily cost.** A search over 3 candidates cost about $0.005 at API prices. At 186 to 354 typed prompts a day, 86% of 5 words or more and 98% of those above the threshold, that is about 157 to 298 searches, or about $0.70 to $1.40 a day. Summaries add one batched call each time a new session rests 3 minutes after a turn, plus one per session a recall first points into (section 4); their cost is not measured.
  - **Candidate count: 3** (`interactive_candidates`, unchanged). 52 of 56 queries and variants had no sampled session above the target (estimated final rank 1). The other 4 had at least one sampled session above, which estimates rank 68 or worse: 2 generated questions (one with vector rank 1 but keyword rank 9, one with vector rank 134) and 2 variants (rank 68 and 401). None of 3, 5 or 8 holds every target, and 5 or 8 would not recover these 4, so the count stays at 3 with its single-level search. A sample of 23 sessions cannot tell rank 2 from rank 8: it bounds the loss, it does not fit the count.
  - **Boosts and decay: kept** (+0.05 project, ×1.05 keyword, decay half-life 90 days, floor 0.68). Turning each off changed no target's place relative to the count.
  - **Haiku check: 25 of 28** original queries returned the labelled node as `yes`, 1 as `maybe` (row 17) and 2 targets were not candidates (the two generated questions above). The candidates were the target and the best-scoring sampled sessions, so the real search faces stronger rivals than this check.

## 10. Open risks

- Closed 2026-12-01: model load and query-embedding latency. On the i7-4870HQ, importing fastembed took 0.76 s, loading the cached model 1.19 s, and a warm query embedding took the times in section 5, step 3. Embedding took 0.57 s for 500 tokens, 1.32 s for 1,000 and 3.7 s for 2,000 (measured).
- Closed 2026-12-01: hook behaviour in an interactive session (Claude Code version in section 8.2). Stop `additionalContext` shows the full text after its terminal label, not as an error, and Stop, PreToolUse and the subagent hand-back behave as in `claude -p` (section 5, Main conversation and subagents, and steps 1 and 9). The JSONL stores the hand-back as `isMeta`, so the corpus already skipped it. Superseded on 2026-12-02 for the display: the hooks set `suppressOutput: true`, and the terminal no longer shows the text for PreToolUse and UserPromptSubmit. Stop still shows it, so Stop injects only the path of the delivered file (section 5, Next tool call).
- The daemon transport, the lock and the CPU cap on Linux and Windows are designed but not measured. The smoke CI (spec, Testing Decisions) is the first run on those systems.
- Closed 2026-12-01: the model download on the macOS Python in section 8.2. Its `ssl` module is built on LibreSSL 2.8.3, and urllib3 v2 warns that it supports only OpenSSL 1.1.1+, but a download into an empty cache through an HTTPS proxy fetched all 5 files (523 MB) in 81 s with only that warning, and the model then embedded queries.
- Interactive mode sends only the top 3 by final score to Haiku, so a target ranked 4th or lower is lost. In the 10-minute run 4 of 56 queries and variants ranked below the top 3, and 5 or 8 candidates would not have recovered them either (validation log, section 9). Other users' corpora may lose more.
- `--resume` and `--fork-session` (probed in `-p` mode, 2026-12-01): `--resume` appends to the same JSONL. `--fork-session` writes a new JSONL with a new `sessionId` that copies the earlier records with the same `uuid` values (43 of 47). So copied nodes are indexed once (section 3, Indexing algorithm, step 5). Interactive `claude --resume` (checked 2026-12-01) also appends to the same JSONL with the same `session_id`.
- Old sessions stay keyword-only until a recall points into them (section 4). Interactive recall over them rests on the keyword rank, which put 16 of 26 targets in its top 3 (section 6.1), against all 26 at rank 1 for fusion on a sample; explicit recall, with 30 candidates, held all 26.
- Interactive search has no daily cap, and the threshold barely filters: nearly every typed prompt of 5 words or more triggers a search (measured, with the daily cost, section 9). A heavier user pays proportionally more.
