"""Regenerates tests/_fixtures/examples/vectors/ from tests/_fixtures/examples/*.jsonl with the real chunker and embedder.

Run from the repository root: python3 tests/_support/make_example_vectors.py
"""

import os
import shutil
import sys
import tempfile
from pathlib import Path

import harness

harness.use_tantivy()
harness.use_fastembed()
EXAMPLES = harness.REPO / "tests" / "_fixtures" / "examples"
OUT = EXAMPLES / "vectors"


def session_rows(sid):
    """([(session idx, node line, line, char_start)], [chunk text]) of an indexed session, as the daemon queues them."""
    from session_recall.vector import chunker
    from session_recall.index import indexer
    from session_recall.core.paths import data_dir

    idx = indexer.session_index(data_dir(), sid)
    ids, texts = [], []
    for node_line, line, text in indexer.messages_of(sid)[1]:
        for start, chunk in chunker.chunks(text):
            ids.append((idx, node_line, line, start))
            texts.append(chunk)
    return ids, texts


def embed(texts):
    import numpy
    from session_recall.vector import embedder, model

    loaded = model.load(threads=2)
    return numpy.concatenate([embedder.documents(loaded, texts[i : i + 16]) for i in range(0, len(texts), 16)])


def index_examples(root):
    """Points the environment at a fresh data folder under `root` and indexes the 15 example sessions in name order."""
    from session_recall.index import indexer

    os.environ.update(
        SESSION_RECALL_DATA=str(root / "data"),
        CLAUDE_CONFIG_DIR=str(root / "claude"),
        SESSION_RECALL_TEST_NO_BIRTHTIME="1",
    )
    (root / "data").mkdir()
    (root / "data" / "models").symlink_to(harness.model_cache() / "models")
    project = root / "claude" / "projects" / "-examples"
    project.mkdir(parents=True)
    sids = []
    for path in sorted(EXAMPLES.glob("*.jsonl")):
        shutil.copy(str(path), str(project / path.name))
        sids.append(path.stem)
        indexer.index_session(path.stem)
    return sids


def main():
    import numpy
    from session_recall.vector import vectors

    with tempfile.TemporaryDirectory(prefix="session-recall-examples-") as folder:
        root = Path(folder)
        sids = index_examples(root)
        ids, texts = [], []
        for sid in sids:
            more_ids, more_texts = session_rows(sid)
            ids += more_ids
            texts += more_texts
        print("%d chunks of %d sessions" % (len(texts), len(sids)), flush=True)
        vectors.append(root / "out", numpy.array(ids), embed(texts))
        shutil.rmtree(str(OUT), ignore_errors=True)
        shutil.copytree(str(root / "out" / "vectors"), str(OUT))
        shutil.copy(str(root / "data" / "sessions.json"), str(OUT / "sessions.json"))


if __name__ == "__main__":
    sys.exit(main())
