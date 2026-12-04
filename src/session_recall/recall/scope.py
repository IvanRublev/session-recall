"""One indexed session as the explicit search reads it, and the best message inside a scope (design section 6.1)."""

import functools
import json
import re

from ..index import indexer, mirror
from ..vector import vectors
from ..core.paths import data_dir

RRF_K = 10
VECTOR_WEIGHT = 5  # the vector list counts this many times the keyword list in the fusion
SECOND_WEIGHT = 0.5  # a node scores its best message plus this share of its second best
_WORD = re.compile(r"[^\W_]+")


class Session:
    """The files of one indexed session, read when first needed. Raises OSError for a session deleted meanwhile."""

    def __init__(self, sid, meta):
        self.sid, self.meta = sid, meta
        self.folder = data_dir() / "sessions" / sid
        self.tree = indexer._read_json(self.folder / "tree.json", {})
        self.nodes = self.tree.get("structure", [])
        self.idx = next(
            (int(i) for i, s in indexer._read_json(data_dir() / "sessions.json", {}).items() if s == sid), None
        )
        self._lines = None
        self._messages = {}

    @property
    def mirror_path(self):
        return self.folder / "mirror.md"

    def messages(self, j):
        """[(JSONL line, local time, text)] of node `j`: its prompt, then Claude's text messages."""
        if j not in self._messages:
            if self._lines is None:
                self._lines = self.mirror_path.read_text(encoding="utf-8").split("\n")
            first, last = self.nodes[j]["mirror_lines"]
            self._messages[j] = mirror.node_messages(self._lines[first - 1 : last])
        return self._messages[j]

    def all_messages(self):
        return [m for j in range(len(self.nodes)) for m in self.messages(j)]

    def project(self):
        """The working directory of the session's first record that names one, else its project folder name."""
        try:
            with open(self.meta["jsonl"], encoding="utf-8") as handle:
                for _, raw in zip(range(200), handle):
                    try:
                        cwd = json.loads(raw).get("cwd")
                    except (ValueError, AttributeError):
                        continue
                    if isinstance(cwd, str) and cwd:
                        return cwd
        except (OSError, KeyError):
            pass
        return self.meta["project"]


def best_message(query, session, lines):
    """(JSONL line, char_start of its best chunk or None) of the message among `lines` that best answers `query`, or None.

    The vector list ranks the messages that have vectors by their best chunk cosine, the keyword list ranks those among
    the query's top 500 BM25 hits by score; the fused score is 1/(10 + rank) summed over the lists a message is in, the
    vector list weighted 5 times. The node whose best message plus half its second best scores highest is chosen (the
    answer usually sits next to another message on the same topic), then the highest message inside it; a tie goes to
    the earlier node and the earlier message. No project boost and no recency decay.
    """
    fused = {}
    for rank, line in enumerate([ln for ln, _ in query.hits.get(session.sid, []) if ln in lines], 1):
        fused[line] = fused.get(line, 0) + 1 / (RRF_K + rank)
    chunks = {}
    if query.vector is not None and session.meta.get("vectors") and session.idx is not None:
        chunks = {
            ln: v for ln, v in vectors.message_scores(data_dir(), query.vector, session.idx).items() if ln in lines
        }
        for rank, line in enumerate(sorted(chunks, key=lambda ln: (-chunks[ln][0], ln)), 1):
            fused[line] = fused.get(line, 0) + VECTOR_WEIGHT / (RRF_K + rank)
    if not fused:
        return None
    nodes = [[m[0] for m in session.messages(j) if m[0] in fused] for j in range(len(session.nodes))]
    nodes = [n for n in nodes if n] or [list(fused)]  # a session without a tree is one node

    def node_score(node):
        top = sorted((fused[ln] for ln in node), reverse=True)
        return top[0] + SECOND_WEIGHT * (top[1] if len(top) > 1 else 0)

    node = min(nodes, key=lambda n: (-round(node_score(n), 12), min(n)))
    line = min(node, key=lambda ln: (-round(fused[ln], 12), ln))
    return line, chunks[line][1] if line in chunks else None


@functools.lru_cache(maxsize=1)
def _stem():
    try:
        from py_rust_stemmers import SnowballStemmer

        return SnowballStemmer("english").stem_word
    except ImportError:  # shortcut: without the stemmer (shipped with fastembed) only exact words centre the window
        return lambda word: word


def view(text, question, chunk_start, width):
    """`text` cut to `width` characters on one line, with … where it is cut.

    The cut is centred on the first word of `text` that is a query term after stemming; with none found it starts
    at `chunk_start` (the best chunk's `char_start`) when there is one, else at the text start.
    """
    stem = _stem()
    wanted = {stem(w) for w in _WORD.findall(question.lower())}
    start = chunk_start or 0
    for word in _WORD.finditer(text):
        if stem(word.group().lower()) in wanted:
            start = max(0, word.start() - width // 2)
            break
    shown = " ".join(text[start : start + width].split())
    return ("… " if start else "") + shown + (" …" if start + width < len(text) else "")
