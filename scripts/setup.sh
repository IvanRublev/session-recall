#!/usr/bin/env bash
# /session-recall setup: finds the freshest Python from 3.9 on, builds the venv, then hands over to session_recall.install.setup.
here=$(cd "${BASH_SOURCE[0]%/*}" 2>/dev/null && pwd) || exit 1
. "$here/common.sh"
. "$here/find_python.sh"

# SESSION_RECALL_SETUP_STATUS: the short file the Monitor watches (design section 8, Setup); the full text stays in the log.
status=${SESSION_RECALL_SETUP_STATUS:-}
[ -n "$status" ] && echo "Step 1/5: build Python venv" >"$status"
trap 'rc=$?; [ "$rc" -ne 0 ] && [ -n "$status" ] && ! grep -q "^Setup " "$status" && echo "Setup stopped. See the full log for the reason." >>"$status"' EXIT

echo "Step 1/5: build Python venv"
if ! sr_find_python; then
  echo "Python 3.9 or newer not found. Candidates tried:"
  sr_print_tried all
  echo "Fix for this system:"
  case $(sr_system) in
    darwin)
      if ! xcode-select -p >/dev/null 2>&1; then
        echo "  Run: xcode-select --install   (without the Command Line Tools, /usr/bin/python3 is only a stub that opens an install dialog)"
      else
        echo "  Install Python 3.9 or newer with the Command Line Tools (xcode-select --install) or from python.org."
      fi ;;
    linux) echo "  Install Python 3.9 or newer from the distribution (for example python3 and python3-venv), or with pyenv or uv." ;;
    windows) echo "  Install Python 3.9 or newer from python.org." ;;
    *) echo "  Install Python 3.9 or newer." ;;
  esac
  echo "  Or point setup at an interpreter: SESSION_RECALL_PYTHON=/path/to/python3"
  echo "Setup stopped; every hook stays a no-op."
  exit 1
fi
sr_print_tried found
echo "Using Python $SR_VERSION: ${SR_PY[*]}"

mkdir -p "$DATA" || exit 1
requirements=${SESSION_RECALL_REQUIREMENTS:-$here/../requirements.txt}

pip_install() {
  echo "pip: installing $requirements (binary wheels only)"
  (cd "$here/../src" && "$vpy" -E -s -m session_recall.install.deps "$requirements" "$DATA/pip.log")
}

# One line naming why pip failed on Python $1: a missing wheel when pip says so, else pip's own failure.
pip_cause() {
  local pkg arch
  pkg=$(sed -n 's/.*No matching distribution found for \([A-Za-z0-9_.-]*\).*/\1/p' "$DATA/pip.log" | head -n 1)
  [ -n "$pkg" ] || { echo "pip failed on Python $1."; return; }
  arch=$(uname -m 2>/dev/null)
  case $(sr_system) in
    darwin) case $arch in x86_64) arch="Intel macOS" ;; *) arch="Apple Silicon macOS" ;; esac ;;
    linux) arch="Linux $arch" ;;
    windows) arch=Windows ;;
    *) arch="this system" ;;
  esac
  echo "Python $1 has no $pkg wheel for $arch."
}

# What to do when no Python installs: the freshest one's cause, then the way out.
pip_hint() {
  local older="Python 3.$(( ${1#*.} - 1 )) or older"
  case $(sr_system) in
    darwin) echo "Install the Command Line Tools (\`xcode-select --install\`) or $older." ;;
    *) echo "Install $older." ;;
  esac
}

vpy=$(venv_python) || vpy=
installed=
if [ -n "$vpy" ] && sr_probe "$vpy"; then
  echo "venv: $DATA/venv already built"
  pip_install && installed=1
fi
tried=0 freshest= first_cause=
while [ -z "$installed" ] && [ "$tried" -lt "${#SR_CANDS[@]}" ]; do
  sr_select "$tried"
  [ "$tried" -gt 0 ] && echo "Trying Python $SR_VERSION: ${SR_PY[*]}"
  tried=$((tried + 1))
  echo "venv: building $DATA/venv"
  "${SR_PY[@]}" -m venv --clear "$DATA/venv" || { echo "venv: python -m venv failed"; exit 1; }
  vpy=$(venv_python) || { echo "venv: no python in $DATA/venv"; exit 1; }
  if pip_install; then installed=1; else
    tail -20 "$DATA/pip.log"
    cause=$(pip_cause "$SR_VERSION")
    echo "$cause"
    [ -n "$freshest" ] || { freshest=$SR_VERSION; first_cause=$cause; }
  fi
done
if [ -z "$installed" ]; then
  case $first_cause in *" wheel for "*) echo "$first_cause $(pip_hint "$freshest")" ;; esac
  echo "pip failed on every Python found; see $DATA/pip.log"
  exit 1
fi
echo "Installed packages:"
"$vpy" -E -s -m pip list --disable-pip-version-check --format=freeze | sed 's/^/  /'

cd "$here/../src" && exec "$vpy" -E -s -m session_recall.install.setup
