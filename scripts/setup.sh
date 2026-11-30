#!/usr/bin/env bash
# /session-recall setup: finds Python 3.9, builds the venv, then hands over to session_recall.setup.
here=$(cd "${BASH_SOURCE[0]%/*}" 2>/dev/null && pwd) || exit 1
. "$here/common.sh"
. "$here/find_python.sh"

# SESSION_RECALL_SETUP_STATUS: the short file the Monitor watches (design section 8, Setup); the full text stays in the log.
status=${SESSION_RECALL_SETUP_STATUS:-}
[ -n "$status" ] && echo "Step 1/5: build Python 3.9 venv" >"$status"
trap 'rc=$?; [ "$rc" -ne 0 ] && [ -n "$status" ] && ! grep -q "^Setup " "$status" && echo "Setup stopped. See the full log for the reason." >>"$status"' EXIT

echo "Step 1/5: build Python 3.9 venv"
if ! sr_find_python; then
  echo "Python 3.9 not found. Candidates tried:"
  sr_print_tried all
  echo "Fix for this system:"
  case $(sr_system) in
    darwin)
      if ! xcode-select -p >/dev/null 2>&1; then
        echo "  Run: xcode-select --install   (without the Command Line Tools, /usr/bin/python3 is only a stub that opens an install dialog)"
      else
        echo "  Install Python 3.9 with the Command Line Tools (xcode-select --install) or from python.org."
      fi ;;
    linux) echo "  Install Python 3.9 from the distribution (for example python3.9 and python3.9-venv), or with pyenv or uv." ;;
    windows) echo "  Install Python 3.9.13 from python.org." ;;
    *) echo "  Install Python 3.9." ;;
  esac
  echo "  Or point setup at an interpreter: SESSION_RECALL_PYTHON=/path/to/python3.9"
  echo "Setup stopped; every hook stays a no-op."
  exit 1
fi
sr_print_tried found
echo "Using ${SR_PY[*]}"

mkdir -p "$DATA" || exit 1
requirements=${SESSION_RECALL_REQUIREMENTS:-$here/../requirements.txt}
vpy=$(venv_python) || vpy=
if [ -n "$vpy" ] && sr_probe "$vpy"; then
  echo "venv: $DATA/venv already built"
else
  echo "venv: building $DATA/venv"
  "${SR_PY[@]}" -m venv --clear "$DATA/venv" || { echo "venv: python -m venv failed"; exit 1; }
  vpy=$(venv_python) || { echo "venv: no python in $DATA/venv"; exit 1; }
fi
echo "pip: installing $requirements (binary wheels only)"
(cd "$here/../src" && "$vpy" -E -s -m session_recall.deps "$requirements" "$DATA/pip.log") \
  || { tail -20 "$DATA/pip.log"; echo "pip failed; see $DATA/pip.log"; exit 1; }
echo "Installed packages:"
"$vpy" -E -s -m pip list --disable-pip-version-check --format=freeze | sed 's/^/  /'

cd "$here/../src" && exec "$vpy" -E -s -m session_recall.setup
