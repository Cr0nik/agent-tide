"""Hash-based safe propagation of bundled token/context economy skills across all CLIs.

Copies canonical git-tracked skills from `<repo>/.agents/skills/<name>/SKILL.md`
into every global skill discovery directory (Antigravity, Gemini CLI, Claude Code,
Codex, and `~/.agents/skills`) so they remain valid in every session and project.

Never uses mklink/symlinks. Never deletes or overwrites unrelated user skills.
Always backs up an existing skill file before updating it.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import platform
import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

_REPO_ROOT = Path(__file__).resolve().parent.parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from backend.paths import get_backup_dir, get_bundled_skills_dir, get_user_home


_LEGACY_CAVEMAN_HASH = "764f6b07a04b"


def compute_skill_hash(content: str) -> str:
    normalized = content.replace("\r\n", "\n").strip()
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()[:12]


def _backup_skill(target: Path, backup_dir: Path) -> Path | None:
    if not target.exists():
        return None
    backup_dir.mkdir(parents=True, exist_ok=True)
    ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    path_id = hashlib.sha256(str(target).encode()).hexdigest()[:12]
    safe = f"{path_id}_{target.name}.{ts}.bak"
    dest = backup_dir / safe
    shutil.copy2(target, dest)
    return dest


def list_bundled_skills(source_dir: Path | None = None) -> list[dict[str, Any]]:
    """Return metadata + normalized hash for every bundled SKILL.md tracked in Git."""
    src = Path(source_dir) if source_dir else get_bundled_skills_dir()
    if not src.exists():
        return []
    items: list[dict[str, Any]] = []
    for child in sorted(src.iterdir(), key=lambda p: p.name.lower()):
        if not child.is_dir() or child.name.startswith("."):
            continue
        skill_md = child / "SKILL.md"
        if not skill_md.exists():
            continue
        text = skill_md.read_text(encoding="utf-8", errors="replace")
        resources = {}
        for pattern in ("*.md", "LICENSE", "NOTICE", "scripts/*.py", "docs/*.md", "prompts/*.md", "examples/*.md"):
            for resource in child.glob(pattern):
                if resource == skill_md or not resource.is_file():
                    continue
                content = resource.read_text(encoding="utf-8")
                resources[resource.relative_to(child)] = (content, compute_skill_hash(content))
        items.append(
            {
                "folder": child.name,
                "resources": resources,
                "source_path": skill_md,
                "content": text.replace("\r\n", "\n").rstrip() + "\n",
                "hash": compute_skill_hash(text),
            }
        )
    return items


def _has_cli_binary(name: str, extra_paths: list[Path] | None = None) -> bool:
    is_win = platform.system().lower() == "windows"
    if is_win:
        for ext in (".exe", ".cmd", ".bat"):
            if shutil.which(f"{name}{ext}"):
                return True
    if shutil.which(name):
        return True
    return any(p.exists() for p in (extra_paths or []))


def _sync_skill_file(
    target: Path,
    content: str,
    expected_hash: str,
    *,
    backup_dir: Path,
) -> dict[str, Any]:
    if not target.exists():
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
        return {
            "path": str(target),
            "action": "created",
            "hash": expected_hash,
            "backup": None,
        }

    existing = target.read_text(encoding="utf-8", errors="replace")
    if compute_skill_hash(existing) == expected_hash:
        return {
            "path": str(target),
            "action": "unchanged",
            "hash": expected_hash,
            "backup": None,
        }

    bak = _backup_skill(target, backup_dir)
    target.write_text(content, encoding="utf-8")
    return {
        "path": str(target),
        "action": "updated",
        "hash": expected_hash,
        "backup": str(bak) if bak else None,
    }


def _sync_root(
    root: Path,
    bundled: list[dict[str, Any]],
    *,
    backup_dir: Path,
    enabled: bool,
) -> dict[str, Any]:
    if not enabled:
        return {"root": str(root), "status": "skipped_missing", "skills": {}}

    per_skill: dict[str, Any] = {}
    changed = 0
    for item in bundled:
        target = root / item["folder"] / "SKILL.md"
        res = _sync_skill_file(
            target,
            item["content"],
            item["hash"],
            backup_dir=backup_dir,
        )
        resource_changes = []
        for relative, (content, digest) in item["resources"].items():
            detail = _sync_skill_file(target.parent / relative, content, digest, backup_dir=backup_dir)
            if detail["action"] != "unchanged":
                resource_changes.append(detail)
        if resource_changes:
            res["updated_resources"] = resource_changes
            if res["action"] == "unchanged":
                res["action"] = "updated"
        per_skill[item["folder"]] = res
        if res["action"] in {"created", "updated"}:
            changed += 1

    legacy = root / "caveman-economy" / "SKILL.md"
    if "ponytail" in per_skill and legacy.is_file() and not legacy.is_symlink():
        # Only retire the exact Agent Tide version shipped before Ponytail.
        if compute_skill_hash(legacy.read_text(encoding="utf-8", errors="replace")) == _LEGACY_CAVEMAN_HASH:
            backup = _backup_skill(legacy, backup_dir)
            legacy.unlink(missing_ok=True)
            per_skill["caveman-economy"] = {"action": "retired", "backup": str(backup)}
            changed += 1

    return {
        "root": str(root),
        "status": "updated" if changed else "unchanged",
        "changed": changed,
        "skills": per_skill,
    }


def sync_all_skills(
    *,
    home_dir: Path | None = None,
    source_dir: Path | None = None,
    backup_dir: Path | None = None,
    force_all_roots: bool = False,
) -> dict[str, Any]:
    """Propagate all bundled economy skills to every global CLI skill directory."""
    home = Path(home_dir) if home_dir else get_user_home()
    bdir = Path(backup_dir) if backup_dir else get_backup_dir() / "skills"
    bundled = list_bundled_skills(source_dir)
    if not bundled:
        return {"bundled_count": 0, "skills": [], "targets": {}}

    is_real_home = home_dir is None
    gemini_dir = home / ".gemini"
    ag_cfg_dir = gemini_dir / "config"
    claude_dir = home / ".claude"
    codex_dir = home / ".codex"

    has_gemini_cli = is_real_home and (
        _has_cli_binary("gemini")
        or _has_cli_binary("agy", [gemini_dir / "bin" / "agy.exe", gemini_dir / "bin" / "agy"])
    )
    has_claude_cli = is_real_home and _has_cli_binary("claude")
    has_codex_cli = is_real_home and _has_cli_binary(
        "codex", [codex_dir / ".sandbox-bin" / "codex.exe"]
    )

    targets = {
        # Always populate ~/.agents/skills (universal standard read natively by Antigravity, Gemini CLI & Codex
        # without triggering duplicate skill-conflict warnings in Gemini CLI / Antigravity)
        "global_agents": _sync_root(
            home / ".agents" / "skills",
            bundled,
            backup_dir=bdir,
            enabled=True,
        ),
        "claude": _sync_root(
            claude_dir / "skills",
            bundled,
            backup_dir=bdir,
            enabled=force_all_roots
            or claude_dir.exists()
            or (home / ".claude.json").exists()
            or has_claude_cli,
        ),
        "codex": _sync_root(
            codex_dir / "skills",
            bundled,
            backup_dir=bdir,
            enabled=force_all_roots or codex_dir.exists() or has_codex_cli,
        ),
    }

    return {
        "bundled_count": len(bundled),
        "skills": [b["folder"] for b in bundled],
        "targets": targets,
    }


def _root_has_all_bundled(root: Path, bundled: list[dict[str, Any]]) -> bool:
    if not bundled or not root.exists():
        return False
    for item in bundled:
        target = root / item["folder"] / "SKILL.md"
        if not target.exists():
            return False
        existing = target.read_text(encoding="utf-8", errors="replace")
        if compute_skill_hash(existing) != item["hash"]:
            return False
        for relative, (_, digest) in item["resources"].items():
            resource = target.parent / relative
            if not resource.is_file() or compute_skill_hash(resource.read_text(encoding="utf-8", errors="replace")) != digest:
                return False
    return True


def inspect_provider_skills(
    provider: str,
    *,
    home_dir: Path | None = None,
    source_dir: Path | None = None,
) -> str:
    """Return 'active' if all bundled economy skills are hash-synced for the provider."""
    home = Path(home_dir) if home_dir else get_user_home()
    bundled = list_bundled_skills(source_dir)
    if not bundled:
        return "pending"

    global_agents_ok = _root_has_all_bundled(home / ".agents" / "skills", bundled)

    if provider == "gemini":
        # Both Antigravity and Gemini CLI natively load ~/.agents/skills without conflict warnings
        return "active" if global_agents_ok else "pending"

    if provider == "claude":
        cl_ok = _root_has_all_bundled(home / ".claude" / "skills", bundled)
        return "active" if cl_ok else "pending"

    if provider == "codex":
        cx_ok = _root_has_all_bundled(home / ".codex" / "skills", bundled)
        return "active" if (global_agents_ok and cx_ok) else "pending"

    return "pending"


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Propaga todas as skills de economia de tokens/contexto (.agents/skills) para todos os CLIs."
    )
    parser.add_argument("--home", type=Path, default=None, help="Override do diretório home.")
    parser.add_argument("--source", type=Path, default=None, help="Diretório fonte de skills.")
    parser.add_argument("--backup-dir", type=Path, default=None, help="Diretório para backups.")
    parser.add_argument(
        "--force-all-roots",
        action="store_true",
        help="Cria e sincroniza skills mesmo para CLIs ainda sem pasta de configuração.",
    )
    args = parser.parse_args()

    report = sync_all_skills(
        home_dir=args.home,
        source_dir=args.source,
        backup_dir=args.backup_dir,
        force_all_roots=args.force_all_roots,
    )
    print(json.dumps(report, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
