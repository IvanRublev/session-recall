# Shared by hook.sh, skill.sh and setup.sh.
NOTICE='session-recall: not set up yet. Run /reload-plugins, then /session-recall setup (downloads a 547 MB model from Hugging Face and indexes your past sessions by keyword).'
DATA=${SESSION_RECALL_DATA:-$HOME/.claude/session-recall}

# Setup counts as finished once it has written its finish record.
set_up() { [ -f "$DATA/setup.json" ]; }

venv_python() {
  for p in "$DATA/venv/bin/python" "$DATA/venv/Scripts/python.exe"; do
    [ -f "$p" ] && [ -x "$p" ] && { printf '%s\n' "$p"; return 0; }
  done
  return 1
}
