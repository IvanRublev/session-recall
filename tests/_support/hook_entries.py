"""The hooks setup writes into settings.json: the marker that tells them from the user's own, and a reader of them."""

import json

from harness import REPO

MARKER = "# session-recall"
PLUGIN_ROOT = '"${CLAUDE_PLUGIN_ROOT}"'


def plugin_hooks():
    return json.loads((REPO / "hooks" / "hooks.json").read_text())["hooks"]


def entries(settings):
    """[(event, hook)] of the `hooks` block, in file order."""
    return [
        (event, hook)
        for event, groups in settings.get("hooks", {}).items()
        for group in groups
        for hook in group["hooks"]
    ]
