# Spec: session-recall plugin

Label: `ready-for-agent`

Source documents: `session-recall-design.md` leads. `research/page-index-capabilities.md` and `research/session-history-search.md` give the background facts and measurements. Where they disagree, the design doc wins.

## Problem Statement

I have months of Claude Code sessions across many projects. Earlier answers, decisions and measurements are in those transcripts, but I can't find them again. Claude starts every session without them, so I re-explain context, redo research and sometimes reach a different decision than last time.

Searching by hand is slow. The transcripts are large JSONL files full of tool output, and I don't remember which project or day a discussion happened. Claude Code deletes sessions after 30 days by default, so older history disappears.

PageIndex can find the exact place in a long document, but each search takes seconds of LLM reasoning. That is too slow to run inside the prompt hook.

## Solution

A Claude Code plugin called session-recall that finds past sessions related to what I'm asking and gives Claude exact places to read: the session's JSONL path, a compact mirror of the dialogue, and line ranges for the relevant parts.

It works in two modes:

- **Explicit mode.** I run `/session-recall <query>`. Progress is shown, and I get up to 5 sessions with pointers to the relevant parts. Claude reads them and answers.
- **Interactive mode.** On every prompt I type, the plugin recalls up to 3 related sessions in the background: hybrid search picks 3 candidate sessions and Haiku picks the prompts that answer. The result reaches Claude about 5 to 7 seconds later (estimated), at Claude's next tool call, or, when Claude answers with no tool call, as soon as Claude finishes its answer, which it then revises in the same turn. My prompt is never delayed.

Indexing runs in the background:

- Vectors are built locally, with no token cost.
- Setup indexes all my history by keywords in about 2 minutes, with no LLM call and no embedding. Vectors and Haiku summaries (through my subscription login) are made only for sessions I work in after setup and sessions a recall points into; there is no history backfill.

The plugin keeps my history from being deleted and never feeds its own indexing runs back into the corpus.

It ships from one repo in two ways. `/plugin install` gives both modes. `npx skills add` installs only the skill, so `/session-recall setup` then writes the hooks into my user settings and gives both modes too.

## User Stories

### Explicit search

1. As a user, I want to run `/session-recall <query>`, so that I can find past sessions about a topic without knowing the project or date.
2. As a user, I want to see the top 10 hybrid matches right away, with date, project, first prompt and score, so that I get something useful before the slower steps finish.
3. As a user, I want Haiku to judge the top 30 hybrid matches as sessions first, and then every prompt of the sessions it kept, so that search only finds candidates and Haiku decides what answers my question.
4. As a user, I want sessions that have no summaries yet to enter the search with stand-in text (their first prompts and a window of their best message, picked by the same fusion of vector and keyword ranks as the sessions, and each prompt's longest reply), so that recent or keyword-only sessions are searchable without waiting for summaries.
5. As a user, I want the search to return the exact prompt nodes that answer, so that I get pointers to the right place and not just whole sessions.
6. As a user, I want a progress indicator during explicit search, so that I know the wait is working and not stuck.
7. As a user, I want both levels sent to one Haiku process as two messages, with `--effort medium`, so that the CLI starts once and the search finishes in about 8 to 12 seconds.
8. As a user, I want sessions from the current project to rank slightly higher, so that related work in this repo comes first when scores are close.
9. As Claude, I want the explicit results in the same format as the interactive ones, so that I read them the same way.

### Interactive recall

10. As a user, I want related sessions attached to my prompt automatically, so that Claude uses past work without my asking.
11. As a user, I want the UserPromptSubmit hook to hand my prompt to the daemon and return at once, so that my prompts are never delayed by recall.
12. As a user, I want interactive recall to send the top 3 hybrid candidates to Haiku in a single message with all their prompts, with no session level, so that the result arrives after one Haiku round trip.
13. As a user, I want at most 3 sessions with 2 pointers each, and only above a similarity threshold, so that Claude's context is not flooded with weak matches.
14. As a user, I want prompts under 5 words skipped, so that "yes", "continue" and similar replies don't trigger recall.
15. As a user, I want the current session excluded from results in both modes, so that Claude is not pointed at the conversation it is already in.
16. As a user, I want a session injected at most once per conversation, so that the same pointers don't repeat every turn.
17. As a user, I want only real typed prompts to trigger recall, deduplicated by prompt id, so that rewakes and system turns don't cause duplicate or looping injections.
18. As a user, I want every hook to do nothing in headless runs (`claude -p` and SDK runs), so that scripts and the indexer's own calls never trigger recall or spend quota.
19. As a user, I want the Haiku search skipped when every candidate has vectors and the best chunk cosine is below the interactive threshold, and Haiku's own `needs_past` answer to gate it when a candidate is keyword-only, so that weak matches spend no quota and keyword-only history is still recalled.
20. As Claude, I want the recall result delivered at my next tool call in the same turn, exactly once even when tool calls run in parallel, so that I can use it before I finish answering.
21. As a user, I want a recall result for a text-only answer delivered when Claude finishes, through Stop `additionalContext`, so that Claude answers again with it in the same turn without me typing, and without an error label. Only if that wait times out is it delivered with the next prompt, labelled `for your previous question: "<question>"`.
22. As a user, I want recall results more than one typed prompt old dropped (a subagent hand-back does not count), and a search still running when I type the next prompt killed, so that stale pointers never show up and no Haiku tokens go to a question I have moved past.
23. As a user, I want sessions without summaries to enter interactive recall with stand-in text, and every session a recall result points into queued first for vectors and summaries, so that old history is searchable with no backfill and gets fused ranking and real summaries once a recall finds it.
24. As a user, I want injected text kept under the 10,000-character hook limit, so that Claude sees the full result and not a 2,000-character preview.
25. As a user, I want the hook to inject nothing and return at once when the daemon is down, and to start the daemon in the background, so that a broken index never blocks my work and recall comes back on its own.
26. As a user, I want no unprompted extra replies from Claude caused by recall, so that background results never start turns I didn't ask for.

### Output

27. As Claude, I want each result to list the session's date, project and first prompt, so that I can judge relevance before reading anything.
28. As Claude, I want the JSONL path and the mirror path on consecutive lines, followed by the list of pointers, so that I can find both files quickly.
29. As Claude, I want every pointer to give a mirror line range and the matching JSONL line range, plus a short description, so that I read the cheap mirror first and go to the JSONL only when I need tool results.
30. As Claude, I want absolute paths, so that I can read them with no path resolution.
31. As Claude, I want the output to start with the `session-recall:` tag and say the results are historical records and optional reading, so that I don't treat them as instructions or as current facts and check what still holds.
73. As Claude, I want every pointer to carry the matching prompt and answer as excerpts, so that I see the question and its answer without opening a file, even when the prompt alone means nothing ("lets tak 1") or the answer sits far below the prompt.
74. As Claude, I want every item and excerpt dated and the items sorted newest first, so that I can see how old a record is and which answer came later.

### Indexing

32. As a user, I want each session converted to a mirror that keeps typed prompts, Claude's text replies and the file paths touched, and drops tool results, so that indexing and reading cost fewer tokens.
33. As a user, I want markdown headings inside prompts and replies escaped in the mirror, so that only typed prompts become tree nodes.
34. As a user, I want file paths taken from tool-call fields and from Bash commands, so that a session can be found by the files it worked on.
35. As a user, I want each typed prompt to become a top-level node in the session tree, so that pointers line up with dialogue turns.
36. As a user, I want the tree built by the mirror builder itself with no LLM call, using PageIndex's markdown tree algorithm ported into the plugin, so that building trees costs no tokens and bold lines or code fences in replies never create false nodes.
37. As a user, I want each node split into 512-token chunks with a 64-token overlap and embedded locally with nomic-embed-text-v1.5, using the document and query prefixes the model expects, so that vector search is accurate and free.
38. As a user, I want one batched Haiku call per session that writes a summary for every unsummarized closed node, split into several calls only when its input passes 100K tokens, so that summaries cost about one call per session and not one per node.
39. As a user, I want node and session summaries to feed the Haiku search in place of raw text, so that Haiku judges short descriptions instead of whole replies.
40. As a user, I want the current session's new text embedded after every turn, so that today's work is searchable within minutes.
41. As a user, I want a session's closed nodes summarized in one batched call once 3 minutes have passed since its last turn ended with no new typed prompt, so that summaries cost one call per pause instead of one per prompt, and a turn still running is not summarized.
42. As a user, I want a sweep every 5 minutes that compares JSONL modification times and sizes, so that crashed sessions and missed hooks are still indexed.
43. As a user, I want headless runs, subagent transcripts and sessions with 1 or fewer typed prompts skipped, so that the corpus holds real conversations only.
44. As a user, I want the indexer's own Haiku calls to leave no session files, so that indexing never pollutes the corpus.
45. As a user, I want the indexer's Haiku calls to run with no CLAUDE.md, memory, plugins, hooks or MCP servers, so that each call costs 579 input tokens of overhead (measured) and cannot trigger the plugin again.
46. As a user, I want Haiku calls to use my subscription login and not an API key, so that indexing needs no extra billing.

### First-run indexing

47. As a user, I want setup to index all my history by keywords (mirror, tree and keyword index, no LLM call and no embedding) in about 2 minutes, so that explicit recall covers all my history right after setup.
48. As a user, I want that indexing to run newest first with a progress bar showing the percent, the date reached and the estimated time left, so that recent sessions become searchable first and I see how far it got.
49. As a user, I want no vector backfill: vectors only for sessions with a typed prompt after setup and for sessions a recall result points into, so that no hours-long embedding run takes my machine.
50. As a user, I want background embedding capped at 30% of the machine's CPU at low priority, so that my own work still comes first.
51. As a user, I want query embedding left uncapped, so that recall does not slow down while embedding runs.
52. As a user, I want no summary backfill: summaries only for sessions with a typed prompt after setup and for sessions a recall result points into, so that Haiku quota goes only to sessions I use.
53. As a user, I want sessions a recall result points into put first in the embedding and summary queues, so that my next recall of them uses fused ranking and their summaries.
54. As a user, I want the plugin on as soon as setup's other steps are done, and a stopped or timed-out setup to keep every session indexed so far searchable, so that a long run can be stopped when the reach is good enough; I want setup or `/session-recall index` to continue the keyword indexing and skip sessions already indexed, so that no finished work is redone.
55. As a user, I want old sessions without vectors ranked by keywords alone and shown to Haiku with their best message by keyword rank, so that they are found before any vectors exist.
56. As a user, I want summary calls to pause on a rate or usage limit until the reset time in the error, so that they do not fail or burn retries.
57. As a user, I want an expired login, a missing `claude` CLI, a timed-out call or malformed output reported in status, and an expired login or a missing `claude` CLI also at session start, so that summaries never stop silently.
58. As a user, I want `/session-recall index [period|session-id]` to build or update the keyword index for a chosen range, or for every session not yet indexed, so that I can finish an interrupted setup or refresh a period on demand.
59. As a user, I want `/session-recall status` to show how many sessions are indexed, have vectors and are summarized, so that I know how much history is searchable and how.

### Retention and storage

60. As a user, I want setup to raise `cleanupPeriodDays` to at least 9999, keeping any higher value, so that Claude Code stops deleting my session history.
61. As a user, I want a session's mirror, tree and vectors deleted when its JSONL file disappears, so that the index never points at missing files.
62. As a user, I want the index stored as plain files with atomic replace, a single writer, a fixed write order and a repair pass at startup, so that a crash cannot corrupt it the way a damaged SQLite file can.
63. As a user, I want everything except the summaries rebuildable from the JSONL files, so that losing the index costs only the summary tokens.
64. As a user, I want deleted sessions' vectors compacted by the sweep, so that storage does not grow without bound.

### Daemon and runtime

65. As a user, I want one daemon per user that keeps the model loaded and reads the vectors through memory-mapped files, so that no prompt pays the model load time and the vectors take no more than about 100 MB of RAM.
66. As a user, I want any hook to start the daemon when it does not answer, with a lock so only one starts, so that it is always available without duplicates, including after a crash or an idle exit.
67. As a user, I want the daemon to exit after 5 idle minutes with an empty queue, so that it frees memory when I'm not using Claude.
68. As a user, I want the plugin to run on Python 3.9 or newer, using the freshest Python the system has (and the next one when pip fails on it), with `fastembed==0.7.4` and `tantivy==0.25.1` pinned, using the `/usr/bin/python3` from the Xcode Command Line Tools on macOS, so that it needs no Python install of its own on a Mac and every machine gets the same stack.
68a. As a user on macOS, Linux or Windows, I want the plugin to work the same on each, so that I can use it on any machine I run Claude Code on.
69. As a user, I want setup to be one explicit command, `/session-recall setup`, that shows each step in the chat, with a notice at every session start until I have run it, so that nothing is installed or downloaded without my seeing it.
70. As a user, I want setup to show where the embedding model comes from (Hugging Face, pinned revision), its size and where it goes, then show download progress and the checksum result, and keep it in `~/.claude/session-recall/`, so that I see what is downloaded and it is not downloaded again after a reboot.

### Validation

71. As a user, I want about 20 queries spread across August to November 2026, each with its expected sessions and nodes, which I mark right or wrong, so that the similarity threshold, candidate count and ranking choices get safe defaults from real data.
72. As a user, I want a validation run of about 15 minutes that sets safe defaults for the threshold and the interactive candidate count (3, 5 or 8) with a margin, from estimated final ranks of the labelled targets and reworded variants, and measures how many everyday prompts Haiku marks as needing past sessions, so that the defaults are an educated guess that fits corpora I have never seen and I know how often recall adds a second answer.

### Usage stats

75. As a user, I want every Haiku call's tokens and API-price cost recorded, split into indexing and recall, so that I can see what the uncapped Haiku use costs me.
76. As a user, I want to see how many items were recalled into the agent's context, from how many sessions, and about how many tokens they added, so that I can judge what recall costs the main session.
77. As a user, I want to see how many sessions were indexed in a period, so that I can relate indexing cost to the work done.
78. As a user, I want `/session-recall stats` to show the current calendar month by default, with short numbers (K, M), and `stats YYYY-MM` or `stats all` for other periods, so that the figures line up with my monthly subscription and read at a glance.
79. As a user, I want each call's price taken from the `claude` CLI at call time and stored with the call, so that price changes never rewrite past figures.
80. As a user, I want subagents to run `/session-recall` explicitly and get the results in their own context, several at once, while interactive results reach only the main conversation, so that the main session can send agents to look up earlier sessions on given topics and pass on whatever else they need itself.
81. As a user, I want `/session-recall interactive off` and `on` to stop and resume interactive recall for every project, with explicit search, indexing, vectors and summaries unaffected, so that I can stop getting hints from other projects when they distract me. The state is the marker file `interactive.off` in the data folder, and `/session-recall interactive status` prints it.
82. As a user, I want `/session-recall index off` to stop the daemon and keep it stopped, with `index on` to resume and `index status` (a shortcut for `status`) to print the state, so that the machine stays free of the plugin's CPU load until I want it again. While off, searches, `index` runs and `status` print `session-recall: indexing is off: run /session-recall index on.` and every hook does nothing. The state is the marker file `index.off` in the data folder.

## Implementation Decisions

### Modules

- **Mirror builder.** Takes a session JSONL and returns the mirror text, the tree, and a map from each node to its JSONL line range. Each typed prompt becomes a top-level heading. Markdown headings inside prompts and replies are escaped. A marker comment under each heading gives the node's JSONL line range and local time, and a marker before each Claude message gives that message's JSONL line and local time. Under it go Claude's text replies and one `Files:` line with paths taken from Read, Edit, Write and Grep fields and from Bash commands. Tool results are dropped. Headless, subagent and single-prompt sessions are rejected here.
  - **Typed prompt.** A JSONL record with `type: user` that is not `isMeta`, `isCompactSummary` or `isSidechain`, whose content is text and not `tool_result` blocks, and that is not a system wrapper (`<task-notification>`, `<local-command-stdout>`, `<local-command-caveat>`, or a `<command-name>` record with no arguments). A slash command with arguments counts, and its text is the command name plus its arguments. Only real dialogue counts: `[Request interrupted by user…]`, `<bash-input>`/`<bash-stdout>`/`<bash-stderr>`, `<agent-message>`, `Stop hook feedback:` and `Another Claude session sent a message:` records are not typed prompts. `<ide_opened_file>` and `<ide_selection>` blocks are stripped, and the text typed after them is the prompt. Records that are not typed prompts stay inside the current node. Node splitting, the 1-prompt skip, the 5-word rule and prompt dedup all use this one definition.
  - **Headless session.** The JSONL records carry `entrypoint` `sdk-cli` or another `sdk-*` value.
  - **Tree.** Built in the same pass with no LLM call, using PageIndex's markdown tree algorithm (MIT licence, attributed) ported into the plugin. Nodes come from typed prompts, which the builder already knows, not from parsing the mirror's markdown. So bold-only lines and code fences in replies cannot create or hide nodes. Each node has a node id, a title, a mirror line range and a JSONL line range. PageIndex itself is not a dependency.
- **Embedder.** Wraps nomic-embed-text-v1.5 (Hugging Face `nomic-ai/nomic-embed-text-v1.5`, revision `e9b6763023c676ca8431644204f50c2b100d9aab`) through fastembed 0.7.4 on Python 3.9. Documents get the `search_document:` prefix and queries get `search_query:`. Chunks are 512 tokens with a 64-token overlap, and never cross a message boundary: the prompt and each Claude message are split separately. 2,048 tokens is the hard ceiling: queries longer than that are cut to 2,048 before embedding. The model is cached in `~/.claude/session-recall/models`. Its download resumes after a cut connection and retries, and its checksum is verified at the end.
- **Keyword index.** A tantivy 0.25.1 index on disk with one document per typed prompt and Claude text message: `body` (first 4,000 characters, `en_stem`, not stored), `sid` and `line` (stored). New messages are added; a deleted session is removed by `sid`. Queries are BM25 with punctuation stripped, top 500 messages, and a session scores by its best message.
- **Vector store.** Append-only float32 segments for chunk vectors, with an id array of (session index, node id, JSONL line, `char_start`: where the chunk starts in its message) and a session index map. Ranking is brute-force cosine in numpy, one memory-mapped segment at a time, with segments of at most 32,768 rows (`segment_rows`, about 100 MB). A forked session copies earlier records with the same message `uuid`, so a node whose prompt `uuid` is already indexed in another session is skipped; the session created first, by its first record's timestamp, keeps it. Real forks copy records with identical timestamps, so ties are common. On a tie, the older JSONL file by birth time wins. Where birth time is unavailable, the lower session id wins. The fork's meta records that session under `forked_from`. When an original is indexed after its fork, each shared node moves to the original with its summary, vector rows and keyword documents, by the same hand-off as deletion, and the fork's mirror and tree are rebuilt without it. Before a deleted session leaves the index, each of its nodes is copied, with its summary, vector rows (re-keyed by message `uuid` to the fork's lines) and keyword documents, into the earliest remaining fork (by the same order) that holds it, so no node is lost and none is re-embedded or re-summarized. When a node grows after its chunks were stored, only its messages not yet embedded (by JSONL line) get chunks, which are appended; its earlier chunks stay. Compaction removes the rows of deleted sessions.
- **Haiku runner.** The only module that calls `claude`. It runs headless print mode with these settings:
  - model: haiku
  - no session persistence
  - safe mode, which keeps OAuth and drops CLAUDE.md, auto-memory, skills, plugins, hooks and MCP
  - a task-specific system prompt
  - an empty tool list

  The input goes in on stdin, because the tools option takes a list and swallows a positional prompt. The runner removes inherited Claude Code session variables (such as `CLAUDECODE` and `CLAUDE_CODE_SESSION_ID`) from the child's environment. Every call passes `--json-schema` for its task's output shape. The runner sorts failures into these kinds:
  - rate or usage limit: pause the queue until the reset time in the error
  - expired login or missing `claude` CLI: pause all Haiku work and report it in status and in a SessionStart notice
  - timeout (`haiku_timeout_s`, default 120 s): kill the call and retry once; a retry that also times out marks the session failed in status, like malformed output
  - malformed output, or node ids that are not in the tree: retry once, then mark the session failed in status

  While Haiku work is paused by a rate limit or a usage limit, searches wait for the reset, and such an error during a search is not a failure. Explicit search prints its hybrid top 10 at once, then waits up to its command timeout. An interactive search waits in the queue, and a newer prompt still kills or supersedes it. A missing `claude` CLI or an expired login does not make searches wait: explicit search prints its hybrid top 10, then `claude CLI not found` or `claude login expired: run claude /login`, and an interactive search skips the Haiku stage, writes no pending result and removes its `.running`.
- **Haiku tasks.** One module with three prompts, all run through the Haiku runner:
  - **Summaries.** One call per session for its unsummarized closed nodes, returning a map from node id to summary plus a one-paragraph session summary rewritten from the previous one. A session whose input passes 100K tokens (`summary_split_tokens`, default 100000) is split into several calls by node. Summaries are written into the tree.
  - **Search.** One `claude -p` process per question with `--input-format stream-json --output-format stream-json --verbose`, closed after its last answer (design section 6.2). With 3 candidates or fewer (interactive) it sends one message with every prompt node of the candidates (id, prompt, node summary or stand-in). With more (explicit, 30) message 1 holds the sessions (id, project, date, prompt count, session summary or stand-in) and message 2 every prompt node of the sessions answered `yes` or `maybe`. A node message is trimmed to 100K tokens by dropping `maybe` sessions first (two-level) and then the lowest final score. Every answer follows `{"needs_past": true|false, "picks": [{"id", "verdict": "yes"|"maybe"}]}`. In interactive mode `needs_past: false` (the prompt neither asks about nor depends on earlier work, explicitly or implicitly) ends the search with no result; explicit mode ignores it. `yes` nodes become pointers; with no `yes`, at most one `maybe` node per session, marked possible.
  - Every Haiku call runs with `--effort medium`, thinking on.
- **Daemon.** One process per user. On macOS and Linux it listens on a unix socket in `~/.claude/session-recall/`, created with mode 0600; if that path is longer than the socket path limit (104 bytes on macOS, 108 on Linux), the socket goes into a private short-path folder (`$XDG_RUNTIME_DIR/session-recall/` on Linux when set, otherwise `session-recall-<uid>/` under the system temp folder) created with mode 0700, and used only when its owner is the user and its mode is exactly 0700. On Windows it listens on `127.0.0.1` on a free port and writes the port and a random token to `daemon.json` in that folder; every request carries the token. A hook that cannot reach the daemon starts it in the background under a lock on `daemon.lock` (`fcntl.flock`, or `msvcrt.locking` on Windows) and injects nothing that turn; a leftover socket file or `daemon.json` from a crash does not count as running. At exit the daemon deletes its socket (or `daemon.json`) and `daemon.pid` only when they are still its own, so it never removes the file of a later daemon. The daemon reports its plugin version. A hook that sees a version other than its own tells the daemon to exit, starts the new one, and injects nothing that turn. The daemon owns all writes and handles these requests:
  - recall: interactive recall for a prompt, run in the background (design section 5)
  - search: explicit recall, with progress
  - index: targeted indexing
  - status
  - session-turn: incremental embedding

  It also runs the 5-minute sweep and the embedding and summary queues. A session enters both once it has a typed prompt after setup, or once a recall result points into it. A recalled session is written to the wanted map (`wanted.json`: session id to the work still pending, `vectors` and `summaries`), goes ahead of the rest of each queue, and leaves the map when both are done. An entry also clears when its step ends with nothing to do or the session's summary is marked failed, and the session leaves the map, with its queued work, when its JSONL is deleted. At startup the daemon requeues every session in the map. A qualifying session gets every message not yet embedded, so a recalled or resumed old session is embedded whole, not only its new text. There is no history backfill of vectors or summaries. The daemon runs interactive recall itself and writes its `.running` marker and pending file. At startup it repairs the store (see Storage layout). When more than `max_segments` (default 64) vector segments are small (fewer than `segment_rows` rows), the sweep repacks them into full segments plus one with the remainder. It exits after 5 idle minutes with an empty queue. The 3-minute wait after a turn before summaries, the 5-minute sweep and the 5-minute exit are plugin config values with these defaults.
- **Background embedder.** The Stop-hook text, the sweep's changed sessions and sessions in the wanted map are embedded in one child process, in batches: new Stop-hook text first, then the wanted sessions, then the rest. It runs capped at 30% of the whole machine (about 2.4 of 8 logical CPUs). The cap comes from three parts: onnxruntime limited to 2 threads, a duty cycle that sleeps after each batch until the child's CPU time averages 30% or less of wall time × the CPU count, and a low priority: `nice` plus `taskpolicy -b` on macOS, `os.nice(19)` on Linux, `IDLE_PRIORITY_CLASS` on Windows. The child returns vectors to the daemon over a pipe, which the daemon saves, so the daemon stays the only writer; a child exits when that pipe reaches end of file. Query embedding runs in the daemon, uncapped, so recall does not slow down while the child embeds.
- **Hooks.** Every hook is a shell wrapper that runs the venv's `python` only when it exists and always exits with status 0, also when Python is missing or crashes, so the plugin can never block a tool call; diagnostics go to the plugin log. Every hook exits at once, with no output, when `CLAUDE_CODE_ENTRYPOINT` starts with `sdk-`, and before setup has finished (SessionStart excepted).
  - SessionStart shows the not-set-up notice until `/session-recall setup` has finished, and after that makes sure the daemon is running. It also adds a one-line notice when Haiku work is paused by an expired login or a missing `claude` CLI.
  - UserPromptSubmit is synchronous and a thin client of the daemon. It injects a pending result left over from the previous prompt, checks the gates (typed prompt deduped by prompt id, 5 words or more), sends the prompt to the daemon and returns at once without waiting for recall.
  - With the marker file `interactive.off` in the data folder present, the hook wrapper exits 0 with no output for UserPromptSubmit, PreToolUse and the sync Stop hook before it starts Python; the async Stop hook and SessionStart run as before.
  - PreToolUse is synchronous and checks for the pending file with a shell `test -f`, so the common no-file case starts no Python. When the file exists, the hook claims it with an atomic rename into `delivered/`, injects it and leaves it there; the daemon logs it to the usage ledger and deletes it. Only one of several parallel tool calls can win the rename. Subagent tool calls fire this hook too, with the same `session_id`, and their input carries `agent_id` (probed). The hook skips any call with `agent_id`, so interactive results reach only the main conversation. A finishing subagent fires SubagentStop, which the plugin does not hook, so it never waits for or takes the result. Subagents can still run `/session-recall` explicitly and get the result in their own context.
  - Stop has two entries. The async one sends the session's new text for embedding and the keyword index. The sync one delivers a recall result for a text-only answer: it runs `test -f` on `pending/<session_id>.running` and `.json`, polls until the result appears, `.running` disappears with no result (then it exits at once) or 15 s pass, and, if it holds a `yes` node, claims it and returns as Stop `additionalContext` one line naming the delivered file, which Claude reads (the terminal prints Stop `additionalContext` whatever `suppressOutput` says). No SubagentStop hook is registered. It exits 0 when `stop_hook_active` is true.
- **Usage ledger.** `usage.jsonl`, append-only, written only by the daemon, with three record kinds: Haiku call (purpose `index` or `recall`, task, mode, session ids, `usage` token counts, `total_cost_usd`, failed or retry), recall (mode, delivery, sessions, items, characters, estimated tokens; written only for results the agent received) and index (session id, new status, message count). The Haiku runner runs with `--output-format json` and reads `structured_output`, `usage` and `total_cost_usd` from the envelope. `stats` reads the ledger, sums the current calendar month by default, and prints recall and indexing blocks as in design section 8.1.
- **Skill.** `/session-recall <query>`, `/session-recall index [--capped|--full] [period|session-id]` (keyword index only; without a flag the skill asks `30% load` or `100% load`, then whether to monitor until done or run silent in the background; `period` is `YYYY-MM` or a relative `Nd`, `Nw` or `Nm`, for example `30d`), `/session-recall status`, `/session-recall stats [YYYY-MM|all]`, `/session-recall interactive [on|off|status]` (a marker file `interactive.off` in the data folder; while it exists the recall trigger, PreToolUse and sync Stop hooks do nothing and the daemon starts and writes no interactive search, while indexing, explicit search and the async Stop hook run as before), `/session-recall setup`. Explicit search prints the top 10 first, then runs the slower steps under a long command timeout, with progress.
- **Setup.** Neither `/plugin install` nor `npx skills add` runs an install hook, so setup is the explicit foreground command `/session-recall setup`. Until its finish record is written (after the hooks and the daemon start, before the history pass), SessionStart adds a notice telling the user to run it, other skill commands print the same notice, and other hooks do nothing. Each step prints what it does, and a run that hits the skill command timeout is run again and continues where it stopped. Setup does the following:
  - finds the freshest Python from 3.9 on with the search in design section 8: `SESSION_RECALL_PYTHON`, then `python3.<N>`, `python3` and `python` on `PATH` (absolute entries only), then fixed paths, each behind the checks (executable and non-empty, no `..`, a known prefix or a real file and folder owned by the user and not writable by group or others, and a version probe); it ranks the passing candidates by version, tries `py -3` on Windows, and accepts only candidates whose probe reports Python 3.9 or newer; when pip fails on the freshest it builds the venv with the next one, and when every candidate fails pip it stops and names the cause; it lists rejected candidates when none fits, gives the install fix for the system (`xcode-select --install` on macOS, a distribution package, pyenv or uv on Linux, python.org on Windows), and builds the venv with `fastembed==0.7.4` and `tantivy==0.25.1`. Hooks and the daemon run the venv's `python` by its fixed path with `-E -s`. The venv is created without `--system-site-packages`, and pip runs as the venv's `python -m pip`, so packages installed elsewhere on the machine never mix in.
  - prints the model source (`nomic-ai/nomic-embed-text-v1.5` on Hugging Face, revision `e9b6763023c676ca8431644204f50c2b100d9aab`), files, size (547 MB) and destination, downloads the files with HTTP range resume into `~/.claude/session-recall/models` in the Hugging Face cache layout, prints progress every 5%, and checks every file against its sha256 before it moves into place; fastembed loads it with `local_files_only=True`
  - sets `cleanupPeriodDays` to the larger of its current value and 9999, without asking, and prints the old and new value
  - in an `npx skills add` install (no `${CLAUDE_PLUGIN_ROOT}`), writes every hook of `hooks/hooks.json` into `~/.claude/settings.json`, each marked `session-recall`, replacing only its own marked entries on a rerun; under a plugin install it writes none
  - starts the daemon, writes the finish record (the gate: ready to search what is indexed), then indexes all history by keywords, newest first, at full speed, one worker process per logical CPU (the only run at full speed unless the user picks it for `/session-recall index`; the sweep and the Stop hook stay under 30% of the machine) (mirror, tree and keyword documents, no LLM call and no embedding), printing the hint and a progress bar with the percent, the date reached and the time left; stopping setup keeps every session indexed so far, and a rerun skips sessions already indexed
- **Distribution.** One repo with a Claude Code plugin manifest. `/plugin install` gives the hooks and the skill. `npx skills add` finds the same skill through that manifest. Both installs keep their data in `~/.claude/session-recall/`. Uninstalling the plugin leaves this folder in place. `SESSION_RECALL_DATA=<dir>` replaces this folder everywhere; only tests and the smoke CI set it. `npx skills add` installs no hooks, so setup writes every hook of `hooks/hooks.json` into `~/.claude/settings.json` (see Setup), and both installs give both modes.
- **Formatter.** Renders results in the format below, shared by both modes. It keeps output under 10,000 characters, trimming excerpts first. It applies the pairing rule: when the hit is the node's prompt, the pointer carries the prompt and the node's longest Claude message. When the hit is a Claude message, it carries that message, the node's longest Claude message if different, and the node's prompt. The hit is the node's best message (see Ranking); a node with no vectors and no keyword hit takes its prompt as the hit.

### Ranking

- The current session is left out in both modes, also when a subagent runs explicit recall, and interactive mode also leaves out sessions already injected in this conversation, meaning sessions the daemon wrote into a pending result for it, delivered or not, listed in `pending/<session_id>.injected` so the list survives a daemon restart; the threshold and the candidates use only the sessions left. Candidates come from hybrid ranking (a session without vectors has only its keyword term; a session has vectors when its meta's `vectors` flag is set (indexing a session whose vector rows are already in the store sets it), and ranking, stand-ins and the interactive threshold all use that flag): the vector rank (best chunk cosine plus a +0.05 project boost) and the keyword rank (best BM25 message score times 1.05 for the current project) are fused by reciprocal rank fusion, `1/(60 + rank)` summed. The fused score is multiplied by a recency decay, `0.68 + 0.32 · 0.5^(age_days / 90)`, where age is the time since the session's last typed prompt, and candidates are the top sessions by that product; so a 5-year-old perfect match ranks with yesterday's 30th match. Boosts, half-life and floor are tunable. The interactive threshold tests the best chunk cosine.
- **Best message.** Inside a session (for its stand-in) or a node (for the pairing rule), the messages (typed prompt and Claude text messages, keyed by JSONL line) are ranked by their best chunk cosine and by BM25 score among the query's top 500 hits, and fused by `5/(10 + rank_v) + 1/(10 + rank_k)`, a term being 0 when the message is not in that list; the node whose best fused message plus half its second best scores highest is picked, then the highest message inside it, a tie goes to the earlier node and the earlier message, and a scope with only one list uses that list. No boost or decay. The constants were fitted to the 22 labelled rows of `docs/session-recall-validation-set.md` (design section 6.1). A session stand-in is its first 3 prompts plus about 300 characters of its best message read from the mirror, centred on the first query term after stemming, or else from the `char_start` of the message's best chunk, or else from its start, 600 characters at most.
- **Interactive:** if every candidate has vectors and the best chunk cosine is below the threshold (0.59, set by the validation run), nothing happens; when a candidate has no vectors the threshold is skipped and Haiku's `needs_past` answer gates the result. Otherwise the top 3 go to a single-level Haiku search, one message with all their prompt nodes. At most 3 sessions with 2 pointers each.
- **Explicit:** the top 10 sessions by final score (fused score times decay) print at once; the top 30 go to the two-level Haiku search, which keeps at most 5 sessions and 3 pointers each.
- The level rule follows the candidate count, not the mode: 3 or fewer candidates get one message, more get two levels. Sessions are taken by final score, and nodes in the order Haiku returned them.
- The step-by-step algorithm is in design section 5.

### Interactive delivery

The recall result goes to a per-session pending file. A PreToolUse hook claims it with an atomic rename and delivers it at the next tool call. If Claude answers with no tool call, the sync Stop hook waits for the result and returns the path of its delivered file as Stop `additionalContext`, and Claude reads the file and answers again in the same turn; `decision: block` was rejected because it shows "Stop hook error occurred". Only a result with a `yes` node is delivered this way. If the wait times out, the next UserPromptSubmit delivers it, labelled as relating to the previous question. Anything older than one prompt is dropped.

`asyncRewake` was rejected after testing, and a plain `async` hook was not chosen for delivery either, because its output arrives only on the next turn:

- A rewake during a text-only answer started an extra, unprompted turn.
- The rewake turn fired UserPromptSubmit again, which loops without a guard.
- The output was framed as a "Stop hook blocking error".

### Output format

Shared by both modes. Items are pointers sorted newest first by the time of their prompt. Inside an item the excerpts stay in conversation order, and each carries the local time of its JSONL record:

```
session-recall: historical context from past sessions, for "<question>"     # late delivery: for your previous question: "<question>"
Now: <local date time>. These are records of earlier conversations, newest first, not current facts. Code, files and decisions may have changed since, and a later record may replace an earlier one. Treat them as a starting point and check what still holds before you rely on them. Read only if useful.

1. <prompt date time> · <project> · session "<first prompt>"
   jsonl: <absolute path> (L<c>-<d>)
   mirror: <absolute path> (L<a>-<b>)
   <one-line description>
   - <time> asked (jsonl L<c>): "<prompt excerpt>"
   - <time> hit (jsonl L<e>): "<hit message excerpt>"        # only when the hit is a Claude message other than the longest
   - <time> longest (jsonl L<f>): "<longest Claude message excerpt>"
```

### Storage layout

Plain files only, with no SQLite.

- Per session: the mirror, the tree with its summaries, and a meta record with the JSONL path, project, mtime, size, last typed prompt time and the flags `vectors` and `summarized`.
- Global: the vector segments with their id arrays, the tantivy keyword index folder, the session index map, the pending results with each conversation's injected list (`pending/<session_id>.injected`), the delivered results awaiting logging, and the usage ledger `usage.jsonl`, and the wanted map `wanted.json`.

The daemon is the only writer, and every write goes through a temp file and an atomic replace. A new session first gets its entry in the index map, then is written in a fixed order: mirror, then tree, then vectors, then the keyword index commit, then meta last. Meta marks the session complete. A pass over several sessions makes one keyword commit for a group of up to 16 sessions and then writes the meta of each, so setup's serial writer waits on the disk once per group. Each keyword document carries a unique `key` (`<sid>:<line>`) and every add first deletes that key, so a repeated write leaves one document. At startup the daemon deletes every `pending/*.running`, session folders that have no meta, and vector ids, keyword documents and wanted-map entries whose session is missing from the index map, then requeues the wanted map.

## Testing Decisions

### What a good test is

- A test checks only external behaviour: what the user or Claude sees from an entry point, given a corpus.
- A test doesn't check segment file layout, internal ranking functions or daemon message shapes.
- A test waits for the event that proves the state it needs: the socket appearing, a pending file appearing, the daemon status reporting a session as indexed. Fixed sleeps are used only for measurements.

### The one seam

Tests run the plugin's entry points as black boxes:

- **Hooks:** hook JSON goes in on stdin, and the test checks stdout and the exit code.
- **Skill CLI:** search, index and status run as commands, and the test checks their output.

Each test gets an isolated environment:

- a fixture folder in place of `~/.claude/projects`
- `SESSION_RECALL_DATA` set to a temporary folder, in place of `~/.claude/session-recall/`
- a temporary user settings file

The test-only switch `SESSION_RECALL_TEST_NO_BIRTHTIME=1` makes the JSONL birth-time lookup report birth time as unavailable, so the fork tie-break falls back to the lower session id.

Two parts of the environment are faked or kept small:

- **Fake `claude`.** A stub put first on PATH. It returns canned Haiku JSON for each task (summaries, and the two search messages over stream-json) and records its arguments and stdin. That lets tests assert the safe-mode flags and the stdin input. It can also simulate a usage-limit error that carries a reset time.
- **Real embedder on tiny fixtures.** The real nomic embedder runs, so ranking is tested on real vectors. Fixture sessions stay small to keep runtime down.

The 3-minute and 5-minute timers are shortened through their plugin config values, so the timer tests run in seconds.

### Areas covered through the seam

- **Mirror and tree:** tool results dropped, file paths kept (including paths pulled from Bash commands), one node per typed prompt, and mirror line ranges that map to the correct JSONL line ranges. Fixtures include bold-only lines, an unclosed code fence, `#` headings in replies, `isMeta` records, task notifications with a reply after them, a compaction summary, a slash command with arguments, interrupt records, `<bash-input>`/`<bash-stdout>` records, stop hook feedback, an `<agent-message>` hand-back, and a prompt with an `<ide_opened_file>` prefix.
- **Corpus rules:** headless runs, subagent transcripts and single-prompt sessions skipped; a forked session's copied nodes are not indexed twice.
- **Headless gate:** every hook produces no output when `CLAUDE_CODE_ENTRYPOINT` is `sdk-cli`.
- **Explicit search:**
  - the top-10 listing
  - the search sends 30 candidate sessions in message 1 and only the prompt nodes of `yes` and `maybe` sessions in message 2, in one process that is closed afterwards
  - a session with no summary enters message 1 with its first prompts and a window of its best message, and its nodes enter message 2 with their longest reply
  - best message: a message ranked first by both cosine and BM25 wins; a message ranked second in both beats one ranked first by cosine but missing from the keyword hits; a session without vectors picks its top BM25 message; two messages with equal fused scores resolve to the earlier one; the window is centred on the first stemmed query term, and starts at the best chunk's `char_start` (a long message whose third chunk matches shows that chunk's text) or the message start when no term is found
  - message 2 over 100K tokens drops `maybe` sessions first, then the lowest-scoring ones
  - with no `yes` node, at most one `maybe` node per session is returned, marked possible; unknown ids are dropped
  - every Haiku call carries `--effort medium`
  - two explicit requests at once each get their own `claude -p` and their own result; neither kills the other or an interactive search
  - the output format
  - the header starts with `session-recall:`, states the current time and the historical frame, and quotes the question
  - items sorted newest first by prompt time; each excerpt carries its record's local time
  - the pairing rule: the hit is the node's best message, and a node with no vectors and no keyword hit uses its prompt; a prompt hit gives `asked` and `longest`; a reply hit gives `hit`, `longest` and `asked`; a reply hit on the longest message gives no separate `hit` line
  - an empty index gives a clear message, not an error
- **Interactive rules:**
  - short prompts skipped: 4 words skipped, 5 words searched
  - the current session excluded in both modes
  - a new prompt while a search runs kills the older `claude -p` and leaves one `.running` file and one result, for the new prompt
  - no session injected twice
  - dedup by prompt id
  - the 3×2 cap and the threshold
  - the project boost reordering two otherwise equal sessions
  - the recency decay reordering two otherwise equal sessions whose last typed prompts are 0 and 180 days old
  - a 5-year-old session ranked first in both lists placed between yesterday's sessions ranked 29th and 31st in both
  - a session that only keyword search finds (an exact identifier with no close vector match) still reaches the candidates
  - no Haiku search starts when every candidate has vectors and the best chunk cosine is below the threshold
  - with a keyword-only candidate in the top 3, the search runs whatever the cosine, and `needs_past: false` still writes no pending file
  - a keyword-only session that matches the query reaches the candidates and the pointers
  - a fake `claude` answer with `needs_past: false` and a `yes` pick writes no pending file, removes `.running` (the Stop hook stops waiting) and records the call; the same answer in explicit mode still prints the pointers
  - with 3 candidates the fake `claude` receives one message holding every prompt node of the 3 sessions; with 30 it receives a session message and then a node message
  - the 10,000-character cap
  - nothing injected when the daemon is down, and the daemon is running by the next prompt
  - a leftover socket file from a killed daemon does not block the restart
- **Interactive timing:** the UserPromptSubmit hook returns without waiting for recall in three states: a warm daemon, a warm daemon while the embedder runs, and no daemon at all (empty injection).
- **Pending delivery:**
  - delivered at the next PreToolUse
  - delivered exactly once when two PreToolUse hooks run at the same time
  - not claimed by a PreToolUse input that carries `agent_id` (a subagent's tool call)
  - a SubagentStart input never starts a search
  - a UserPromptSubmit whose prompt starts with `<agent-message` (a subagent hand-back) or `<task-notification` (a Monitor event) never starts a search
  - a finishing subagent (SubagentStop) leaves the pending file in place
  - after a text-only answer, delivered by the Stop hook as `additionalContext` once the result appears
  - a `maybe`-only result is not delivered by the Stop hook
  - the Stop hook exits 0 at once with no `.running` or result file, and when `stop_hook_active` is true
  - the Stop hook stops waiting as soon as `.running` disappears with no result (threshold stop or failed search)
  - a failed search removes `.running`, writes no pending file and records a failed call
  - after a Stop wait timeout, delivered at the next prompt with the "previous question" label
  - dropped after one more prompt
- **Indexing:**
  - setup indexes every session by keywords with no embedding and no Haiku call, newest first, printing the date reached; afterwards explicit search finds an exact identifier from an old session
  - a setup killed halfway, then rerun, or followed by `/session-recall index`, indexes only the sessions left
  - `/session-recall index <period>` builds or updates keyword documents for that range only, and makes no vectors and no Haiku call
  - an old session gets no vectors and no summary until a recall result points into it; then it enters `wanted.json`, every one of its messages is embedded and its closed nodes summarized ahead of the queue, it leaves `wanted.json`, and the following recall ranks it with its vector rank and sends Haiku its summaries instead of stand-ins
  - a session with a typed prompt after setup gets vectors through the Stop hook and summaries without any recall
  - a resumed old session (a new prompt in a session indexed by keywords only) gets vectors for all its messages, not only the new ones
  - a daemon killed after a recall and before the embedding finishes requeues the session from `wanted.json` at restart, and it gets its vectors and summaries
  - a wanted session leaves `wanted.json` when its summary is marked failed (no Haiku call at the next start), when no closed node lacks a summary (a crash after the summaries were written), and when it has nothing new to embed
  - deleting a wanted session's JSONL while it is being embedded removes it from `wanted.json`, drops its queued work, and saves no vectors for it
  - a turn in another session is embedded before the next batch of a long wanted session
  - the Stop hook makes the current session's new text searchable
  - a node that grows by one message embeds only that message and keeps its earlier chunk ids
  - a session's closed nodes are summarized in one call 3 minutes after its last turn ended with no new prompt (timer shortened through config); a turn still running and a new prompt alone start no summary call
  - the sweep indexes a session whose Stop hook never ran
  - status shows `indexing: on` (while indexing is off it prints the refusal instead), and the numbers of sessions indexed, with vectors and summarized, and after the indexed count the number of sessions indexing skipped as noninformative, as in `sessions indexed: 3 (6 noninformative skipped), with vectors: 0, summarized: 0`
  - status shows the index queue on one line after the counts: `index queue: empty`, or the number of sessions waiting split into embedding and summary and the minutes left, as in `index queue: 43 sessions waiting (embedding 41, summary 2), about 18 min left`; the time is calculated at each call from the sessions that finished in the last 30 minutes, and is left out while a waiting stage has finished none
  - summary calls pause until the reset time on a usage limit
  - an expired login pauses Haiku work and shows in status and at session start
  - a timeout retries once, and a second timeout marks the session failed; malformed output or unknown node ids retry once, then mark the session failed
  - a large session is summarized in several calls
- **Haiku runner:** every call passes safe mode, no session persistence, an empty tool list, `--json-schema` and stdin input.
- **Crash repair:** a session folder with no meta, left by a killed write, is gone after restart, and the session is indexed again; a kill after the keyword commit and before meta, also of a group of sessions committed together, then a restart, leaves exactly one keyword document per message; keyword documents of a session missing from the index map are gone after restart.
- **Daemon lifecycle:** two hooks at once start one daemon; the daemon exits after the idle timeout with an empty queue; killing the daemon makes every embedder child exit within a few seconds; a data folder whose socket path exceeds 104 bytes falls back to the short path; a short-path folder owned by another user or with any group or other permission bit is refused, and no prompt is sent; on Windows a request with no token or a wrong token gets its connection dropped and no answer.
- **Setup:** before setup, SessionStart and other skill commands show the not-set-up notice and other hooks stay silent; `/session-recall setup` prints the model source, size and destination before downloading, prints progress, rejects a file with a wrong checksum, resumes a cut download, and a second run after a timeout continues where the first stopped; `cleanupPeriodDays` of 99999 stays 99999, and other settings keys are kept; without `CLAUDE_PLUGIN_ROOT` setup adds the marked hooks to the settings file, a second run leaves exactly one copy of each, and a user's own hooks stay untouched; with `CLAUDE_PLUGIN_ROOT` set it adds none.
- **Retention:**
  - setup raises `cleanupPeriodDays` to 9999 when it is lower
  - a deleted JSONL removes the session from results after the sweep
  - a JSONL deleted while it is being indexed leaves no partial session
  - deleting the original of forks B and C leaves each shared node searchable exactly once, in the earliest fork (by the creation order) that holds it, with its summary and pointers to that fork's lines, and runs no embedding or Haiku call; a kill during the copy, then a restart, still leaves one copy
- **Usage stats:** the fake `claude` returns a JSON envelope with set `usage` and `total_cost_usd`. Tests check that indexing and recall calls land in the right block, failed calls count, a stale-dropped result is not counted, a delivered interactive result is counted once, index records count distinct sessions and their messages, the default period is the current calendar month, `stats YYYY-MM` and `stats all` work, and numbers render as 999, 1K, 6.7K, 3M.

Outside the seam:

- **Cross-platform smoke CI.** A GitHub Actions workflow proves that the plugin works on macOS, Linux and Windows. It runs on every push to `master`, on every pull request, and on demand. The leg from Claude Code to the hook command is not tested: Claude Code's hook and skill runner is treated as proven, so the CI calls the hook wrappers and the skill commands itself, with the same JSON on stdin and environment variable (`CLAUDE_PLUGIN_ROOT`) that Claude Code passes, and with `SESSION_RECALL_DATA` set to a temp folder. Haiku calls go to the fake `claude` stub from the test seam, so the CI spends no tokens.
  - **Matrix:** `macos-latest` (arm64), an Intel macOS runner while GitHub still offers one, `ubuntu-24.04` (the last Ubuntu image that has Python 3.9), `ubuntu-latest` (the system Python, no `setup-python` step) and `windows-latest`. Windows steps run in Git Bash (`shell: bash`), as Claude Code does. On macOS the search must find the runner's own `/usr/bin/python3`; on `ubuntu-24.04` and Windows `actions/setup-python` installs 3.9; on `ubuntu-latest` the search finds the system Python, whatever its version.
  - **Steps, each a separate check:**
    1. The Python search finds a Python 3.9 or newer; a planted `python3` in a group-writable folder (POSIX) and a candidate path containing `..` are rejected; `SESSION_RECALL_PYTHON` naming an unusable interpreter prints the ignoring line and the search goes on to find a Python.
    2. Setup runs with `SESSION_RECALL_DATA` set to an empty temp folder and indexes the fixture sessions by keywords. The model may come from an `actions/cache` keyed on the pinned revision; the reachability CI below covers the real download.
    3. The fixture sessions in `tests/_fixtures/smoke/` are indexed, and their mirrors equal the committed ones byte for byte.
    4. `/session-recall <query>` with the question from design section 7 returns pointers to both fixture sessions with the expected JSONL lines.
    5. The SessionStart hook wrapper starts the daemon. A second start while it runs gives no second daemon, and killing it and calling a hook again starts a new one.
    6. The UserPromptSubmit wrapper hands a prompt to the daemon and returns at once, the daemon writes a pending file through the fake `claude`, and the PreToolUse wrapper delivers it once and moves it into `delivered/`.
    7. `/session-recall stats` prints the recall and indexing blocks.
    8. With the venv deleted, every hook wrapper exits 0 with no output.
    9. With `CLAUDE_PLUGIN_ROOT` pointing at a removed version folder and two sibling version folders present, the hook command runs the wrapper of the highest version.
- **Install reachability CI.** A GitHub Actions workflow runs on every push to `master` (which includes merges) and once a week on a schedule, and can also be started by hand (`workflow_dispatch`). It proves that a fresh install would still pass, against the real PyPI and Hugging Face:
  - On an `ubuntu-latest` runner, with no venv and no pip install, it runs the plugin's own model download (`model.download()`, standard library only) into an empty `SESSION_RECALL_DATA` folder: every file is fetched from the pinned Hugging Face revision and its sha256 must match the pin, including `onnx/model.onnx`. The smoke test covers the full setup, but it may restore the model from a cache; this job never does.
  - The runner covers one system and CPU, so the job also runs `pip download --only-binary=:all: --python-version 3.9` (required) and `3.12`, `3.13`, `3.14` (a missing wheel set only prints a `::warning::`, because setup falls back to an older Python) with each supported platform's tag set (one `--platform` per tag) for every package in the requirements file, so that a Python 3.9 wheel missing for any of them fails the job. The tag sets are: Windows `win_amd64`; Linux x86_64 and aarch64 `manylinux_2_28_<arch>`, `manylinux_2_27_<arch>`, `manylinux2014_<arch>`, `manylinux_2_17_<arch>`; macOS arm64 `macosx_14_0_arm64`, `macosx_13_0_arm64`, `macosx_11_0_arm64` and `macosx_11_0_universal2`; macOS x86_64 `macosx_13_0_x86_64`, `macosx_12_0_x86_64`, `macosx_11_0_x86_64`, `macosx_10_15_x86_64` and the matching `universal2` tags. A single tag is not enough: onnxruntime 1.19.2 ships only `manylinux_2_27`/`2_28` and `macosx_11_0_universal2` wheels for Python 3.9 (checked 2026-12-01).
  - A failure fails the workflow, which notifies the repository owner.

### Prior art

The tests in `tests/` follow this seam: `tests/_support/harness.py` builds the isolated environment and the fake `claude`. The measurements in the design doc were scratch probes: hook-event counts, overhead tokens and the rewake behaviour. The fake-`claude` stub carries over the stdin-input finding from those probes. `probity.config.js` enforces TDD and snake_case file names under `src/`.

## Out of Scope

- A remote or cloud index, and syncing the index across machines.
- Sessions from other tools (Codex and others).
- Indexing tool results.
- `asyncRewake` or `async`-hook delivery.
- `--bare` mode or API-key auth for Haiku calls.
- laya or any other local classifier model in place of Haiku.
- A GUI or dashboard for browsing history.
- Editing or annotating past sessions.

## Further Notes

These figures are measured on this Mac, an i7-4870HQ running macOS 12:

- Embedding takes 0.57 s for 500 tokens, 1.32 s for 1,000 and 3.7 s for 2,000. On Python 3.9.6 with fastembed 0.7.4 (2026-12-01, 30 s per setting on real 512-token chunks), 4 worker processes with 2 threads each ran at 539–741 tokens/s using 98% of the machine and about 1.4 GB of RAM per worker, and 1 process with 2 threads at 409–429 tokens/s using 25–35%. About 30M dialogue tokens, plus 14% for the chunk overlap, would take about 13–17 hours at full speed and about 22–23 hours under the cap, which is why history gets no vector backfill; parsing all 9,339 session files (5.77 GB) took 75 s and the keyword index 21 s (2026-12-02).
- A minimal Haiku call has 579 input tokens of overhead and takes 3.2 s with the chosen flags. With safe mode alone it was 17,282 tokens, and with only hooks disabled it was 33,456.
- The two-level search over 30 candidates took 8.4 to 12.4 s end to end (`--effort medium`, one process, two messages): message 1 about 5.8K tokens in 3.6 to 6.6 s, message 2 11K to 69K tokens in 3.8 to 7.4 s. A single `claude -p` call has a floor of about 4 to 5 s even for a one-item input. Interactive single-level search over 3 candidates is estimated at 5 to 7 s from the prompt, not measured. A third level of 5-prompt groups found fewer answers (6 of 9 against 7 of 9) and was slower (12.7 s against 10.8 s on average).
- The corpus averages about 186 typed prompts a day (median) and 354 (mean), 86% of them 5 words or longer.

- Python 3.9.6, fastembed 0.7.4, i7-4870HQ: importing fastembed took 0.76 s, loading the cached model 1.19 s, and a warm query embedding 38 ms for 13 words and 84 ms for 60 words. A fresh model download (523 MB) through an HTTPS proxy took 81 s on LibreSSL 2.8.3.

- The 10-minute validation run (design section 9, 2026-12-01) set the threshold to 0.59, kept 3 interactive candidates, and found 25 of 28 labelled answers with Haiku. 98% of typed prompts of 5 words or more pass the threshold; a search cost about $0.005, about $0.70 to $1.40 a day for this corpus.

These are not measured yet:

- ranking latency over the full index

Stop `additionalContext` and `--resume` were also checked in an interactive session (2026-12-01): the terminal showed `Stop hook feedback:` with the full text, and `--resume` appends to the same JSONL. Every hook delivery now sets `suppressOutput: true`. Checked interactively on 2026-12-02 with the flag on and off: the terminal prints no `additionalContext` for PreToolUse and UserPromptSubmit either way, and prints Stop `additionalContext` under `Stop hook feedback:` either way, because the hooks documentation describes no way to hide it. Stop therefore injects only the path of the delivered file. PreToolUse delivery and the subagent hooks were checked interactively too: injection reaches the main conversation and a working subagent, and a background subagent's hand-back arrives as a UserPromptSubmit starting with `<agent-message`, which is not a typed prompt.

Probe results (2026-12-01, `claude -p`):

- Subagent tool calls fire the main session's PreToolUse hook with the same `session_id`; their input carries `agent_id` and `agent_type`. `additionalContext` from that hook reaches the subagent's context, and the subagent quoted it in its report.
- A subagent's task prompt fires SubagentStart, not UserPromptSubmit; a finishing subagent fires SubagentStop with `agent_id`, and the main conversation's Stop has none.
- `--resume` appends to the same JSONL. `--fork-session` writes a new JSONL with a new `sessionId` that copies earlier records with the same `uuid` values (43 of 47). Interactive `claude --resume` appends to the same JSONL too.
