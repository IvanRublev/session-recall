#!/usr/bin/env bash
# Hook wrapper. Never blocks: always exits 0, writes diagnostics to the plugin log, not stderr.
trap '' PIPE
here=$(cd "${BASH_SOURCE[0]%/*}" 2>/dev/null && pwd) || exit 0
. "$here/common.sh"
event=$1

case ${CLAUDE_CODE_ENTRYPOINT:-} in sdk-*) exit 0 ;; esac

if ! set_up; then
  [ "$event" = session-start ] && echo "$NOTICE" 2>/dev/null
  exit 0
fi

# Indexing off: no event starts Python or the daemon.
[ -f "$DATA/index.off" ] && exit 0

# Interactive recall off: its three events start no Python; indexing (stop-async) and session-start run as before.
case $event in
  user-prompt-submit|pre-tool-use|stop-sync) [ -f "$DATA/interactive.off" ] && exit 0 ;;
esac

input=$(cat)

# Interactive delivery: with no result pending and no search running, no Python starts (design section 5, step 9).
case $event in
  pre-tool-use|stop-sync)
    sid=$(printf '%s' "$input" | grep -o '"session_id" *: *"[A-Za-z0-9_-]*"' | head -1 | sed 's/.*: *"\(.*\)"/\1/')
    [ -n "$sid" ] || exit 0
    pending="$DATA/pending/$sid"
    if [ "$event" = pre-tool-use ]; then
      [ -f "$pending.json" ] || exit 0
    else
      [ -f "$pending.json" ] || [ -f "$pending.running" ] || exit 0
      printf '%s' "$input" | grep -q '"stop_hook_active" *: *true' && exit 0
    fi ;;
esac

py=$(venv_python) || exit 0
(cd "$here/../src" && printf '%s' "$input" | "$py" -E -s -m session_recall.hook "$event") 2>>"$DATA/plugin.log" \
  || { rc=$?; echo "$(date '+%Y-%m-%dT%H:%M:%S%z') hook $event exited $rc" >>"$DATA/plugin.log" 2>/dev/null; }
exit 0
