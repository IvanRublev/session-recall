"""Plugin config values: defaults, replaced by the keys of `config.json` in the data folder."""

import json

from .paths import data_dir

DEFAULTS = {
    "decay_half_life_days": 90,
    "decay_floor": 0.68,
    "daemon_idle_minutes": 5,
    "sweep_minutes": 5,
    "max_segments": 64,
    "segment_rows": 32768,
    "haiku_timeout_s": 120,
    "haiku_retry_minutes": 5,
    "summary_wait_minutes": 3,
    "summary_split_tokens": 100000,
    "explicit_candidates": 30,
    "explicit_max_tokens": 100000,
    "explicit_timeout_s": 570,
    "interactive_candidates": 3,
    "interactive_threshold": 0.59,
}


def get(name):
    try:
        user = json.loads((data_dir() / "config.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        user = {}
    return user.get(name, DEFAULTS[name]) if isinstance(user, dict) else DEFAULTS[name]
