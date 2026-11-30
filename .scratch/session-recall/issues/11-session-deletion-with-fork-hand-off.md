# 11: Session deletion with fork hand-off

**What to build:** When a session's JSONL disappears, the nodes it shares with its forks are handed to the earliest remaining fork before the session is deleted, so no node is lost and none is re-embedded or re-summarized (design section 3, Indexing algorithm, step 9). The same hand-off moves a fork's vector rows and keyword documents to its original when the original is indexed after the fork.

**Blocked by:** 07 (Haiku runner and summaries), 09 (Recall requests and the wanted map)

**Status:** ready-for-agent

**Acceptance criteria:**

- [x] For each node of the deleted session, the earliest remaining session (by the creation order of ticket 02: first-record timestamp, then JSONL birth time, then lower session id) whose `forked_from` names it and whose JSONL holds the node's prompt `uuid` takes the node. That fork's mirror and tree are rebuilt from its own JSONL with no LLM call, keeping the copied node summary by node id. The node's vector rows are copied with their lines re-keyed by message `uuid` to the fork's JSONL lines, each chunk keeping its `char_start`, and its keyword documents are added from those lines. The fork is committed in the fixed write order, with no embedding and no Haiku call.
  > 2026-12-02 07:06+0100 `indexer._hand_off` rebuilds forks in creation order with `index_session(force=True, gone=sid)`: the earliest fork holding the uuid keeps the node, summary copied by node id, `_move_vectors` re-keys rows by `message_uuids` keeping `char_start`; no embed/Haiku call in that path (tests/test_fork_hand_off.py DeletionTest).
- [x] Deleting the original of forks B and C leaves each shared node searchable exactly once, in the earliest fork that holds it, with its summary and pointers to that fork's lines, and runs no embedding or Haiku call.
  > 2026-12-02 07:06+0100 test_each_shared_node_lives_once_in_the_earliest_fork_with_summary_and_vectors: bbb holds p1,p2,b3, ccc only c3, keyword hits only in bbb once each, rows re-keyed to bbb's lines.
- [x] A node already in the fork's tree is not copied again, so a kill during the copy, then a restart, still leaves one copy.
  > 2026-12-02 07:06+0100 `vectors.hand_off` skips rows dst already holds, keyword docs are replaced by key; test_a_hand_off_run_twice_leaves_one_copy and test_a_kill_during_the_copy_then_a_restart_leaves_one_copy (child killed by crash seam, rerun) both leave 5 rows and 2 keyword hits.
- [x] When the original is indexed after its fork, the fork's vector rows and keyword documents for the moved nodes go to the original by the same hand-off machinery. The vector rows are re-keyed by message `uuid` to the original's JSONL lines, each chunk keeping its `char_start`; the keyword documents are added from the original's lines and deleted from the fork. A fixture that indexes the fork first, with vectors, and the original second leaves each node's vectors and keyword documents only in the original.
  > 2026-12-02 07:06+0100 `index_session` sends the rows of a node the session drops to the earliest earlier holder (`heirs` -> `_move_vectors(move=True)`); test_vectors_and_keyword_documents_of_moved_nodes_go_to_the_original.
- [x] After the hand-off the session folder, its `sessions.json` entry, its wanted-map entry, its queued embedding and summary work and its keyword documents by `sid` are deleted.
  > 2026-12-02 07:06+0100 `remove_session` runs `_hand_off` then deletes keyword docs, wanted entry, sessions.json entry and folder; test_the_session_and_everything_filed_under_it_is_deleted; daemon sweep already drops pool/stopped work before calling it.

> Acceptance criteria gate: passed 2026-12-02 07:17+0100
> Agentic self-review gate: passed 2026-12-02 07:17+0100
> Visual design gate: no-ui 2026-12-02 07:17+0100
