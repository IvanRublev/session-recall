"""Messages -> embedding chunks of nomic-embed-text-v1.5 tokens (design section 3, step 3)."""

from . import model

CHUNK_TOKENS = 512
OVERLAP_TOKENS = 64
QUERY_TOKENS = 2048
DOCUMENT_PREFIX = "search_document: "
QUERY_PREFIX = "search_query: "

_tokenizers = {}


def _offsets(text):
    path = str(model.repo_dir() / "snapshots" / model.REVISION / "tokenizer.json")
    if path not in _tokenizers:
        from tokenizers import Tokenizer

        tokenizer = Tokenizer.from_file(path)
        tokenizer.no_truncation()
        tokenizer.no_padding()
        _tokenizers[path] = tokenizer
    return _tokenizers[path].encode(text, add_special_tokens=False).offsets


def chunks(text):
    """[(char_start, chunk text)] of one message: windows of 512 tokens that share 64 tokens with the next."""
    offsets = _offsets(text)
    found = []
    for first in range(0, len(offsets), CHUNK_TOKENS - OVERLAP_TOKENS):
        window = offsets[first : first + CHUNK_TOKENS]
        found.append((window[0][0], text[window[0][0] : window[-1][1]]))
        if first + CHUNK_TOKENS >= len(offsets):
            break
    return found


def cut_query(text):
    """`text` cut to its first 2,048 tokens."""
    offsets = _offsets(text)
    return text if len(offsets) <= QUERY_TOKENS else text[: offsets[QUERY_TOKENS - 1][1]]
