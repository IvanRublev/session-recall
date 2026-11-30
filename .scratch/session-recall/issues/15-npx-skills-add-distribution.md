# 15: npx skills add distribution

**What to build:** Users who install with `npx skills add` get both modes from the same repo. The skill is found through the plugin manifest, its data lives in `~/.claude/session-recall/`, the same folder a plugin install uses, and `/session-recall setup` writes the plugin's hooks into `~/.claude/settings.json` (design section 8, Setup step 4 and Distribution).

**Blocked by:** 05 (Setup), 13 (Interactive delivery), 14 (Usage stats)

**Status:** ready-for-agent

**Acceptance criteria:**

- [x] An offline test reads the repo's plugin manifest and checks that it points at the session-recall skill the way `npx skills add` reads it.
  > 2026-12-02 08:09+0100 tests/test_skills_install.py ManifestTest reads .claude-plugin/plugin.json offline: 'skills' is a './' path without '..', holds exactly one folder with SKILL.md (session-recall), whose frontmatter has name: session-recall and a description.
- [x] Without `CLAUDE_PLUGIN_ROOT`, setup writes every hook of `hooks/hooks.json` into the `hooks` block of `~/.claude/settings.json`, with the same bash wrappers pointing at the skill's folder, and prints each entry it adds. Each entry carries a `session-recall` marker in its command; a second run leaves exactly one copy of each, and a user's own hooks and other settings keys stay untouched. With `CLAUDE_PLUGIN_ROOT` set it adds none.
  > 2026-12-02 08:09+0100 tests/test_skills_install.py HooksStepTest (6 tests, pass): setup.hooks writes all 5 hooks of hooks.json with the root path substituted and a '# session-recall' marker, prints one 'Hooks: adding' line each, a rerun leaves one copy, user hooks and keys stay, CLAUDE_PLUGIN_ROOT set adds none; SetupWithoutPluginTest runs it inside real setup (Step 4/5).
- [x] With data kept in `~/.claude/session-recall/` and `CLAUDE_PLUGIN_DATA` unset, explicit search, `index`, `status`, `stats` and `setup` work, and after setup interactive recall and delivery work through the written hooks.
  > 2026-12-02 08:09+0100 tests/test_skills_install.py SetupWithoutPluginTest runs setup with CLAUDE_PLUGIN_ROOT, CLAUDE_PLUGIN_DATA and SESSION_RECALL_DATA unset (data in HOME/.claude/session-recall), then explicit search, index, status, stats and a second setup pass; WrittenHooksTest drives recall (UserPromptSubmit to pending) and delivery (PreToolUse) through the commands written into settings.json.

> Acceptance criteria gate: passed 2026-12-02 08:10+0100
> Agentic self-review gate: passed 2026-12-02 08:10+0100
> Visual design gate: no-ui 2026-12-02 08:10+0100
