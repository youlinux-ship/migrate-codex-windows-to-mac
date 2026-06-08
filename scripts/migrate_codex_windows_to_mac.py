#!/usr/bin/env python3
"""Safely migrate local Codex Desktop state copied from Windows into macOS."""

from __future__ import annotations

import argparse
import json
import platform
import shutil
import sqlite3
import subprocess
import sys
import time
from pathlib import Path


SKIP_SKILLS = {".system", "codex-primary-runtime"}


def expand(path: str) -> Path:
    return Path(path).expanduser().resolve()


def die(message: str) -> None:
    print(f"ERROR: {message}", file=sys.stderr)
    raise SystemExit(1)


def codex_is_running() -> bool:
    if platform.system() != "Darwin":
        return False
    result = subprocess.run(
        ["pgrep", "-x", "Codex"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        check=False,
    )
    return result.returncode == 0


def timestamp() -> str:
    return time.strftime("%Y%m%d-%H%M%S")


def copytree_merge(src: Path, dst: Path, ignore_existing: bool = False) -> int:
    if not src.exists():
        return 0
    copied = 0
    for item in src.rglob("*"):
        rel = item.relative_to(src)
        target = dst / rel
        if item.is_dir():
            target.mkdir(parents=True, exist_ok=True)
            continue
        if ignore_existing and target.exists():
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(item, target)
        copied += 1
    return copied


def load_json(path: Path) -> dict:
    if not path.exists():
        return {}
    return json.loads(path.read_text(encoding="utf-8"))


def write_json(path: Path, data: dict) -> None:
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def normalize_separators(value: str) -> str:
    s = value.replace("\\\\?\\", "").replace("\\", "/")
    while "//" in s and not s.startswith(("http://", "https://")):
        s = s.replace("//", "/")
    return s


def win_user_from_paths(win_codex: Path, win_state: dict) -> str:
    candidates: list[str] = []
    for value in win_state.get("thread-workspace-root-hints", {}).values():
        if isinstance(value, str):
            candidates.append(value)
    candidates.extend(win_state.get("electron-saved-workspace-roots", []) or [])
    candidates.extend(win_state.get("project-order", []) or [])
    for raw in candidates:
        s = normalize_separators(raw)
        prefix = "C:/Users/"
        if s.startswith(prefix):
            rest = s[len(prefix):]
            user = rest.split("/", 1)[0]
            if user:
                return user
    return "Lenovo"


def windows_project_to_mac(path: str, win_user: str, docs: Path, mac_codex: Path) -> str:
    s = normalize_separators(path)
    mappings = [
        (f"C:/Users/{win_user}/.codex/sessions", str(mac_codex / "sessions")),
        (f"C:/Users/{win_user}/.codex", str(mac_codex)),
        (f"C:/Users/{win_user}/Documents/Codex", str(docs)),
        (f"C:/Users/{win_user}/Documents", str(docs)),
        ("D:", str(docs)),
    ]
    for old, new in mappings:
        if s.lower().startswith(old.lower()):
            suffix = s[len(old):].lstrip("/")
            return str(Path(new) / suffix) if suffix else new
    return s


def normalize_json_strings(value, win_user: str, docs: Path, mac_codex: Path):
    if isinstance(value, str):
        return replace_windows_substrings(value, win_user, docs, mac_codex)
    if isinstance(value, list):
        return [normalize_json_strings(x, win_user, docs, mac_codex) for x in value]
    if isinstance(value, dict):
        return {k: normalize_json_strings(v, win_user, docs, mac_codex) for k, v in value.items()}
    return value


def replace_windows_substrings(value: str, win_user: str, docs: Path, mac_codex: Path) -> str:
    s = value
    replacements = [
        (f"C:\\\\Users\\\\{win_user}\\\\.codex\\\\sessions", str(mac_codex / "sessions")),
        (f"C:/Users/{win_user}/.codex/sessions", str(mac_codex / "sessions")),
        (f"C:\\\\Users\\\\{win_user}\\\\.codex", str(mac_codex)),
        (f"C:/Users/{win_user}/.codex", str(mac_codex)),
        (f"C:\\\\Users\\\\{win_user}\\\\Documents\\\\Codex", str(docs)),
        (f"C:/Users/{win_user}/Documents/Codex", str(docs)),
        (f"C:\\\\Users\\\\{win_user}\\\\Documents\\\\", str(docs) + "/"),
        (f"C:/Users/{win_user}/Documents/", str(docs) + "/"),
        ("D:\\\\", str(docs) + "/"),
        ("D:/", str(docs) + "/"),
    ]
    for old, new in replacements:
        s = s.replace(old, new)
    if s == "openai":
        return "openai"
    if s == "powershell":
        return "zsh"
    return s


def normalize_sandbox(value: str | None, win_user: str, docs: Path, mac_codex: Path) -> str | None:
    if not value:
        return value
    try:
        data = json.loads(value)
    except Exception:
        return windows_project_to_mac(value, win_user, docs, mac_codex)
    return json.dumps(normalize_json_strings(data, win_user, docs, mac_codex), ensure_ascii=False, separators=(",", ":"))


def infer_project_roots(win_state: dict, win_user: str, docs: Path, mac_codex: Path, explicit_roots: list[str]) -> list[str]:
    roots: list[str] = []
    for key in ("electron-saved-workspace-roots", "project-order", "active-workspace-roots"):
        for raw in win_state.get(key, []) or []:
            if isinstance(raw, str):
                roots.append(windows_project_to_mac(raw, win_user, docs, mac_codex))
    roots.extend(str(expand(root)) for root in explicit_roots)
    deduped: list[str] = []
    seen = set()
    for root in roots:
        root = str(Path(root))
        if root not in seen:
            seen.add(root)
            deduped.append(root)
    return deduped


def merge_session_index(mac_index: Path, win_index: Path) -> int:
    mac_index.parent.mkdir(parents=True, exist_ok=True)
    existing_lines = mac_index.read_text(encoding="utf-8").splitlines() if mac_index.exists() else []
    ids = set()
    for line in existing_lines:
        try:
            ids.add(json.loads(line).get("id"))
        except Exception:
            pass
    added = 0
    lines = list(existing_lines)
    if win_index.exists():
        for line in win_index.read_text(encoding="utf-8").splitlines():
            try:
                tid = json.loads(line).get("id")
            except Exception:
                continue
            if tid and tid not in ids:
                lines.append(line)
                ids.add(tid)
                added += 1
    mac_index.write_text("\n".join(lines) + ("\n" if lines else ""), encoding="utf-8")
    return added


def copy_custom_skills(win_codex: Path, mac_codex: Path) -> int:
    src_root = win_codex / "skills"
    dst_root = mac_codex / "skills"
    if not src_root.exists():
        return 0
    copied = 0
    dst_root.mkdir(parents=True, exist_ok=True)
    for child in src_root.iterdir():
        if not child.is_dir() or child.name in SKIP_SKILLS:
            continue
        copied += copytree_merge(child, dst_root / child.name)
    return copied


def rewrite_session_jsonl(mac_codex: Path, win_user: str, docs: Path, backup_dir: Path) -> int:
    sessions = mac_codex / "sessions"
    if not sessions.exists():
        return 0
    backups = backup_dir / "sessions-before-rewrite"
    changed = 0
    for path in sessions.rglob("*.jsonl"):
        text = path.read_text(encoding="utf-8", errors="replace")
        new_lines: list[str] = []
        changed_line = False
        for line in text.splitlines():
            if not line.strip():
                new_lines.append(line)
                continue
            try:
                record = json.loads(line)
            except Exception:
                new_line = replace_windows_substrings(line, win_user, docs, mac_codex)
            else:
                new_record = normalize_json_strings(record, win_user, docs, mac_codex)
                new_line = json.dumps(new_record, ensure_ascii=False, separators=(",", ":"))
            if new_line != line:
                changed_line = True
            new_lines.append(new_line)
        new_text = "\n".join(new_lines) + ("\n" if text.endswith("\n") else "")
        if new_text != text:
            rel = path.relative_to(sessions)
            target = backups / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(path, target)
            path.write_text(new_text, encoding="utf-8")
            changed += 1
    return changed


def import_threads(mac_codex: Path, win_codex: Path, win_user: str, docs: Path, backup_dir: Path) -> tuple[int, int]:
    mac_db = mac_codex / "state_5.sqlite"
    win_db = win_codex / "state_5.sqlite"
    if not mac_db.exists() or not win_db.exists():
        return (0, 0)
    dst = sqlite3.connect(mac_db)
    src = sqlite3.connect(f"file:{win_db}?mode=ro", uri=True)
    backup = sqlite3.connect(backup_dir / "state_5.sqlite.before-migration")
    dst.backup(backup)
    backup.close()
    mac_cols = [row[1] for row in dst.execute("PRAGMA table_info(threads)")]
    win_cols = [row[1] for row in src.execute("PRAGMA table_info(threads)")]
    cols = [col for col in mac_cols if col in win_cols]
    col_sql = ",".join(cols)
    placeholders = ",".join("?" for _ in cols)
    insert_sql = f"INSERT OR IGNORE INTO threads ({col_sql}) VALUES ({placeholders})"
    imported = 0
    skipped = 0
    for row in src.execute(f"SELECT {col_sql} FROM threads"):
        rec = dict(zip(cols, row))
        rec["cwd"] = windows_project_to_mac(rec.get("cwd") or "", win_user, docs, mac_codex)
        rec["rollout_path"] = windows_project_to_mac(rec.get("rollout_path") or "", win_user, docs, mac_codex)
        if "sandbox_policy" in rec:
            rec["sandbox_policy"] = normalize_sandbox(rec.get("sandbox_policy"), win_user, docs, mac_codex)
        if rec.get("model_provider") == "openai":
            rec["model_provider"] = "openai"
        if rec.get("source") == "vscode" and not rec.get("thread_source"):
            rec["thread_source"] = "user"
        before = dst.total_changes
        dst.execute(insert_sql, [rec.get(col) for col in cols])
        if dst.total_changes > before:
            imported += 1
        else:
            skipped += 1
    # Normalize all rows, including pre-existing imports.
    for tid, cwd, rollout, sandbox, source, thread_source, provider in dst.execute(
        "SELECT id,cwd,rollout_path,sandbox_policy,source,thread_source,model_provider FROM threads"
    ).fetchall():
        dst.execute(
            "UPDATE threads SET cwd=?, rollout_path=?, sandbox_policy=?, thread_source=?, model_provider=? WHERE id=?",
            (
                windows_project_to_mac(cwd or "", win_user, docs, mac_codex),
                windows_project_to_mac(rollout or "", win_user, docs, mac_codex),
                normalize_sandbox(sandbox, win_user, docs, mac_codex),
                "user" if source == "vscode" and not thread_source else thread_source,
                "openai" if provider == "openai" else provider,
                tid,
            ),
        )
    dst.commit()
    dst.close()
    src.close()
    return (imported, skipped)


def rebuild_global_state(mac_codex: Path, docs: Path, project_roots: list[str], backup_dir: Path) -> tuple[int, int]:
    db = sqlite3.connect(mac_codex / "state_5.sqlite")
    rows = db.execute(
        "SELECT id,cwd FROM threads WHERE thread_source='user' AND archived=0 ORDER BY updated_at_ms DESC"
    ).fetchall()
    db.close()
    state_path = mac_codex / ".codex-global-state.json"
    state = load_json(state_path)
    if state_path.exists():
        shutil.copy2(state_path, backup_dir / ".codex-global-state.json.before-migration")
    roots = []
    for root in project_roots:
        p = Path(root)
        p.mkdir(parents=True, exist_ok=True)
        roots.append(str(p))

    def hint(cwd: str) -> str:
        cwd = cwd or str(docs)
        for root in sorted(roots, key=len, reverse=True):
            if cwd == root or cwd.startswith(root + "/"):
                return root
        return str(docs)

    projectless = [tid for tid, cwd in rows if hint(cwd) == str(docs)]
    state["projectless-thread-ids"] = projectless
    hints = state.get("thread-workspace-root-hints") or {}
    for tid, cwd in rows:
        hints[tid] = hint(cwd)
    state["thread-workspace-root-hints"] = hints
    state["electron-saved-workspace-roots"] = roots
    state["project-order"] = roots
    state["active-workspace-roots"] = roots[:1]
    atoms = state.get("electron-persisted-atom-state") or {}
    atoms["sidebar-organize-mode-v1"] = "project"
    atoms["sidebar-workspace-filter-v2"] = "all"
    atoms["sidebar-keep-projects-in-recent-v1"] = True
    state["electron-persisted-atom-state"] = atoms
    write_json(state_path, state)
    return (len(projectless), len(roots))


def generate_index(mac_codex: Path, docs: Path, backup_dir: Path) -> Path:
    db = sqlite3.connect(mac_codex / "state_5.sqlite")
    rows = db.execute(
        "SELECT id,title,cwd,rollout_path,updated_at_ms FROM threads WHERE thread_source='user' AND archived=0 ORDER BY updated_at_ms DESC"
    ).fetchall()
    db.close()
    out = backup_dir / "codex_history_recovery_index.md"
    lines = ["# Codex History Recovery Index", "", f"Generated: {time.strftime('%Y-%m-%d %H:%M:%S')}", ""]
    for tid, title, cwd, rollout, updated in rows:
        title = (title or "").replace("\r", " ").replace("\n", " ").strip()
        lines.extend([
            f"## {title[:100] or tid}",
            "",
            f"- Thread ID: `{tid}`",
            f"- Project: `{cwd}`",
            f"- Session file: `{rollout}`",
            "",
        ])
    out.write_text("\n".join(lines), encoding="utf-8")
    return out


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mac-codex", default="~/.codex")
    parser.add_argument("--win-codex", default="~/.codexwin")
    parser.add_argument("--documents-codex", default="~/Documents/Codex")
    parser.add_argument("--project-root", action="append", default=[], help="Extra Mac project root to keep in the Projects sidebar")
    parser.add_argument("--allow-running-codex", action="store_true", help="Bypass the running Codex safety check")
    args = parser.parse_args()

    mac_codex = expand(args.mac_codex)
    win_codex = expand(args.win_codex)
    docs = expand(args.documents_codex)
    if not mac_codex.exists():
        die(f"Mac Codex folder not found: {mac_codex}")
    if not win_codex.exists():
        die(f"Windows Codex copy not found: {win_codex}")
    if codex_is_running() and not args.allow_running_codex:
        die("Codex is running. Quit Codex completely, then re-run this script.")

    backup_dir = docs / "migration-backups" / f"windows-to-mac-skill-{timestamp()}"
    backup_dir.mkdir(parents=True, exist_ok=True)
    win_state = load_json(win_codex / ".codex-global-state.json")
    win_user = win_user_from_paths(win_codex, win_state)
    project_roots = infer_project_roots(win_state, win_user, docs, mac_codex, args.project_root)

    copied_sessions = copytree_merge(win_codex / "sessions", mac_codex / "sessions", ignore_existing=True)
    index_added = merge_session_index(mac_codex / "session_index.jsonl", win_codex / "session_index.jsonl")
    copied_skills = copy_custom_skills(win_codex, mac_codex)
    if (win_codex / "AGENTS.md").exists():
        shutil.copy2(win_codex / "AGENTS.md", mac_codex / "AGENTS.windows-imported.md")

    session_rewrites = rewrite_session_jsonl(mac_codex, win_user, docs, backup_dir)
    imported, skipped = import_threads(mac_codex, win_codex, win_user, docs, backup_dir)
    projectless_count, project_count = rebuild_global_state(mac_codex, docs, project_roots, backup_dir)
    index_path = generate_index(mac_codex, docs, backup_dir)

    print("Codex Windows -> Mac migration complete")
    print(f"Backup folder: {backup_dir}")
    print(f"Detected Windows user: {win_user}")
    print(f"Copied session files: {copied_sessions}")
    print(f"Session index rows added: {index_added}")
    print(f"Custom skill files copied: {copied_skills}")
    print(f"Session JSONL files rewritten: {session_rewrites}")
    print(f"Threads imported: {imported} (skipped existing: {skipped})")
    print(f"Projects registered: {project_count}")
    print(f"Projectless conversations registered: {projectless_count}")
    print(f"Recovery index: {index_path}")
    print("Open Codex after this script finishes.")


if __name__ == "__main__":
    main()
