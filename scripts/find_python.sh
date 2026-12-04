# Finds the freshest Python from 3.9 on for setup (design section 8, Python). Sourced by setup.sh; bash 3.2 compatible.
# SR_PATH, when set, replaces PATH for the walk. sr_find_python collects every passing install into SR_CANDS (freshest first, ties in search order),
# sets the array SR_PY (the interpreter and any leading arguments) to the first, and notes rejects in SR_TRIED; sr_select N makes the Nth the choice.

SR_FIXED=(/opt/homebrew/bin/python3.9 /opt/homebrew/bin/python3 /usr/local/bin/python3.9 /usr/local/bin/python3 /usr/bin/python3.9 /usr/bin/python3)
if [ -n "${SESSION_RECALL_FIXED_PATHS:-}" ]; then IFS=: read -r -a SR_FIXED <<<"$SESSION_RECALL_FIXED_PATHS"; fi
SR_PREFIXES=(/usr/bin/ /usr/local/bin/ /opt/homebrew/bin/ /opt/homebrew/opt/)
SR_PROBE_TIMEOUT=10
SR_PY=()
SR_CANDS=()
SR_SEEN=()
SR_VERSION=
SR_SEP=$(printf '\037')
SR_TRIED=()
SR_REASON=
SR_OUTPUT=

sr_system() {
  if [ -n "${SR_SYSTEM:-}" ]; then echo "$SR_SYSTEM"; return; fi
  case ${OSTYPE:-} in msys*|cygwin*) echo windows; return ;; esac
  case $(uname -s 2>/dev/null) in
    MINGW*|MSYS*|CYGWIN*) echo windows ;;
    Linux) echo linux ;;
    Darwin) echo darwin ;;
    *) echo other ;;
  esac
}

# sr_timeout SECONDS CMD...: runs CMD with its output in SR_OUTPUT and kills it after SECONDS (macOS has no `timeout`).
sr_timeout() {
  local secs=$1 out pid killer rc
  shift
  out=$(mktemp) || return 125
  "$@" >"$out" 2>&1 </dev/null &
  pid=$!
  { ( sleep "$secs"; kill -9 "$pid" ) >/dev/null 2>&1 & } 2>/dev/null
  killer=$!
  { wait "$pid"; } 2>/dev/null
  rc=$?
  { kill "$killer"; wait "$killer"; } >/dev/null 2>&1
  SR_OUTPUT=$(cat "$out")
  rm -f "$out"
  return $rc
}

sr_realpath() {
  realpath "$1" 2>/dev/null || readlink -f "$1" 2>/dev/null \
    || { local dir=${1%/*}; (cd -P "${dir:-/}" 2>/dev/null && printf '%s/%s\n' "$(pwd -P)" "${1##*/}"); }
}

# Three-digit octal mode: GNU `stat -c '%a'` first (it can print fewer digits), BSD `stat -f '%Lp'` second.
sr_mode() {
  local m
  m=$(stat -c '%a' "$1" 2>/dev/null) || m=$(stat -f '%Lp' "$1" 2>/dev/null) || return 1
  while [ ${#m} -lt 3 ]; do m=0$m; done
  printf '%s\n' "${m: -3}"
}

sr_owned_closed() {
  local real dir f m
  real=$(sr_realpath "$1") || return 1
  dir=${real%/*}
  [ -n "$dir" ] || dir=/
  [ -O "$real" ] && [ -O "$dir" ] || return 1
  for f in "$real" "$dir"; do
    m=$(sr_mode "$f") || return 1
    case ${m:1:1}${m:2:1} in *[2367]*) return 1 ;; esac
  done
}

sr_trusted_win() {
  local p=$1 lower tc re
  lower=$(printf '%s' "$p" | tr 'A-Z' 'a-z')
  case $lower in */windowsapps/*) return 0 ;; esac
  for re in '^/[A-Za-z]/Program Files( \(x86\))?/Python[23][0-9]*/' '^/[A-Za-z]/Python3[0-9]+/' \
            '^/[A-Za-z]/Users/[^/]+/AppData/Local/(Programs/Python|Microsoft/WindowsApps|mise/shims)/' \
            '^/[A-Za-z]/Users/[^/]+/\.pyenv/pyenv-win/shims/' '^/[A-Za-z]/Windows/pyw?\.exe$'; do
    [[ $p =~ $re ]] && return 0
  done
  if [ -n "${RUNNER_TOOL_CACHE:-}" ]; then
    tc=$(cygpath -u "$RUNNER_TOOL_CACHE" 2>/dev/null) || tc=$RUNNER_TOOL_CACHE
    case $p in "$tc"/Python/3.*/x64/python.exe) return 0 ;; esac
  fi
  return 1
}

sr_trusted() {
  local p=$1 prefix system
  system=$(sr_system)
  if [ "$system" = windows ]; then sr_trusted_win "$p"; return; fi
  for prefix in "${SR_PREFIXES[@]}" $([ "$system" = linux ] && echo /home/linuxbrew/.linuxbrew/bin/); do
    case $p in "$prefix"*) return 0 ;; esac
  done
  sr_owned_closed "$p"
}

# A candidate inside WindowsApps is a real Store install or an alias stub that only opens the Store.
sr_store_real() {
  local tmp tmpw
  command -v timeout >/dev/null 2>&1 || return 1
  tmp=$(mktemp) || return 1
  tmpw=$tmp
  command -v cygpath >/dev/null 2>&1 && tmpw=$(cygpath -w "$tmp")
  timeout -k 1 2 "$@" -c 'import sys; open(sys.argv[1], "w").write("ok")' "$tmpw" >/dev/null 2>&1 </dev/null
  if [ "$(cat "$tmp" 2>/dev/null)" = ok ]; then rm -f "$tmp"; return 0; fi
  rm -f "$tmp"
  local out lower
  out=$(timeout -k 1 2 "$@" --version 2>&1 </dev/null)
  lower=$(printf '%s' "$out" | tr 'A-Z' 'a-z')
  case $out in "Python "[0-9]*) ;; *) return 1 ;; esac
  case $lower in *"not found"*|*install*|*store*|*microsoft*) return 1 ;; esac
}

sr_probe() {
  sr_timeout "$SR_PROBE_TIMEOUT" "$@" -c 'import sys; v = sys.version_info[:2]; print("%d.%d" % v); sys.exit(0 if v >= (3, 9) else 1)'
}

# sr_check PATH [ARG...]: 0 when the candidate passes every check, else 1 with SR_REASON. SR_SKIP_LOCATION=1 skips the location check.
sr_check() {
  local p=$1
  if ! { [ -f "$p" ] && [ -x "$p" ] && [ -s "$p" ]; }; then SR_REASON="not an executable, non-empty file"; return 1; fi
  case $p in */../*|*/..) SR_REASON="path has a .. component"; return 1 ;; esac
  if [ -z "${SR_SKIP_LOCATION:-}" ] && ! sr_trusted "$p"; then SR_REASON="not in a trusted location"; return 1; fi
  if [ "$(sr_system)" = windows ]; then
    case $(printf '%s' "$p" | tr 'A-Z' 'a-z') in
      */windowsapps/*) sr_store_real "$@" || { SR_REASON="Microsoft Store stub"; return 1; } ;;
    esac
  fi
  sr_probe "$@" || { SR_REASON="not Python 3.9 or newer (the probe failed)"; return 1; }
  SR_VERSION=$(printf '%s\n' "$SR_OUTPUT" | tail -n 1)
  [[ $SR_VERSION =~ ^3\.[0-9]+$ ]] || { SR_REASON="not Python 3.9 or newer (the probe printed no version)"; return 1; }
}

# The windowed twin of python.exe, python3.exe or py.exe, or the interpreter itself when the twin fails its checks.
sr_windowed() {
  local p=$1 dir=${1%/*} name=${1##*/} twin lower
  case $name in python.exe|python3.exe) twin=$dir/pythonw.exe ;; py.exe) twin=$dir/pyw.exe ;; *) return 1 ;; esac
  lower=$(printf '%s' "$twin" | tr 'A-Z' 'a-z')
  case $lower in */windowsapps/*) return 1 ;; esac
  [ -f "$twin" ] && [ -x "$twin" ] && [ -s "$twin" ] && sr_trusted_win "$twin" || return 1
  sr_timeout 2 "$twin" -c "" || return 1
  printf '%s\n' "$twin"
}

# sr_add PATH [ARG...]: keeps the checked candidate (SR_VERSION) as "version SEP path SEP arg...", once per install.
sr_add() {
  local real seen p
  real=$(sr_realpath "$1") || real=$1
  seen="$real${SR_SEP}${*:2}"
  for p in ${SR_SEEN[@]+"${SR_SEEN[@]}"}; do [ "$p" = "$seen" ] && return 0; done
  SR_SEEN+=("$seen")
  local rec=$SR_VERSION arg
  for arg in "$@"; do rec=$rec$SR_SEP$arg; done
  SR_CANDS+=("$rec")
}

# sr_try PATH [ARG...]: checks one candidate and keeps it when it passes.
sr_try() {
  if sr_check "$@"; then sr_add "$@"; return 0; fi
  SR_TRIED+=("$1: $SR_REASON")
  return 1
}

sr_walk() {
  local name=$1 entry suffixes sfx IFS
  suffixes=("")
  [ "$(sr_system)" = windows ] && suffixes=("" .exe .bat .cmd)
  IFS=:
  for entry in ${SR_PATH-$PATH}; do
    case $entry in /*) ;; *) continue ;; esac
    for sfx in "${suffixes[@]}"; do
      sr_try "${entry%/}/$name$sfx" "${@:2}" || true
    done
  done
}

# The python3.<N> names that exist in the PATH entries.
sr_versioned_names() {
  local entry f IFS names=" "
  IFS=:
  for entry in ${SR_PATH-$PATH}; do
    case $entry in /*) ;; *) continue ;; esac
    for f in "${entry%/}"/python3.*; do
      [[ ${f##*/} =~ ^python3\.[0-9]+$ ]] && case $names in *" ${f##*/} "*) ;; *) names="$names${f##*/} " ;; esac
    done
  done
  echo $names
}

# Rebuilds SR_CANDS with the highest version first, equal versions in their old order.
sr_sort() {
  local rest=("${SR_CANDS[@]}") sorted=() i best rank bestrank v
  while [ ${#rest[@]} -gt 0 ]; do
    best=0 bestrank=-1
    for i in "${!rest[@]}"; do
      v=${rest[i]%%"$SR_SEP"*}
      rank=$(( ${v%.*} * 1000 + ${v#*.} ))
      [ "$rank" -gt "$bestrank" ] && { best=$i; bestrank=$rank; }
    done
    sorted+=("${rest[best]}")
    unset "rest[$best]"
    rest=(${rest[@]+"${rest[@]}"})
  done
  SR_CANDS=("${sorted[@]}")
}

# sr_select N: makes the Nth candidate (0 is the freshest) the choice: sets SR_PY and SR_VERSION; on Windows without a terminal it takes the windowed twin.
sr_select() {
  local tty=${SR_TTY:-} twin rec=${SR_CANDS[$1]}
  SR_VERSION=${rec%%"$SR_SEP"*}
  rec=${rec#*"$SR_SEP"}
  SR_PY=()
  while [ -n "$rec" ]; do
    SR_PY+=("${rec%%"$SR_SEP"*}")
    case $rec in *"$SR_SEP"*) rec=${rec#*"$SR_SEP"} ;; *) rec= ;; esac
  done
  if [ "$(sr_system)" = windows ]; then
    [ -z "$tty" ] && [ -t 1 ] && tty=1
    if [ -z "$tty" ] && twin=$(sr_windowed "${SR_PY[0]}"); then SR_PY[0]=$twin; fi
  fi
}

sr_find_python() {
  local name fixed
  SR_PY=()
  SR_TRIED=()
  SR_CANDS=()
  SR_SEEN=()
  if [ -n "${SESSION_RECALL_PYTHON:-}" ]; then
    if SR_SKIP_LOCATION=1 sr_check "$SESSION_RECALL_PYTHON"; then
      sr_add "$SESSION_RECALL_PYTHON"
    else
      echo "SESSION_RECALL_PYTHON=$SESSION_RECALL_PYTHON is not Python 3.9 or newer, ignoring it"
    fi
  fi
  if [ ${#SR_CANDS[@]} -eq 0 ]; then
    for name in $(sr_versioned_names) python3 python; do sr_walk "$name"; done
    [ "$(sr_system)" = windows ] && sr_walk py -3
    for fixed in "${SR_FIXED[@]}" $([ "$(sr_system)" = linux ] && echo /home/linuxbrew/.linuxbrew/bin/python3); do
      sr_try "$fixed" || true
    done
  fi
  [ ${#SR_CANDS[@]} -gt 0 ] || return 1
  sr_sort
  sr_select 0
}

# Prints the rejected candidates: all of them with `all`, else those that exist.
sr_print_tried() {
  local line
  for line in ${SR_TRIED[@]+"${SR_TRIED[@]}"}; do
    [ "$1" = all ] || case $line in *"not an executable, non-empty file") continue ;; esac
    echo "  rejected $line"
  done
}
