import json
from datetime import datetime

USAGE = {
    "input_tokens": 1000,
    "output_tokens": 200,
    "cache_creation_input_tokens": 3000,
    "cache_read_input_tokens": 40000,
}


def ledger(env, kind=None):
    path = env.data / "usage.jsonl"
    found = [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []
    return [r for r in found if kind is None or r["type"] == kind]


LEDGER = [
    {
        "type": "haiku",
        "time": datetime(2026, 12, 3, 12).timestamp(),
        "purpose": "recall",
        "task": "search",
        "mode": "explicit",
        "sessions": ["a"],
        "input_tokens": 100,
        "cache_creation_input_tokens": 200,
        "cache_read_input_tokens": 700,
        "output_tokens": 300,
        "total_cost_usd": 0.25,
        "failed": False,
        "retry": False,
    },
    {
        "type": "haiku",
        "time": datetime(2026, 12, 4, 12).timestamp(),
        "purpose": "recall",
        "task": "search",
        "mode": "interactive",
        "sessions": ["a"],
        "input_tokens": 0,
        "cache_creation_input_tokens": 0,
        "cache_read_input_tokens": 5400,
        "output_tokens": 6400,
        "total_cost_usd": 0.17,
        "failed": False,
        "retry": False,
    },
    {
        "type": "recall",
        "time": datetime(2026, 12, 4, 12).timestamp(),
        "mode": "interactive",
        "delivery": "tool",
        "sessions": ["a", "b"],
        "items": 3,
        "characters": 4000,
        "tokens": 1000,
    },
    {
        "type": "recall",
        "time": datetime(2026, 12, 5, 12).timestamp(),
        "mode": "explicit",
        "delivery": "explicit",
        "sessions": ["b", "c"],
        "items": 2,
        "characters": 8000,
        "tokens": 2500,
    },
    {
        "type": "haiku",
        "time": datetime(2026, 12, 6, 12).timestamp(),
        "purpose": "index",
        "task": "summary",
        "mode": None,
        "sessions": ["a"],
        "input_tokens": 1000000,
        "cache_creation_input_tokens": 1000000,
        "cache_read_input_tokens": 1000000,
        "output_tokens": 1500,
        "total_cost_usd": 3.0,
        "failed": False,
        "retry": False,
    },
    {
        "type": "haiku",
        "time": datetime(2026, 12, 6, 13).timestamp(),
        "purpose": "index",
        "task": "summary",
        "mode": None,
        "sessions": ["a"],
        "input_tokens": 10,
        "cache_creation_input_tokens": 0,
        "cache_read_input_tokens": 0,
        "output_tokens": 0,
        "total_cost_usd": 0.5,
        "failed": True,
        "retry": False,
    },
    {
        "type": "haiku",
        "time": datetime(2026, 12, 6, 14).timestamp(),
        "purpose": "index",
        "task": "summary",
        "mode": None,
        "sessions": ["a"],
        "input_tokens": 10,
        "cache_creation_input_tokens": 0,
        "cache_read_input_tokens": 0,
        "output_tokens": 5,
        "total_cost_usd": 0.25,
        "failed": False,
        "retry": True,
    },
    {
        "type": "index",
        "time": datetime(2026, 12, 6, 11).timestamp(),
        "session": "a",
        "status": "keywords",
        "messages": 10,
    },
    {
        "type": "index",
        "time": datetime(2026, 12, 6, 12).timestamp(),
        "session": "a",
        "status": "summarized",
        "messages": 12,
    },
    {
        "type": "index",
        "time": datetime(2026, 12, 6, 12).timestamp(),
        "session": "b",
        "status": "keywords",
        "messages": 1000,
    },
    {
        "type": "haiku",
        "time": datetime(2026, 11, 20, 12).timestamp(),
        "purpose": "index",
        "task": "summary",
        "mode": None,
        "sessions": ["z"],
        "input_tokens": 50,
        "cache_creation_input_tokens": 0,
        "cache_read_input_tokens": 0,
        "output_tokens": 50,
        "total_cost_usd": 1.0,
        "failed": False,
        "retry": False,
    },
    {
        "type": "index",
        "time": datetime(2026, 11, 20, 12).timestamp(),
        "session": "z",
        "status": "keywords",
        "messages": 7,
    },
]

DECEMBER = """session-recall stats · December 2026 (1–31 Dec)

Recall
  items recalled  5 from 3 sessions (~3.5K tokens)
  Haiku           2 calls · 6.4K in · 6.7K out · $0.42

Indexing
  sessions        2 (1K messages)
  Haiku           3 calls · 3M in · 1.5K out · $3.75
  failed/retried  1 / 1

Total Haiku $4.17 at API prices; on a subscription it counts against your plan quota.
"""
