"""Cross-platform smoke test (ticket 17), run by .github/workflows/smoke.yml on macOS, Linux and Windows (Git Bash).

Usage: python tests/smoke_ci.py python|setup|search|hooks|fallbacks, in that order (`fallbacks` also runs alone).
The script calls the wrappers and skill commands the way Claude Code does, with the stdin JSON and the environment it
passes; the leg from Claude Code to the hook command is not tested. Haiku goes to the fake `claude` of tests/_support/fake_claude.py,
installed as a console script so that it is an executable on every system. Stdlib only: it runs on the runner's Python (3.9 or newer).
"""

import sys

from _smoke.fallbacks_phase import phase_fallbacks
from _smoke.hooks_phase import phase_hooks
from _smoke.python_phase import phase_python
from _smoke.search_phase import phase_search
from _smoke.setup_phase import phase_setup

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
