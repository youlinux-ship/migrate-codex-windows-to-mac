---
name: migrate-codex-windows-to-mac
description: Safely migrate local Codex Desktop data copied from Windows into macOS Codex. Use when a user has a Windows Codex project folder and .codex folder on a Mac and wants to recover conversations, projects, custom skills, config, and sidebar visibility without breaking the Mac Codex SQLite database.
---

# Migrate Codex Windows To Mac

## Core Rule

Never replace the Mac `~/.codex` directory or `state_*.sqlite` database with the Windows copy. Windows and Mac Codex builds may have different SQLite migrations, and replacing the whole directory can prevent Codex from launching.

Use the bundled script instead:

```bash
python3 scripts/migrate_codex_windows_to_mac.py \
  --mac-codex ~/.codex \
  --win-codex ~/.codexwin \
  --documents-codex ~/Documents/Codex
```

Run the script only while Codex is fully quit. The script refuses to proceed if it detects a running Codex process.

## Workflow

1. Confirm paths:
   - Mac live Codex state is usually `~/.codex`.
   - Windows copied Codex state is often `~/.codexwin`.
   - Mac project workspace is usually `~/Documents/Codex`.
2. Keep the Mac database and auth files.
3. Copy portable data from Windows:
   - `sessions/`
   - `session_index.jsonl`
   - custom skills under `skills/`, excluding `.system` and runtime caches
   - `AGENTS.md` as `AGENTS.windows-imported.md`
4. Import missing rows from Windows `state_5.sqlite` into Mac `state_5.sqlite`; never overwrite existing Mac threads.
5. Normalize all Windows paths to Mac paths in:
   - session JSONL metadata
   - SQLite `threads.cwd`, `threads.rollout_path`, and sandbox policy JSON
   - `.codex-global-state.json`
6. Convert old provider fields such as `openai` to the current Mac provider name `openai`.
7. Rebuild sidebar state:
   - Put real projects under `electron-saved-workspace-roots`.
   - Keep date-stamped Codex work directories as non-project conversations unless they were registered as projects in the Windows sidebar.
   - Keep `projectless-thread-ids` only for conversations not under real project roots.
8. Generate a Markdown recovery index for search fallback.

## Real Projects Vs Work Directories

Prefer project roots found in the Windows `.codex-global-state.json` keys:

- `electron-saved-workspace-roots`
- `project-order`
- `active-workspace-roots`

Do not automatically treat every date-stamped Codex work directory as a project. Paths like `~/Documents/Codex/2026-05-14/status` are often thread workspaces, not user projects.

If the Windows global state is unavailable, use conservative project detection:

- top-level named project folders under `~/Documents/Codex`
- directories explicitly passed with `--project-root`
- avoid adding every `YYYY-MM-DD/...` directory as a project

## Safety Checks

Before editing:

- Backup Mac `state_5.sqlite`.
- Backup Mac `.codex-global-state.json`.
- Backup any session JSONL files before rewriting.
- Do not copy `auth.json`, `state_*.sqlite`, `logs_*.sqlite`, `memories_*.sqlite`, `goals_*.sqlite`, or cache directories from Windows over the Mac versions.

After editing:

- Confirm `threads` contains imported conversations.
- Confirm no `C:/`, `C:\\`, `D:/`, or `D:\\` paths remain in `threads.cwd` and `threads.rollout_path`.
- Confirm user-facing threads use `thread_source = user`.
- Confirm the Mac `.codex-global-state.json` is valid JSON.

## Troubleshooting

If search finds old conversations but the sidebar does not show them, the data exists but sidebar state is incomplete. Re-run the script while Codex is closed.

If sidebar conversations appear only under non-project conversations, real project roots were not inferred correctly. Re-run with one or more `--project-root` values.

If Codex fails to launch with an SQLite migration error, restore the Mac `~/.codex` backup and migrate again without replacing database files.

## Resources

- `scripts/migrate_codex_windows_to_mac.py`: deterministic migration utility.
- `references/field-notes.md`: notes from a real Windows-to-Mac migration, including failure modes.
