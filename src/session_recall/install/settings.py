"""The user settings the plugin changes: the retention period and, for an `npx skills add` install, the hooks (design section 8, Setup)."""

import json
import os
import re
from pathlib import Path

from ..core.paths import settings_path

RETENTION_DAYS = 9999
HOOK_MARKER = "# session-recall"
ROOT = Path(__file__).resolve().parents[3]  # the folder holding scripts/ and hooks/


def _read_settings(path):
    """The settings object at `path` ({} when the file is missing), or None when it is not a readable JSON object."""
    try:
        settings = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError):
        return None
    return settings if isinstance(settings, dict) else None


def _write_settings(path, settings):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    mode = path.stat().st_mode & 0o7777 if path.exists() else 0o666  # settings.json may hold tokens in `env`
    handle = os.fdopen(os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, mode), "w", encoding="utf-8")
    with handle:
        os.chmod(str(tmp), mode)  # a leftover temp file keeps its own mode through O_TRUNC
        handle.write(json.dumps(settings, indent=2, ensure_ascii=False) + "\n")
    os.replace(str(tmp), str(path))


def retention(out):
    """Raises `cleanupPeriodDays` in the user settings to at least 9999 and prints the old and new value.

    Returns False, leaving the file alone, when it exists but is not a JSON object.
    """
    path = settings_path().resolve()  # a symlinked settings file stays a symlink
    settings = _read_settings(path)
    if settings is None:
        out(
            "Retention: %s is not a readable JSON object, so cleanupPeriodDays stays as it is. Fix the file and run setup again."
            % path
        )
        return False
    old = settings.get("cleanupPeriodDays")
    number = isinstance(old, (int, float)) and not isinstance(old, bool)
    new = max(old, RETENTION_DAYS) if number else RETENTION_DAYS
    out("Retention: cleanupPeriodDays: %s -> %s in %s" % (old if number else "not set", new, path))
    if not number or new != old:
        settings["cleanupPeriodDays"] = new
        _write_settings(path, settings)
    return True


def _ours(hook):
    return isinstance(hook, dict) and HOOK_MARKER in str(hook.get("command"))


def _without_ours(group):
    """`group` minus our entries; None when that leaves nothing in it."""
    if not (isinstance(group, dict) and isinstance(group.get("hooks"), list)):
        return group
    kept = [h for h in group["hooks"] if not _ours(h)]
    if len(kept) == len(group["hooks"]):
        return group
    return dict(group, hooks=kept) if kept else None


def _quoted(path):
    """`path` as the inside of a double-quoted shell string."""
    return re.sub(r'([\\"$`])', r"\\\1", path)


def _wanted():
    return json.loads((ROOT / "hooks" / "hooks.json").read_text(encoding="utf-8"))["hooks"]


def hooks(out):
    """Writes the plugin's hooks into the `hooks` block of the user settings for an `npx skills add` install.

    Its entries carry the `session-recall` marker, so a rerun replaces them and leaves every other entry and key alone.
    Returns False, leaving the file alone, when the settings are not a readable JSON object with a `hooks` object.
    """
    path = settings_path().resolve()
    if os.environ.get("CLAUDE_PLUGIN_ROOT"):
        out("Hooks: the plugin install registers them, so none are written to %s." % path)
        return True
    settings = _read_settings(path)
    block = settings.get("hooks", {}) if settings is not None else None
    if not isinstance(block, dict) or not all(isinstance(block.get(e, []), list) for e in _wanted()):
        out("Hooks: %s is not a readable JSON object with a hooks object. Fix the file and run setup again." % path)
        return False
    before = json.dumps(settings, sort_keys=True)
    for event, groups in list(block.items()):  # drop the entries of an earlier run
        if isinstance(groups, list):
            kept = [g for g in (_without_ours(g) for g in groups) if g is not None]
            if kept or not groups:
                block[event] = kept
            else:
                del block[event]
    root = _quoted(ROOT.as_posix())
    for event, groups in _wanted().items():
        for group in groups:
            for hook in group["hooks"]:
                hook["command"] = hook["command"].replace('"${CLAUDE_PLUGIN_ROOT}"', '"%s"' % root) + " " + HOOK_MARKER
                out("Hooks: adding %s: %s" % (event, hook["command"]))
            block.setdefault(event, []).append(group)
    settings["hooks"] = block
    if json.dumps(settings, sort_keys=True) != before:
        _write_settings(path, settings)
    return True
