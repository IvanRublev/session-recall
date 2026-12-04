"""Phase search: explicit search."""

import re

from _smoke.context import QUESTION, REPO, SECTION_7, check, run, shown, skill, venv_python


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
