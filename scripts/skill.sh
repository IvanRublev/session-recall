#!/usr/bin/env bash
# Entry point of the /session-recall skill.
here=$(cd "${BASH_SOURCE[0]%/*}" 2>/dev/null && pwd) || exit 0
. "$here/common.sh"

if [ "${1:-}" = - ]; then  # the arguments arrive on stdin, so the agent's shell never parses them
  IFS= read -r line
  set -f
  set -- $line
  set +f
fi

if [ "${1:-}" = setup ]; then
  shift
  exec bash "$here/setup.sh" "$@"
fi

if ! set_up; then
  echo "$NOTICE"
  exit 0
fi
py=$(venv_python) || { echo "session-recall: the venv is missing. Run /session-recall setup."; exit 0; }
cd "$here/../src" && exec "$py" -E -s -m session_recall.cli "$@"
