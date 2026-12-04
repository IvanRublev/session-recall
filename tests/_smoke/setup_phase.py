"""Phase setup: the venv, the model, the hooks and the keyword index."""

import json
import os
import re
import shutil
import subprocess
import sys

from _smoke.context import (
    BIN,
    CACHE,
    CONFIG,
    DATA,
    EXAMPLES,
    HAIKU,
    QUESTION,
    REPO,
    ROOT,
    SECTION_7,
    STATE,
    check,
    project_folder,
    shown,
    skill,
)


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
