# PageIndex capabilities and limits

Notes from a 2026-11-30 session reading https://github.com/VectifyAI/PageIndex (README, `pageindex/agent_tools.py`, `examples/results`, and the `page-search-benchmark` README) and https://github.com/NandhaKishorM/laya (README). Anything marked "estimate" or "not verified" was not measured.

## 1. How PageIndex works

PageIndex has no chunks and no vector database.

- **Index:** one tree per document, built from the PDF's own layout (a table of contents). Each node holds `title`, `node_id`, `start_index`, `end_index`, `summary` and child `nodes`. The structure comes from the PDF layout without an LLM. The index model only writes summaries and refines the tree.
- **Retrieve:** an LLM agent reads the tree, picks sections, calls `get_page_content(doc_id, "5-7")`, and answers.
- **Cost of indexing:** about $0.001 per page with the default index model (README: a 1,000-page textbook costs a little over a dollar).

## 2. Scale and speed limits

- There is no published "N chunks in under a second" figure. Retrieval is LLM reasoning with several tool-call round trips, so it takes seconds, not milliseconds.
- The only "about a second" claim is for the cloud **Page Search API**, which is a different product. It scores every page of one document against the question. Their benchmark: 1.1 s to upload and search a 160-page 10-K (median of 5 runs), over 80 questions on 39 filings.
- Local mode handles text-based PDFs only. Scans and images need PageIndex Cloud.
- No tested limit on corpus size is published. With many documents, the agent must first choose a document from the list.
- For sub-second recall over millions of chunks, a vector or BM25 index is the right tool. PageIndex suits deep reading of a few long documents.

## 3. Does a 1,000-page tree fit in context?

Yes, for any current Claude model. Sizes of the repo's example trees (estimate: 3.5 bytes per token):

| Document | Tree JSON | About |
|---|---|---|
| PRML (Bishop textbook, about 700 pages) | 49 KB | 14k tokens |
| Reg Best Interest proposed rule (several hundred pages) | 132 KB | 38k tokens |

A 1,000-page tree is roughly 15k to 60k tokens, which fits a 200k window. The page text pulled by the agent costs more: about 500 to 800 tokens per page, so a 20-page read adds 10k to 16k tokens. Many documents may need a 1M window. Not verified: the window sizes of the Claude 5.x models, and a real run on a 1,000-page file.

## 4. Rules the agent follows to choose pages

The LLM decides. Tool descriptions steer it, and a few caps are enforced in code. There is no scoring, threshold or top-k.

**Prompted rules (`pageindex/agent_tools.py`)**

1. **Pick the document first.** `browse_documents()` returns names and descriptions, and the agent matches them to the question. One clear match: proceed without asking. Several equal matches: ask the user. No match: rephrase, then page through the whole library (`limit: 50`) before saying "not found".
2. **Structure before content.** For a document over 20 pages (`STRUCTURE_FIRST_PAGE_THRESHOLD = 20`), `get_document_structure()` is REQUIRED first. The agent takes the page numbers from the outline.
3. **Tight page ranges.** `get_page_content()` says "never the whole document at once". The `pages` argument takes strings like `"5"`, `"3,7,10"`, `"5-10"` or `"1-3,7,9-12"`.
4. **Grounding.** With citations on, the agent answers only from pages it read, says so when the documents do not answer, and never fills gaps from general knowledge.

**Hard caps in code**

- A tool response is capped at about 95,000 characters (`TOOL_RESPONSE_CHAR_LIMIT = 100_000` times 0.95). Content past the cap is omitted.
- A page spec over 10,000 pages (`_MAX_REQUESTED_PAGES`) is rejected.
- The managed chat loop defaults to 10 turns (`local_chat.py:2658`). If the agent has not finished, it errors.
- Large outlines come back in parts (`part` parameter) until `pagination.has_more` is false.

Not verified: any extra system-prompt guidance inside `local_chat.py`.

## 5. Can Haiku run the whole search?

Technically yes:

```python
client = PageIndexClient(
    index="anthropic/claude-haiku-5-5",
    chat="anthropic/claude-haiku-5-5",
)
```

With a Claude subscription, use `claude-code/haiku` for both. The README says `index=` can be a basic model, and says to use "the best model you can afford" for `chat=`. No benchmark of Haiku as the search model was found, so the accuracy loss is unknown.

Risks on the search side: wrong sections, stopping early, and using up the 10-turn default on hard questions.

### What "picking the wrong sections" means

The model reads titles and summaries and requests page ranges that do not hold the answer:

1. **Wrong section:** a question about the 2023 operating margin pulls "Liquidity and Capital Resources" when the figure sits in "Segment Results".
2. **Missed section:** the answer spans a main table and a later footnote, and only one is pulled.
3. **Stopping early:** the first pages look plausible and the model answers without checking the rest.

The failure is visible in the tool calls: compare the pages requested with the pages that hold the answer. A weaker model is more likely to fail this way when locating the answer needs two or more inference steps. Whether Haiku produces more "several equal matches" at the document-pick step than a stronger model is unknown. That step only applies when no `doc_id` is passed and more than one document is indexed. Good document names and descriptions matter more than the model.

## 6. Local classifier option: laya

laya (https://github.com/NandhaKishorM/laya) is a local decision engine. A frozen reader (0.8B default, up to 27B) feeds a small engine that returns typed answers (`choice`, `score`, `noul` yes/no) with calibrated probabilities, a conformal prediction set, `abstain` and `route` (`auto` or `review`). It takes up to 73k tokens of context and can be fitted on your own labeled CSV in seconds.

Where it would fit: section pick, the stop-early check, and document pick (see section 7).

**Install:** Python 3.10 or newer, and `python -m pip install laya` in a venv. It pulls `torch` 2.14, `transformers` 5.x and `huggingface_hub` 1.x, and downloads the reader weights from Hugging Face on first run. Extras are optional (`laya[vision]`, `[audio]`, `[onnx]`, `[serve]`, `[mcp]`, framework integrations). Video input needs the `ffmpeg` binary.

**On this machine (i7-4870HQ from 2014, 4 cores / 8 threads, 16 GB RAM, macOS 12):** not practical.

- **Install risk:** I believe PyTorch stopped publishing Intel-Mac wheels after 2.2.x, so `torch` 2.14 may not install. Check with `python3 -m pip install --dry-run laya`.
- **RAM (estimate):** about 3.2 GB for fp32 weights, about 4 to 6 GB with short inputs, more with a long tree. It fits in 16 GB.
- **Speed (estimate):** about 60 input tokens per second, from 1.6 GFLOP per token at roughly 100 GFLOPS. The README's CPU numbers (113 ms per question) are for the older 421M encoders on a 28-thread, 56-core Mac Pro, not for this reader.

| Use case | Input size | Time on this CPU |
|---|---|---|
| Document pick (descriptions only) | about 500 tokens | about 8 s |
| One section's title plus summary | about 200 tokens | about 3 s |
| Per-node `noul` over 100 nodes | 100 x 200 tokens | about 5 min |
| Whole tree as one input | 15k to 60k tokens | about 4 to 17 min |
| Stop-early check on 10 pulled pages | about 7k tokens | about 2 min |

Other risks: laya's benchmarks cover classification with a handful of options plus banking77 (77 classes, 87.5%). A node list of hundreds is untested. It needs labels from your own documents (their example uses 60 rows). The README says it loses to large hosted models zero-shot on generic suites.

Not verified: nothing from laya was installed or run.

## 7. Plan: three Haiku gates instead of laya

Use separate Haiku API calls as gates. This needs no local install, takes about 1 s per call, and costs a few cents per question. Implement them as functions in your own agent loop (Option B in the PageIndex README, using `client.agent_tools()`).

1. **Section pick.** One call per question. Send the question and every top-level node (`node_id`, title, summary, page range). Ask for JSON such as `{"picks":[{"node_id":"0007","verdict":"yes|maybe|no"}]}`. One call, not one per node, so the model compares the nodes. Pull the pages of the `yes` nodes. If everything is `maybe` or nothing is `yes`, hand the choice back to the main agent.
2. **Stop-early check.** After each `get_page_content()`, send the question and the pulled text, and ask for `{"answered":"yes|partial|no","missing":"..."}`. For `partial` or `no`, put `missing` into the next structure lookup. Wrap `get_page_content` so the check always runs, because a tool that the prompt only suggests can be ignored. Cap the text at about 10 pages.
3. **Document pick.** Skip it when `doc_id` is passed. Otherwise send the question and the document names and descriptions, and ask for `{"doc":"<name>"|"ambiguous"}`. Ask the user only on `ambiguous`.

Caveats:

- If `chat=` is also Haiku, the gate shares the main model's blind spots, so errors will correlate. The gain comes from a narrow prompt, forced JSON and an explicit `maybe`, not from independence. A stronger model for gate 1 only (one call) fixes that cheaply.
- Gate 2 adds one call per read, with cost proportional to the page text sent.
- Cache the tree with prompt caching so repeated gate 1 calls and later turns do not pay for it again.

## 8. How to validate

Write 20 questions from your own documents with the correct answer pages. Run three variants and compare the pages picked, the number of turns used and the answer correctness:

1. Haiku as `chat=`, no gates.
2. A stronger model as `chat=`, no gates.
3. Haiku as `chat=` plus the three gates.

Nothing in section 7 has been written or measured yet.
