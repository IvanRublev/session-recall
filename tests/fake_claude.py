#!/usr/bin/env python3
"""Fake `claude -p`: records args, stdin and the Claude Code session variables, answers from canned rules,
can replay recorded judgements, can hit a usage limit, an expired login, a hang or malformed output."""

import json
import os
import sys
import time
from pathlib import Path

state = Path(os.environ.get("FAKE_CLAUDE_STATE") or Path(__file__).resolve().parent.parent / "state")
args = sys.argv[1:]
streaming = "stream-json" in args
stdin = None if streaming else sys.stdin.read()


def log_call(text):
    """One record per call; a stream-json process logs one per stdin line, with its `pid`."""
    with open(state / "calls.jsonl", "a") as f:
        record = {
            "args": args,
            "stdin": text,
            "env": {k: os.environ[k] for k in ("CLAUDECODE", "CLAUDE_CODE_SESSION_ID") if k in os.environ},
        }
        f.write(json.dumps(dict(record, pid=os.getpid()) if streaming else record) + "\n")


def replay(spec, text):
    """The recorded Haiku judgement or summary for the call (`FakeClaude.replay`); an error result when none matches."""
    sys.path.insert(0, spec["tests"])
    import haiku_replay

    try:
        found = haiku_replay.answer(spec["data"], spec["haiku"], args, text)
    except haiku_replay.NoReplay as error:
        return {"type": "result", "is_error": True, "result": "fake claude: " + str(error)}
    return {
        "type": "result",
        "is_error": False,
        "structured_output": found,
        "usage": {
            "input_tokens": 0,
            "output_tokens": 0,
            "cache_creation_input_tokens": 0,
            "cache_read_input_tokens": 0,
        },
        "total_cost_usd": 0,
    }


def answer(text):
    replaying = state / "replay.json"
    if replaying.exists():
        return replay(json.loads(replaying.read_text()), text)
    rules_file = state / "rules.json"
    rules = json.loads(rules_file.read_text()) if rules_file.exists() else []
    haystack = " ".join(args) + "\n" + text
    for rule in rules:
        if rule["match"] in haystack:
            return {
                "type": "result",
                "is_error": False,
                "structured_output": rule["structured_output"],
                "usage": rule.get("usage")
                or {
                    "input_tokens": 0,
                    "output_tokens": 0,
                    "cache_creation_input_tokens": 0,
                    "cache_read_input_tokens": 0,
                },
                "total_cost_usd": rule.get("total_cost_usd", 0),
            }
    return {"type": "result", "is_error": True, "result": "fake claude: no canned rule matches"}


if not streaming:
    log_call(stdin)
elif (state / "usage_limit").exists() or (state / "fail.json").exists():
    log_call("")  # a stream that fails at start has no message line to log
limit = state / "usage_limit"
if limit.exists():
    print("Claude AI usage limit reached|" + limit.read_text().strip())
    sys.exit(1)

fail = state / "fail.json"
if fail.exists():
    spec = json.loads(fail.read_text())
    if spec["times"] is None or spec["times"] > 0:
        if spec["times"] is not None:
            fail.write_text(json.dumps(dict(spec, times=spec["times"] - 1)))
        if spec["mode"] == "login":
            print(
                json.dumps(
                    {
                        "type": "result",
                        "is_error": True,
                        "result": "Invalid API key \u00b7 Please run /login",
                        "usage": spec.get("usage", {}),
                        "total_cost_usd": spec.get("total_cost_usd", 0),
                    }
                )
            )
            sys.exit(1)
        if spec["mode"] == "hang":
            if spec.get("usage"):  # a call killed mid-way has reported some tokens already
                print(json.dumps({"type": "assistant", "message": {"usage": spec["usage"]}}), flush=True)
            time.sleep(60)
        if spec["mode"] == "malformed":
            print("this is not json")
            sys.exit(0)

if streaming:
    for line in sys.stdin:  # one answer per line as it arrives: the caller waits for each before sending the next
        if line.strip():
            log_call(line)
            print(json.dumps(answer(line)), flush=True)
else:
    print(json.dumps(answer(stdin)))
