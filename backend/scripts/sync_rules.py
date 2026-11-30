"""Hash-based safe rule synchronization across Gemini, Claude, Codex, and target workspaces.

Never uses mklink/symlinks. Always preserves existing personal rules outside the
delimited <!-- AGENT-TIDE:START --> ... <!-- AGENT-TIDE:END --> block and creates
a timestamped backup before modifying any existing file.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

_REPO_ROOT = Path(__file__).resolve().parent.parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from backend.paths import get_backup_dir, get_master_rules_path, get_user_home

BLOCK_PATTERN = re.compile(
    r"<!--\s*AGENT-TIDE:START(?:\s+hash:([a-f0-9]+))?\s*-->.*?<!--\s*AGENT-TIDE:END\s*-->",
    re.DOTALL,
)


def compute_rules_hash(content: str) -> str:
    normalized = content.replace("\r\n", "\n").strip()
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()[:12]


def build_delimited_block(rules_text: str) -> tuple[str, str]:
    clean = rules_text.replace("\r\n", "\n").strip()
    digest = compute_rules_hash(clean)
    block = (
        f"<!-- AGENT-TIDE:START hash:{digest} -->\n"
        f"{clean}\n"
        f"<!-- AGENT-TIDE:END -->"
    )
    return block, digest


def _backup_file(target: Path, backup_dir: Path) -> Path | None:
    if not target.exists():
        return None
    backup_dir.mkdir(parents=True, exist_ok=True)
    ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    safe_name = f"{target.parent.name}_{target.name}.{ts}.bak"
    dest = backup_dir / safe_name
    shutil.copy2(target, dest)
    return dest


def inspect_rule_file(target: Path, expected_hash: str) -> dict[str, Any]:
    if not target.exists():
        return {"path": str(target), "synced": False, "status": "missing"}
    text = target.read_text(encoding="utf-8", errors="replace")
    match = BLOCK_PATTERN.search(text)
    if not match:
        return {"path": str(target), "synced": False, "status": "not_injected"}
    found_hash = match.group(1) or ""
    if found_hash == expected_hash:
        return {
            "path": str(target),
            "synced": True,
            "status": "active",
            "hash": found_hash,
        }
    return {
        "path": str(target),
        "synced": False,
        "status": "outdated",
        "hash": found_hash,
    }


def sync_single_file(
    target: Path,
    rules_text: str,
    *,
    backup_dir: Path,
    create_if_missing: bool = False,
) -> dict[str, Any]:
    block, digest = build_delimited_block(rules_text)

    if not target.exists():
        if not create_if_missing:
            return {
                "path": str(target),
                "action": "skipped_missing",
                "hash": digest,
                "backup": None,
            }
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(block + "\n", encoding="utf-8")
        return {
            "path": str(target),
            "action": "created",
            "hash": digest,
            "backup": None,
        }

    existing = target.read_text(encoding="utf-8", errors="replace")
    normalized_existing = existing.replace("\r\n", "\n")
    match = BLOCK_PATTERN.search(normalized_existing)

    if match and match.group(1) == digest:
        return {
            "path": str(target),
            "action": "unchanged",
            "hash": digest,
            "backup": None,
        }

    backup_path = _backup_file(target, backup_dir)

    if match:
        updated = (
            normalized_existing[: match.start()]
            + block
            + normalized_existing[match.end() :]
        )
        action = "updated"
    else:
        trimmed = normalized_existing.rstrip()
        if trimmed:
            updated = trimmed + "\n\n" + block + "\n"
        else:
            updated = block + "\n"
        action = "injected"

    target.write_text(updated, encoding="utf-8")
    return {
        "path": str(target),
        "action": action,
        "hash": digest,
        "backup": str(backup_path) if backup_path else None,
    }


def sync_all_rules(
    *,
    home_dir: Path | None = None,
    workspace_dir: Path | None = None,
    rules_path: Path | None = None,
    backup_dir: Path | None = None,
) -> dict[str, Any]:
    home = Path(home_dir) if home_dir else get_user_home()
    rules_file = Path(rules_path) if rules_path else get_master_rules_path()
    bdir = Path(backup_dir) if backup_dir else get_backup_dir() / "rules"
    rules_text = rules_file.read_text(encoding="utf-8")
    _, digest = build_delimited_block(rules_text)

    results: dict[str, Any] = {}

    is_real_home = home_dir is None

    def _has_cli(name: str, extra: list[Path] | None = None) -> bool:
        if not is_real_home:
            return False
        if shutil.which(name) or shutil.which(f"{name}.cmd") or shutil.which(f"{name}.exe"):
            return True
        return any(p.exists() for p in (extra or []))

    # 1. Gemini / Antigravity (~/.gemini/GEMINI.md)
    gemini_dir = home / ".gemini"
    results["gemini"] = sync_single_file(
        gemini_dir / "GEMINI.md",
        rules_text,
        backup_dir=bdir,
        create_if_missing=gemini_dir.exists()
        or _has_cli("gemini")
        or _has_cli("agy", [gemini_dir / "bin" / "agy.exe", gemini_dir / "bin" / "agy"]),
    )

    # 2. Claude Code (~/.claude/CLAUDE.md)
    claude_dir = home / ".claude"
    results["claude"] = sync_single_file(
        claude_dir / "CLAUDE.md",
        rules_text,
        backup_dir=bdir,
        create_if_missing=claude_dir.exists()
        or (home / ".claude.json").exists()
        or _has_cli("claude"),
    )

    # 3. Codex (~/.codex/AGENTS.md)
    codex_dir = home / ".codex"
    results["codex"] = sync_single_file(
        codex_dir / "AGENTS.md",
        rules_text,
        backup_dir=bdir,
        create_if_missing=codex_dir.exists()
        or _has_cli("codex", [codex_dir / ".sandbox-bin" / "codex.exe"]),
    )

    # 4. Target Workspace AGENTS.md (optional)
    if workspace_dir:
        ws = Path(workspace_dir)
        results["workspace"] = sync_single_file(
            ws / "AGENTS.md",
            rules_text,
            backup_dir=bdir,
            create_if_missing=True,
        )

    return {"hash": digest, "results": results}


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Sincroniza MASTER_RULES.md por hash para Gemini, Claude, Codex e workspace."
    )
    parser.add_argument("--home", type=Path, default=None, help="Override do diretório home.")
    parser.add_argument("--workspace", type=Path, default=None, help="Diretório do projeto alvo para AGENTS.md.")
    parser.add_argument("--rules", type=Path, default=None, help="Caminho alternativo para MASTER_RULES.md.")
    parser.add_argument("--backup-dir", type=Path, default=None, help="Diretório para backups.")
    args = parser.parse_args()

    report = sync_all_rules(
        home_dir=args.home,
        workspace_dir=args.workspace,
        rules_path=args.rules,
        backup_dir=args.backup_dir,
    )
    print(json.dumps(report, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
