"""Phase fallbacks: a missing venv and a removed plugin version folder."""

import shutil

from _smoke.context import (
    CURRENT,
    DATA,
    QUESTION,
    ROOT,
    check,
    hook,
    hook_commands,
    posix,
    shown,
    stop_daemon,
    wait_for,
)


def phase_fallbacks():
    """Scenarios where the plugin must stay silent or recover; also runs alone.
    - With the venv deleted, every wrapper of every event exits 0 with no output, though a result is pending. Catches: a hook that breaks or prints when setup is gone (it would block or noise up Claude Code). How: stop the daemon, delete the venv, run each hook command of hooks.json.
    - When CLAUDE_PLUGIN_ROOT points at a removed version folder, the wrapper of the highest version runs. Catches: a stale root after a plugin update killing every hook, and "1.2.0" sorting above "1.10.0". How: fake plugins/1.2.0 and 1.10.0 whose hook.sh writes its version to a marker; the root names the missing 1.0.0.
    """
    if (DATA / "venv").exists():
        stop_daemon()
        wait_for(
            "the venv is deleted",
            lambda: shutil.rmtree(str(DATA / "venv"), ignore_errors=True) or not (DATA / "venv").exists(),
        )
        (DATA / "pending").mkdir(exist_ok=True)
        for suffix in (".json", ".running"):
            (DATA / "pending" / (CURRENT + suffix)).write_text("{}")
        for event, commands in hook_commands().items():
            for nth in range(len(commands)):
                done = hook(
                    event,
                    {"prompt": QUESTION, "prompt_id": "smoke-2", "tool_name": "Bash", "tool_input": {"command": "ls"}},
                    nth=nth,
                )
                check(
                    (done.returncode, done.stdout, done.stderr) == (0, "", ""),
                    "with the venv deleted, the %s wrapper (command %d) exits 0 with no output" % (event, nth),
                    shown(done),
                )
    else:
        print("     no set-up data folder: skipping the deleted-venv check")

    plugins = ROOT / "plugins"
    shutil.rmtree(str(plugins), ignore_errors=True)
    for version in ("1.2.0", "1.10.0"):  # 1.0.0, the version of CLAUDE_PLUGIN_ROOT, was removed
        (plugins / version / "scripts").mkdir(parents=True)
        (plugins / version / "scripts" / "hook.sh").write_text('printf %%s "%s" > "$MARKER"\n' % version)
    marker = plugins / "marker"
    done = hook("SessionStart", {}, CLAUDE_PLUGIN_ROOT=posix(plugins / "1.0.0"), MARKER=posix(marker))
    ran = marker.read_text() if marker.exists() else None
    check(
        done.returncode == 0 and ran == "1.10.0",
        "a removed version folder falls back to the wrapper of the highest version",
        "ran %r\n%s" % (ran, shown(done)),
    )
