"""The test-side control of the fake `claude`: canned replies, failures, and the record of its calls."""

import json
import shutil
import stat
from pathlib import Path


class FakeClaude:
    """A `claude` stub: canned structured output per rule, records args and stdin."""

    def __init__(self, folder):
        self.bin = Path(folder) / "bin"
        self.state = Path(folder) / "state"
        self.bin.mkdir(parents=True)
        self.state.mkdir()
        script = self.bin / "claude"
        shutil.copy(Path(__file__).with_name("fake_claude.py"), script)
        script.chmod(script.stat().st_mode | stat.S_IXUSR)
        self.rules = []

    def can(self, structured_output, match="", usage=None, cost=0):
        """Reply with `structured_output` when `match` occurs in the call's args or stdin, with the envelope's
        `usage` (the four token counts) and `total_cost_usd`."""
        self.rules.append(
            {"match": match, "structured_output": structured_output, "usage": usage, "total_cost_usd": cost}
        )
        (self.state / "rules.json").write_text(json.dumps(self.rules))

    def replay(self, data, haiku):
        """Answer every call from the Haiku recordings in the folder `haiku`, mapping the ids of the plugin's messages
        back to the sessions and nodes indexed in the data folder `data` (tests/_support/haiku_replay.py)."""
        (self.state / "replay.json").write_text(
            json.dumps({"tests": str(Path(__file__).parent), "data": str(data), "haiku": str(haiku)})
        )

    def usage_limit(self, reset_epoch):
        (self.state / "usage_limit").write_text(str(reset_epoch))

    def fail(self, mode, times=None, usage=None, cost=0):
        """The next `times` calls (all when None) end as `mode`: `login` (expired login), `hang` or `malformed`.
        A `login` envelope carries `usage` and `cost`; a `hang` reports `usage` before it hangs."""
        (self.state / "fail.json").write_text(
            json.dumps({"mode": mode, "times": times, "usage": usage, "total_cost_usd": cost})
        )

    def recover(self):
        (self.state / "fail.json").unlink(missing_ok=True)

    def calls(self):
        log = self.state / "calls.jsonl"
        return [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []
