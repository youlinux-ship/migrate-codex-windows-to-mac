# Windows To Mac Codex Migration Field Notes

These notes capture practical failure modes observed during a real migration.

## What Failed

Directly replacing Mac `~/.codex` with the Windows `.codex` copy made Codex fail to launch with an SQLite migration error. The fix was to restore the original Mac `.codex` and migrate portable data only.

Copying `sessions/` and `session_index.jsonl` alone made search work but did not reliably populate the sidebar. The desktop sidebar also used `state_5.sqlite` and `.codex-global-state.json`.

Editing only `state_5.sqlite` was not enough because Codex can rebuild thread fields from `sessions/*.jsonl` `session_meta` records at startup. The JSONL source files must be normalized too.

## What Worked

The successful sequence was:

1. Keep Mac auth, caches, and SQLite migration state.
2. Copy Windows session JSONL files and custom skills.
3. Import missing thread rows from Windows `state_5.sqlite`.
4. Normalize paths and provider fields in both JSONL source files and SQLite.
5. Rebuild `.codex-global-state.json` while Codex is quit.
6. Use Windows global state to decide which directories are real projects.

## Common Path Rewrites

Map Windows paths to Mac equivalents:

- `C:/Users/<user>/.codex/sessions` -> `~/.codex/sessions`
- `C:/Users/<user>/Documents/Codex` -> `~/Documents/Codex`
- `C:/Users/<user>/Documents/<project>` -> `~/Documents/Codex/<project>`
- `D:/<project>` -> `~/Documents/Codex/<project>`

Normalize both slash forms:

- `C:\\Users\\...`
- `C://Users//...`
- JSON-escaped variants embedded in JSONL records.

## Preserve These Mac Files

Do not overwrite:

- `~/.codex/auth.json`
- `~/.codex/state_*.sqlite`
- `~/.codex/logs_*.sqlite`
- `~/.codex/memories_*.sqlite`
- `~/.codex/goals_*.sqlite`
- `~/.codex/cache`
- runtime-specific MCP command paths in `config.toml`
