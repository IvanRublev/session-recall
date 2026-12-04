"""Cross-platform smoke test (ticket 17), run by .github/workflows/smoke.yml on macOS, Linux and Windows (Git Bash).

Usage: python tests/smoke_ci.py python|setup|search|hooks|fallbacks, in that order (`fallbacks` also runs alone).
The script calls the wrappers and skill commands the way Claude Code does, with the stdin JSON and the environment it
passes; the leg from Claude Code to the hook command is not tested. Haiku goes to the fake `claude` of tests/_support/fake_claude.py,
installed as a console script so that it is an executable on every system. Stdlib only: it runs on the runner's Python (3.9 or newer).
"""

import json
import os
import re
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timedelta
from pathlib import Path

for stream in (sys.stdout, sys.stderr):  # setup prints the progress bar; a Windows pipe defaults to cp1252
    stream.reconfigure(encoding="utf-8", errors="replace")

REPO = Path(__file__).resolve().parent.parent
EXAMPLES = REPO / "tests" / "_fixtures" / "smoke"
TEMP = Path(os.environ.get("RUNNER_TEMP") or tempfile.gettempdir())
ROOT = Path(os.environ.get("SMOKE_DIR") or TEMP / "session-recall-smoke")
CACHE = Path(os.environ.get("SMOKE_MODEL_CACHE") or TEMP / "model-cache")
DATA, CONFIG, BIN, STATE, HAIKU = (ROOT / n for n in ("data", "claude", "bin", "fake-state", "haiku"))

QUESTION = "why do slow scenarios show up as ERROR in the claudezero test runner?"  # design section 7
SECTION_7 = {  # session id: (line of the node's typed prompt, JSONL range of the pointer)
    "11111111-1111-4111-8111-111111111111": (1, "L1-3"),
    "22222222-2222-4222-8222-222222222222": (1, "L1-3"),
}
CURRENT = "smoke-current-session"


def posix(path):
    return Path(path).as_posix()


def check(ok, what, detail=""):
    print(("ok   " if ok else "FAIL ") + what, flush=True)
    if not ok:
        print(detail, flush=True)
        sys.exit(1)


def wait_for(what, condition, seconds=90, fatal=True):
    deadline = time.time() + seconds
    while time.time() < deadline:
        value = condition()
        if value:
            return value
        time.sleep(0.2)
    if fatal:
        check(False, "within %d s: %s" % (seconds, what))


def bash_exe():
    """Git Bash on Windows: a bare `bash` would find the WSL launcher in System32 first."""
    if os.name == "nt":
        for root in (os.environ.get("ProgramFiles"), os.environ.get("ProgramW6432")):
            if root and (Path(root) / "Git" / "bin" / "bash.exe").exists():
                return str(Path(root) / "Git" / "bin" / "bash.exe")
    return shutil.which("bash") or "bash"


def env(**extra):
    base = {k: v for k, v in os.environ.items() if not k.startswith(("CLAUDE", "SESSION_RECALL"))}
    base.update(
        SESSION_RECALL_DATA=posix(DATA),
        CLAUDE_CONFIG_DIR=posix(CONFIG),
        CLAUDE_CODE_ENTRYPOINT="cli",
        CLAUDE_PLUGIN_ROOT=posix(REPO),
        FAKE_CLAUDE_SCRIPT=posix(REPO / "tests" / "_support" / "fake_claude.py"),
        FAKE_CLAUDE_STATE=posix(STATE),
        PATH=os.pathsep.join([str(BIN), base.get("PATH", "")]),
    )
    base.update(extra)
    return base


def run(cmd, stdin=None, timeout=300, **extra):
    return subprocess.run(
        cmd, input=stdin, capture_output=True, encoding="utf-8", errors="replace", env=env(**extra), timeout=timeout
    )


def shown(done):
    return "exit %d\nstdout:\n%s\nstderr:\n%s" % (done.returncode, done.stdout, done.stderr)


def skill(*args, **extra):
    return run([bash_exe(), posix(REPO / "scripts" / "skill.sh"), *args], **extra)


def hook_commands():
    """{event: [command, ...]} from hooks/hooks.json."""
    hooks = json.loads((REPO / "hooks" / "hooks.json").read_text(encoding="utf-8"))["hooks"]
    return {event: [h["command"] for group in groups for h in group["hooks"]] for event, groups in hooks.items()}


def hook(event, payload, nth=0, **extra):
    """Runs the hook command of hooks.json as Claude Code does: through bash, the payload on stdin."""
    body = dict({"hook_event_name": event, "session_id": CURRENT}, **payload)
    return run([bash_exe(), "-c", hook_commands()[event][nth]], stdin=json.dumps(body), **extra)


def venv_python():
    for name in ("bin/python", "Scripts/python.exe"):
        if (DATA / "venv" / name).exists():
            return str(DATA / "venv" / name)
    return None


def ask(op="version"):
    """The daemon's reply to `op`, or None when no daemon answers."""
    python = venv_python()
    if python is None:
        return None
    done = run(
        [
            python,
            "-E",
            "-s",
            "-c",
            "import sys; sys.path.insert(0, %r)\nimport json\nfrom session_recall.runtime import ipc\n"
            "print(json.dumps(ipc.call(%r)))" % (str(REPO / "src"), op),
        ]
    )
    return json.loads(done.stdout) if done.returncode == 0 and done.stdout.strip() else None


def stop_daemon():
    if ask() is not None:
        ask("exit")
    wait_for("the daemon is gone", lambda: ask() is None)


def project_folder(sid):
    """The folder under `projects` that Claude Code gives the session: its `cwd` with every non-alphanumeric as `-`."""
    for line in (EXAMPLES / (sid + ".jsonl")).read_text(encoding="utf-8").splitlines():
        cwd = json.loads(line).get("cwd")
        if cwd:
            return re.sub(r"[^A-Za-z0-9]", "-", cwd)
    raise SystemExit("no cwd in " + sid)


# ---- phase python: the Python search of scripts/find_python.sh


def sr(script):
    """Runs `script` in bash after sourcing find_python.sh, with the repository folder in $REPO_DIR."""
    return run([bash_exe(), "-c", '. "$REPO_DIR/scripts/find_python.sh"\n' + script], REPO_DIR=posix(REPO))


def check_timezone():
    summer, winter = (datetime(2026, m, 15, 12).astimezone().utcoffset() for m in (7, 1))
    check(
        (summer, winter) == (timedelta(hours=2), timedelta(hours=1)),
        "the timezone is Europe/Berlin",
        "UTC offsets in July and January: %s, %s" % (summer, winter),
    )


def phase_python():
    """Scenarios of the Python search (find_python.sh), run on the real runner Python.
    - The runner's timezone is Europe/Berlin. Catches: mirror comparisons failing later with an hour's offset. How: UTC offsets of a July and a January date.
    - The search finds a Python 3.9 or newer; on Windows the setup-python entry of RUNNER_TOOL_CACHE is among the candidates (the freshest may be another, such as the `py` launcher's). Catches: an image whose Python the probe or the trust check rejects, so setup could never start. How: source the script, run sr_find_python, read the probe's version.
    - A path with a `..` component is rejected. Catches: a candidate that escapes the trusted folders. How: the found interpreter, spelled through `<dir>/../<dir>/`.
    - A python3 in a group-writable folder is rejected, the same file in a closed folder is not (POSIX). Catches: running a planted interpreter. How: a wrapper script in a temp folder, chmod 775 then 755.
    - SESSION_RECALL_PYTHON naming a failing interpreter is ignored. Catches: a bad override blocking setup. How: an override that exits 1; the ignoring line is printed and the normal search result is returned.
    """
    check_timezone()
    found = sr(
        "sr_find_python || { sr_print_tried all; exit 1; }\n"
        'printf "%s\\n" "${SR_PY[0]}"\n'
        'sr_probe "${SR_PY[@]}" && echo "is-$SR_OUTPUT"\n'
        'if [ -n "${RUNNER_TOOL_CACHE:-}" ] && [ "$(sr_system)" = windows ]; then\n'
        '  tc=$(cygpath -u "$RUNNER_TOOL_CACHE")\n'
        '  for i in "${!SR_CANDS[@]}"; do sr_select "$i"\n'
        '    case ${SR_PY[0]} in "$tc"/Python/3.*/x64/python*.exe) echo from-tool-cache ;; esac\n'
        "  done\n"
        "fi"
    )
    versions = [line[3:] for line in found.stdout.splitlines() if re.fullmatch(r"is-3\.\d+", line)]
    check(
        found.returncode == 0 and versions and int(versions[0].split(".")[1]) >= 9,
        "the search finds Python 3.9 or newer",
        shown(found),
    )
    interpreter = found.stdout.splitlines()[0]
    if os.name == "nt" and os.environ.get("RUNNER_TOOL_CACHE"):
        check(
            "from-tool-cache" in found.stdout.splitlines(),
            "on Windows the RUNNER_TOOL_CACHE entry is among the candidates",
            shown(found),
        )
    print("     found " + interpreter)

    rejected = sr(
        'p=%s\nd=${p%%/*}\nsr_check "$d/../${d##*/}/${p##*/}"; echo "rc=$? reason=$SR_REASON"'
        % shlex.quote(interpreter)
    )
    check(
        "rc=1 reason=path has a .. component" in rejected.stdout,
        "a candidate path containing .. is rejected",
        shown(rejected),
    )

    if os.name != "nt":
        planted = sr(
            'd=$(mktemp -d); chmod 775 "$d"\n'
            "printf '#!/bin/sh\\nexec %q \"$@\"\\n' "
            + shlex.quote(interpreter)
            + ' > "$d/python3"; chmod 755 "$d/python3"\n'
            'sr_check "$d/python3"; echo "group-writable rc=$? reason=$SR_REASON"\n'
            'chmod 755 "$d"; sr_check "$d/python3"; echo "closed rc=$?"; rm -rf "$d"'
        )
        check(
            "group-writable rc=1 reason=not in a trusted location" in planted.stdout
            and "closed rc=0" in planted.stdout,
            "a planted python3 in a group-writable folder is rejected, the same file in a closed folder is not",
            shown(planted),
        )

    other = sr(
        'd=$(mktemp -d); printf "#!/bin/sh\\nexit 1\\n" > "$d/python-other"; chmod 755 "$d/python-other"\n'
        'SESSION_RECALL_PYTHON="$d/python-other" sr_find_python\n'
        'echo "found=${SR_PY[0]}"; rm -rf "$d"'
    )
    ignoring = re.search(
        r"^SESSION_RECALL_PYTHON=.*python-other is not Python 3\.9 or newer, ignoring it$", other.stdout, re.M
    )
    check(
        ignoring and ("found=" + interpreter) in other.stdout.splitlines(),
        "SESSION_RECALL_PYTHON naming an unusable interpreter is ignored and the search finds a Python",
        shown(other),
    )


# ---- phase setup: the venv, the model, the hooks and the keyword index


def write_replay():
    """The fake `claude` answers each search message from a verdict for the section 7 question that marks both nodes `yes`."""
    HAIKU.mkdir(parents=True)
    row = {
        "query": QUESTION,
        "needs_past": [True, True],
        "session_verdicts": {sid: "yes" for sid in SECTION_7},
        "node_verdicts": {sid: {str(line): "yes"} for sid, (line, _) in SECTION_7.items()},
    }
    (HAIKU / "judgements.json").write_text(json.dumps({"1": row}), encoding="utf-8")
    shutil.copy(str(EXAMPLES / "summaries.json"), str(HAIKU / "summaries.json"))
    (STATE / "replay.json").write_text(
        json.dumps({"tests": str(REPO / "tests" / "_support"), "data": str(DATA), "haiku": str(HAIKU)})
    )


def install_fake_claude():
    """`claude` as a console script of a throwaway venv, copied into BIN: a real executable on Windows too."""
    source = ROOT / "stub-src"
    source.mkdir()
    (source / "claude_stub.py").write_text(
        "import os\nimport runpy\n\n\n"
        "def main():\n    runpy.run_path(os.environ['FAKE_CLAUDE_SCRIPT'], run_name='__main__')\n"
    )
    (source / "setup.py").write_text(
        "from setuptools import setup\n"
        "setup(name='claude-stub', version='0', py_modules=['claude_stub'],\n"
        "      entry_points={'console_scripts': ['claude=claude_stub:main']})\n"
    )
    venv = ROOT / "stub-venv"
    subprocess.run([sys.executable, "-m", "venv", str(venv)], check=True)
    folder, name = ("Scripts", "claude.exe") if os.name == "nt" else ("bin", "claude")
    pip = [str(venv / folder / ("python.exe" if os.name == "nt" else "python")), "-m", "pip"]
    subprocess.run(pip + ["install", "-q", "--disable-pip-version-check", str(source)], check=True)
    BIN.mkdir()
    shutil.copy(str(venv / folder / name), str(BIN / name))


def phase_setup():
    """Scenario: a first install on an empty data folder, through the real /session-recall setup (skill.sh).
    - Setup exits 0 and prints "Setup finished". Catches: any step failing on this OS (venv, pip wheels, model download, hooks, daemon, index). How: run it with the fake `claude` first on PATH.
    - Every fixture session is indexed by keywords, none skipped. Catches: JSONL discovery or parsing breaking, for example Windows paths or encodings. How: the counts line equals (3 indexed, 0, 0).
    - The built mirrors equal the committed ones byte for byte. Catches: line-ending or timezone differences between systems. How: compare bytes of mirror.md with tests/_fixtures/smoke/<sid>.md.
    """
    shutil.rmtree(str(ROOT), ignore_errors=True)
    for folder in (DATA, CONFIG / "projects", STATE):
        folder.mkdir(parents=True)
    sessions = sorted(EXAMPLES.glob("*.jsonl"))
    for path in sessions:
        folder = CONFIG / "projects" / project_folder(path.stem)
        folder.mkdir(exist_ok=True)
        shutil.copy(str(path), str(folder / path.name))
    install_fake_claude()
    write_replay()
    if CACHE.exists() and any(CACHE.iterdir()):
        shutil.copytree(str(CACHE), str(DATA / "models"), symlinks=True)
        print("     model: restored from the cache")

    done = skill("setup", timeout=1800)
    print(done.stdout[-3000:], flush=True)
    check(done.returncode == 0 and "Setup finished" in done.stdout, "setup completes", shown(done))
    counts = re.search(r"(\d+) indexed, (\d+) already indexed, (\d+) skipped", done.stdout)
    check(
        counts and tuple(map(int, counts.groups())) == (len(sessions), 0, 0),
        "setup indexes the %d fixture sessions by keywords" % len(sessions),
        shown(done),
    )
    if not (CACHE.exists() and any(CACHE.iterdir())):
        shutil.rmtree(str(CACHE), ignore_errors=True)
        shutil.copytree(str(DATA / "models"), str(CACHE), symlinks=True)

    for sid in SECTION_7:
        built = (DATA / "sessions" / sid / "mirror.md").read_bytes()
        check(
            built == (EXAMPLES / (sid + ".md")).read_bytes(),
            "the mirror of %s equals the committed one byte for byte" % sid,
        )


# ---- phase search: explicit search


def pointers(text):
    """{session id: JSONL range} of the `jsonl:` lines of an output."""
    return {
        m.group(1): m.group(2)
        for m in re.finditer(r"^\s+jsonl: .*?([0-9a-f-]{36})\.jsonl \((L\d+-\d+)\)\s*$", text, re.M)
    }


def phase_search():
    """Scenario: an explicit search after setup, with Haiku answered by the fake `claude`.
    - It exits 0 and points to both fixture sessions with the JSONL ranges of design section 7. Catches: the vector, keyword and judge steps failing on this OS. How: parse the `jsonl:` lines of the output.
    - Compact and prune run right after a search. Catches: Windows refusing to replace a vector segment that a finished search still has mapped. How: call vectors.compact and vectors.prune in the venv.
    """
    done = skill(QUESTION, CLAUDE_CODE_SESSION_ID="not-a-fixture")
    check(done.returncode == 0, "explicit search exits 0", shown(done))
    found = pointers(done.stdout)
    want = {sid: lines for sid, (_, lines) in SECTION_7.items()}
    check(
        {sid: found.get(sid) for sid in want} == want,
        "explicit search points to both sessions with the JSONL ranges of design section 7",
        shown(done),
    )
    python = venv_python()
    if python is not None:  # no map of a segment stays open after a search, so Windows can replace the files
        done = run(
            [
                python,
                "-E",
                "-s",
                "-c",
                "import sys; sys.path.insert(0, %r)\nimport json\nfrom session_recall.vector import vectors\n"
                "from session_recall.core.paths import data_dir\nroot = data_dir()\nvectors.compact(root, 64)\n"
                "vectors.prune(root, {int(i) for i in json.loads((root / 'sessions.json').read_text())})"
                % str(REPO / "src"),
            ]
        )
        check(done.returncode == 0, "compact and prune run right after a search", shown(done))


# ---- phase hooks: the daemon, the interactive delivery and stats


def start_daemon():
    """Runs the SessionStart wrapper until a daemon answers: one that is still shutting down can hold the lock for a moment."""
    for _ in range(6):
        started = hook("SessionStart", {"source": "startup"})
        check((started.returncode, started.stdout) == (0, ""), "SessionStart prints nothing", shown(started))
        reply = wait_for("a daemon answers", ask, seconds=10, fatal=False)
        if reply:
            return reply
    check(False, "SessionStart starts the daemon")


def phase_hooks():
    """Scenario: hooks as Claude Code runs them (bash wrapper, JSON on stdin), against a real daemon.
    - SessionStart starts one daemon and writes its pid. Catches: no daemon, or a pid file that is wrong. How: ask the daemon for its pid and compare with daemon.pid.
    - A second SessionStart starts no second daemon. Catches: two daemons on one data folder. How: wait 3 s, the pid must be the same.
    - After a SIGKILL the next SessionStart starts a new daemon. Catches: a stale lock or pid file blocking the restart. How: kill, wait until no answer, run the hook, the pid must differ.
    - UserPromptSubmit returns at once with no output. Catches: the hook blocking the prompt. How: time it under 15 s; the pending file then appears through the fake claude.
    - PreToolUse delivers the result once. Catches: no delivery, or a second delivery of the same result. How: the first call prints additionalContext, the file moves to delivered/, the second call prints nothing.
    - Stats prints the Recall and Indexing blocks. Catches: a crash in the stats command. How: run `stats` and read the headings.
    """
    stop_daemon()
    first = start_daemon()
    print("     SessionStart started the daemon, pid %d" % first["pid"])
    check((DATA / "daemon.pid").read_text().strip() == str(first["pid"]), "daemon.pid holds the pid of the daemon")

    hook("SessionStart", {"source": "resume"})
    time.sleep(3)  # nothing may happen for a moment: a second daemon would show as another pid
    same = ask()
    check(
        same and same["pid"] == first["pid"] and (DATA / "daemon.pid").read_text().strip() == str(first["pid"]),
        "a second SessionStart gives no second daemon",
        "first %s, now %s" % (first, same),
    )

    os.kill(first["pid"], getattr(signal, "SIGKILL", signal.SIGTERM))
    wait_for("the killed daemon is gone", lambda: ask() is None)
    second = start_daemon()
    check(second["pid"] != first["pid"], "a hook after the kill starts a new daemon")

    began = time.time()
    prompted = hook("UserPromptSubmit", {"prompt": QUESTION, "prompt_id": "smoke-1"})
    check(
        prompted.returncode == 0 and prompted.stdout == "" and time.time() - began < 15,
        "UserPromptSubmit returns at once with no output",
        shown(prompted),
    )
    pending = DATA / "pending" / (CURRENT + ".json")
    wait_for("the daemon writes the pending file through the fake claude", pending.exists, seconds=180)

    pre = {"tool_name": "Bash", "tool_input": {"command": "ls"}}
    delivered = hook("PreToolUse", pre)
    context = (
        json.loads(delivered.stdout)["hookSpecificOutput"]["additionalContext"] if delivered.stdout.strip() else ""
    )
    check(
        delivered.returncode == 0 and context.startswith("session-recall:"),
        "PreToolUse delivers the result",
        shown(delivered),
    )
    check(
        not pending.exists() and len(list((DATA / "delivered").glob("*.json"))) == 1,
        "the delivered result moved into delivered/",
    )
    again = hook("PreToolUse", pre)
    check((again.returncode, again.stdout) == (0, ""), "a second PreToolUse delivers nothing", shown(again))

    stats = skill("stats")
    lines = stats.stdout.splitlines()
    check(
        stats.returncode == 0 and "Recall" in lines and "Indexing" in lines,
        "stats prints the recall and indexing blocks",
        shown(stats),
    )


# ---- phase fallbacks: a missing venv and a removed plugin version folder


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


PHASES = {
    "python": phase_python,
    "setup": phase_setup,
    "search": phase_search,
    "hooks": phase_hooks,
    "fallbacks": phase_fallbacks,
}

if __name__ == "__main__":
    if len(sys.argv) != 2 or sys.argv[1] not in PHASES:
        sys.exit(__doc__)
    PHASES[sys.argv[1]]()
