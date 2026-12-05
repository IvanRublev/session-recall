<div align="center">
 
  <img src="assets/logo.png" alt="session-recall logo: the Claude Code mascot in the Rekall memory chair" width="128" height="128" />
  <h1>session-recall</h1>

  <p>
    A Claude Code plugin that finds your earlier sessions and shows Claude the parts that answer your question.
  </p>


<p>
  <a href="https://code.claude.com/docs/en/skills"><img src="https://img.shields.io/badge/Claude_Code-plugin_%26_agent_skill-D97757?logo=claude&logoColor=white" alt="Claude Code plugin and agent skill" /></a>
  <a href="https://github.com/IvanRublev/session-recall/blob/master/LICENSE"><img src="https://img.shields.io/github/license/IvanRublev/session-recall.svg" alt="license" /></a>
  <a href="AGENTS.md#development"><img src="https://img.shields.io/badge/development-TDD-brightgreen" alt="developed test-first (TDD)" /></a>
</p>

<h4>
    <a href="docs/session-recall-design.md">Design</a>
  <span> · </span>
    <a href="https://github.com/IvanRublev/session-recall/issues/">Report Bug</a>
  <span> · </span>
    <a href="https://github.com/IvanRublev/session-recall/issues/">Request Feature</a>
</h4>

<br />

> *We can remember it for you wholesale.*
>
> — Philip K. Dick, *The Magazine of Fantasy & Science Fiction*, April 1966; the story behind the film *Total Recall*, 1990.

<br />

</div>

# Table of Contents

- [About the Project](#about-the-project)
  * [Interactive and explicit modes](#interactive-and-explicit-modes)
  * [Features](#features)
  * [How sessions are ranked](#how-sessions-are-ranked)
  * [How sessions are recalled](#how-sessions-are-recalled)
  * [Tech Stack](#tech-stack)
- [Getting Started](#getting-started)
  * [Prerequisites](#prerequisites)
  * [Installation](#installation)
  * [Run Locally](#run-locally)
- [Usage](#usage)
- [Contributing](#contributing)
- [License](#license)
- [Contact](#contact)
- [Acknowledgements](#acknowledgements)

## About the Project

You solved a problem in a Claude Code session three weeks ago, and now you cannot find which one it was. session-recall indexes every session under `~/.claude/projects/`, searches by meaning and by keyword, and points Claude to the matching conversation, so it reads the old answer instead of rediscovering it.

The index is local. Embeddings run on your machine, and the remote calls are Haiku judgements through your Claude subscription.

### Interactive and explicit modes

**Interactive mode** runs in the background while you work, so typing is never blocked. When an earlier session answers your prompt, Claude receives it in the same turn. When nothing is relevant, Claude receives nothing. A newer prompt cancels the search still running for the older one. 

Switch it off with `/session-recall interactive off` when hints from other projects distract you, and back on with `/session-recall interactive on`; explicit search and indexing keep working.

**Explicit mode** is for when you want to find the answer explicitly. Run `/session-recall <query>` and Claude answers from the earlier sessions that match your query, with their dates and excerpts. Subagents can run it too, so the main conversation can send several of them to look up different earlier topics at the same time.

Both modes use one path: hybrid ranking picks candidate sessions, then Claude Haiku judges which prompts in them answer the question. They differ in the trigger and the number of candidates for an answer.

| | Interactive | Explicit |
|---|---|---|
| Trigger | every typed prompt of 5 words or more in the main conversation | `/session-recall <query>`, in the main conversation or a subagent |
| Candidates | top 3 | top 30 |
| Haiku search | one message with every node of the 3 sessions | two levels: sessions first, then the nodes of the kept sessions |
| Result | at most 3 sessions, 2 file pointers each | at most 5 sessions, 3 file pointers each |
| Delivery | injected into the same turn, at Claude's next tool call or at the end of a text-only answer, or with your next prompt | printed into the context that ran the command |

Each file pointer carries a file path, short excerpt of the question, and the answer, so Claude often does not need to open the file.

### Features

- Hybrid search: vectors and keywords fused, with a boost for the current project and a decay for old sessions.
- Vectors and summaries are build up on the sessions you use and the ones recall points into for most relevant answer.
- Initial index over all history at setup is keyword only with no LLM calls: about 2 minutes for 1,550 sessions. 
- The full index takes about 12% of the size of the session files it covers. 
- Vector search reads memory-mapped files and uses at most about 100 MB of RAM, however large the index grows.
- Runs on macOS, Linux and Windows.

### How sessions are ranked

To find candidate sessions that likely answer a query, the daemon gives every indexed session a rank. Ranking combines [cosine similarity](https://en.wikipedia.org/wiki/Cosine_similarity) of embeddings, which matches the meaning of the query, with [BM25](https://en.wikipedia.org/wiki/Okapi_BM25), a keyword search that scores how well the words match. Sessions from the current project get a small boost, and older sessions are scored down by a decay over time.

For a query `q`, a session `s` and the current project `P`, the plugin computes:

```
v(s)      = max over chunks c of s: cos(q, c) + (0.05 if project(s) = P else 0)
k(s)      = max over messages m of s: BM25(q, m) · (1.05 if project(s) = P else 1)
fused(s)  = 1/(60 + rank_v(s)) + 1/(60 + rank_k(s))       (second term 0 without a keyword hit)
decay(s)  = 0.68 + 0.32 · 0.5^(age_days(s) / 90)         age = now − last typed prompt of s
final(s)  = fused(s) · decay(s)
```

- `v(s)` is the best vector match: 512-token chunks with a 64-token overlap, embedded with [`nomic-embed-text-v1.5`](https://huggingface.co/nomic-ai/nomic-embed-text-v1.5). Sessions from the current project get a small boost.
- `k(s)` is the best BM25 keyword match over the session's typed prompts and Claude's text replies.
- `fused(s)` merges the two rankings by reciprocal rank fusion.
- `decay(s)` halves the age penalty every 90 days and never goes below 0.68, so a perfect old match still beats a weak recent one.

The candidates are the top sessions by `final(s)`.

### How sessions are recalled

Ranking only picks candidates. Which part of a candidate answers the question is decided by Claude Haiku, reading the session as a tree: the session summary on top, one node per typed prompt below it. A node is your prompt plus a short summary of what Claude did in reply.

Example query: `/session-recall how did we optimize my LinkedIn profile?`

```
QUERY -> hybrid ranking -> top 30 sessions
                                |
                                v
 LEVEL 1  Haiku reads one summary per session, and keeps the ones likely having the answer
          keep -> s7 "LinkedIn profile rewrite", s12 "CV layout"   2 of 30
          drop -> the other 28

 LEVEL 2  Haiku reads every node of the kept sessions and picks the ones whose summary suggests they answer it

          session s7
          |- n1  "rewrite my headline" -> 3 variants            no
          |- n2  "shorter, no buzzwords" -> new headline        no
          |- n3  "what keywords rank" -> keyword list           maybe
          |- n4  "thanks"                                       no
          |- n5  "optimize About section" -> full rewrite       YES
          `- n6  "now the experience bullets" -> bullets        YES
                                                                |
                                                                v
 RESULT   pointer = session file + line range + question excerpt + answer excerpt
          pointers n5 and n6 come up; n3 is shown only when there is no YES, marked "possible"
                                                                |
                                                                v
 ANSWER   Claude reads the pointers and answers (opening the session file if an excerpt is not enough):
          "We rewrote the About section and the experience bullets, ..."
```

Fallbacks:

- If no session summary exists yet, the session shows its first 3 prompts and its best message by rank inside the session.
- If no node summary exists yet, the node shows Claude's longest reply, cut to 300 characters.

Explicit search over 30 candidates takes 8.4 to 12.4 s end to end, measured on 9 questions over sessions of 30 to 270 prompts:

- Level 1 is about 5.8K tokens and takes 3.6 to 6.6 s.
- Level 2 is 11K to 69K tokens and takes 3.8 to 7.4 s.

### Tech Stack

<details>
  <summary>Runtime</summary>
  <ul>
    <li><a href="https://www.python.org/">Python 3.9 or newer</a> (the freshest available) with the standard library for the plugin code</li>
    <li><a href="https://code.claude.com/">Claude Code</a> hooks, skills and the <code>claude</code> CLI</li>
    <li>Bash for the hook and skill wrappers (Git Bash on Windows)</li>
  </ul>
</details>

<details>
  <summary>Search</summary>
  <ul>
    <li><a href="https://github.com/qdrant/fastembed">fastembed</a> with <a href="https://huggingface.co/nomic-ai/nomic-embed-text-v1.5">nomic-embed-text-v1.5</a> for embeddings</li>
    <li><a href="https://github.com/quickwit-oss/tantivy-py">tantivy</a> for BM25 keyword search</li>
    <li>Claude Haiku, through <code>claude -p</code>, for summaries and relevance judgements</li>
    <li><a href="https://github.com/VectifyAI/PageIndex">PageIndex</a> markdown tree algorithm, ported</li>
  </ul>
</details>

## Getting Started

### Prerequisites

- Claude Code, with the `claude` CLI on your `PATH` and logged in with your subscription.
- Python 3.9 or newer; setup uses the freshest one it finds. On macOS the Command Line Tools provide `/usr/bin/python3`.
- 547 MB of disk space and a network connection for the one-time embedding model download.

### Installation

In Claude Code:

```
/plugin marketplace add IvanRublev/session-recall
/plugin install session-recall@session-recall
```

The plugin installs the skill and its hooks. To pick up new releases later, run `/plugin marketplace update session-recall`.

Then run `/reload-plugins` to load the plugin, and run setup once:

```
/session-recall setup
```

Setup creates the plugin's Python environment, downloads the embedding model from Hugging Face and indexes your history by keyword. Setup uses every CPU while it indexes; the 5-minute sweep and the Stop hook stay at 30% of the machine. Stopping setup during the indexing keeps every session indexed so far searchable; run it again and it continues where it left off.

Setup raises `cleanupPeriodDays` in `~/.claude/settings.json` to at least 9999, so Claude Code keeps the session files that recall points into.

After setup, results reach Claude in two ways:

- **Explicit mode:** the command prints the result into the conversation as tool output. You can see it, and Claude reads it and answers from it.
- **Interactive mode:** a hook passes the result to Claude behind the scenes. It is not a chat message, and the plugin does not print it for you. The terminal does not print the result block, also when it arrives at the end of an answer.

Claude sees the same text in both modes.

### Run Locally

Clone the repository and run it as a local plugin:

```bash
git clone https://github.com/IvanRublev/session-recall.git
cd session-recall
claude --plugin-dir .
```

To run the tests, follow the Development section in [AGENTS.md](AGENTS.md). The tests read synthetic fixtures committed in [tests/_fixtures/](tests/_fixtures/).

## Usage

Interactive mode needs no command: type as usual and a relevant earlier session reaches Claude on its own. The commands below are for explicit search and for managing the index.

### Search earlier sessions

```
> /session-recall what did we decide about slow tests showing up as ERROR in our test runner?

1. 2026-09-03 23:12+0200 · app · Fixed wallclock budgets sized per command instead of per script (jsonl L1075-1462)

Claude: On 2026-09-03 we found the budget was sized per command, not per script,
so slow scenarios hit the limit and were reported as ERROR. We changed it to a
budget for the whole script. (Ctrl+O for full matches)
```

### Turn interactive recall off and on

```
> /session-recall interactive off

session-recall: interactive recall is off. /session-recall <query> still searches earlier sessions. Turn it on with /session-recall interactive on.


> /session-recall interactive on

session-recall: interactive recall is on.
```

### Pause and resume background indexing

```
> /session-recall index off

session-recall: background indexing is off and the daemon is stopped. Searches and indexing wait for /session-recall index on.


> /session-recall index on

session-recall: indexing is on.
```

### Index sessions and check status

```
# Targets for index command: 2026-09 (one month), 2w (weeks), 3m (months),
# a session id (one session), or no target (every session not yet indexed).

> /session-recall index 30d

indexed 4, unchanged 1546, skipped 0


> /session-recall status

sessions indexed: 1550 (6,638 noninformative skipped), with vectors: 12, summarized: 9
index queue: 43 sessions waiting (embedding 41, summary 2), about 18 min left
indexing: on
interactive recall: on
```

### See token use and equivalent cost

```
# Periods for stats command: no period (current calendar month), 2026-11 (one specific month), all (every recorded period).

> /session-recall stats

session-recall stats · December 2026 (1–31 Dec)

Recall
  items recalled  14 from 6 sessions (~9.1K tokens)
  Haiku           6 calls · 120K in · 2.1K out · $0.09

Indexing
  sessions        4 (310 messages)
  Haiku           3 calls · 40K in · 1.2K out · $0.05
  failed/retried  0 / 0

Total Haiku $0.14 at API prices; on a subscription it counts against your plan quota.
```

## Contributing

Contributions are welcome. Open an issue first for larger changes. The design is in [docs/session-recall-design.md](docs/session-recall-design.md) and the requirements are in [docs/session-recall-spec.md](docs/session-recall-spec.md). The Development section in [AGENTS.md](AGENTS.md) explains how to set up and run the tests.

## License

Distributed under the MIT License. See `LICENSE` and `NOTICE`.

## Contact

Ivan Rublev - https://ivanrublev.com

Project link: https://github.com/IvanRublev/session-recall. Found a bug? [File an issue](https://github.com/IvanRublev/session-recall/issues).

## Acknowledgements

- [PageIndex](https://github.com/VectifyAI/PageIndex) for the markdown tree algorithm
- [nomic-embed-text-v1.5](https://huggingface.co/nomic-ai/nomic-embed-text-v1.5) for the embedding model
- [Shields.io](https://shields.io/) for the badges
- [Awesome README Template](https://github.com/Louis3797/awesome-readme-template) for the README layout
