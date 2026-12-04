"""Phase python: the Python search of scripts/find_python.sh."""

import os
import re
import shlex
from datetime import datetime, timedelta

from _smoke.context import REPO, bash_exe, check, posix, run, shown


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
