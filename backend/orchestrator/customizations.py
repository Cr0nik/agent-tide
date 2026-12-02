"""Local customizations discovery (Skills, MCP servers, Rules & Hooks) and Git branch inspector.

Zero hardcoded user paths: resolves everything dynamically via Path.home() and target project_dir.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any

import tomlkit
import yaml

from backend.paths import get_bundled_skills_dir, get_master_rules_path, get_user_home
from backend.scripts.sync_rules import compute_rules_hash, inspect_rule_file
from backend.scripts.sync_skills import compute_skill_hash, list_bundled_skills

FRONTMATTER_RE = re.compile(r"^---\s*\n(.*?)\n---\s*\n", re.DOTALL)
_SECRET_FLAG_RE = re.compile(r"^--?(?:api[-_]?key|token|secret|password|auth[-_]?token|key)$", re.I)
_SECRET_ASSIGN_RE = re.compile(r"^(--?[\w-]*(?:key|token|secret|password)[\w-]*=)(.+)$", re.I)


def _redact_mcp_args(args: list[Any] | None) -> str:
    """Render MCP CLI args while masking sensitive API keys/tokens before exposing in UI."""
    redacted: list[str] = []
    mask_next = False
    for raw in args or []:
        token = str(raw)
        if mask_next:
            redacted.append("••••")
            mask_next = False
            continue
        if _SECRET_FLAG_RE.match(token):
            redacted.append(token)
            mask_next = True
            continue
        assign = _SECRET_ASSIGN_RE.match(token)
        if assign:
            redacted.append(f"{assign.group(1)}••••")
            continue
        redacted.append(token)
    return " ".join(redacted)[:140]


def _parse_skill_frontmatter(skill_md: Path) -> tuple[str, str]:
    text = skill_md.read_text(encoding="utf-8", errors="replace")
    name = skill_md.parent.name
    desc = ""
    m = FRONTMATTER_RE.match(text)
    if m:
        block = m.group(1)
        parsed: Any = None
        try:
            parsed = yaml.safe_load(block)
        except Exception:
            parsed = None
        if isinstance(parsed, dict):
            if parsed.get("name"):
                name = str(parsed["name"]).strip()
            if parsed.get("description"):
                desc = " ".join(str(parsed["description"]).split())
        else:
            for line in block.splitlines():
                if line.lower().startswith("name:"):
                    name = line.split(":", 1)[1].strip().strip('"\'')
                elif line.lower().startswith("description:"):
                    val = line.split(":", 1)[1].strip().strip('"\'')
                    if val not in {">", ">-", "|", "|-"}:
                        desc = val
    if not desc:
        for line in text.splitlines():
            clean = line.strip().lstrip("# ").strip()
            if clean and not clean.startswith("---"):
                desc = clean[:180]
                break
    return name, desc


def _skill_roots(home: Path, project_dir: Path | None = None) -> list[tuple[str, Path]]:
    roots: list[tuple[str, Path]] = [
        ("Agent Tide (Git)", get_bundled_skills_dir()),
        ("Global Agents", home / ".agents" / "skills"),
        ("Antigravity Global", home / ".gemini" / "config" / "skills"),
        ("Gemini", home / ".gemini" / "skills"),
        ("Claude Code", home / ".claude" / "skills"),
        ("Codex", home / ".codex" / "skills"),
        ("Antigravity Built-in", home / ".gemini" / "antigravity" / "builtin" / "skills"),
    ]
    if project_dir and project_dir.exists():
        roots.extend(
            [
                ("Workspace (.agents)", project_dir / ".agents" / "skills"),
                ("Workspace (.agent)", project_dir / ".agent" / "skills"),
                ("Workspace (.gemini)", project_dir / ".gemini" / "skills"),
                ("Workspace (.claude)", project_dir / ".claude" / "skills"),
            ]
        )
    return roots


def discover_skills(
    home_dir: Path | None = None, project_dir: str | Path | None = None
) -> list[dict[str, Any]]:
    home = Path(home_dir) if home_dir else get_user_home()
    proj = Path(project_dir) if project_dir else None
    bundled_folders = {b["folder"] for b in list_bundled_skills()}
    skills_by_key: dict[tuple[str, str], dict[str, Any]] = {}
    seen_paths: set[str] = set()

    for source, root in _skill_roots(home, proj):
        if not root.exists():
            continue
        for child in sorted(root.iterdir()):
            if not child.is_dir() or child.name.startswith("."):
                continue
            skill_md = child / "SKILL.md"
            if not skill_md.exists():
                continue
            resolved = str(skill_md.resolve())
            if resolved in seen_paths:
                continue
            seen_paths.add(resolved)
            text = skill_md.read_text(encoding="utf-8", errors="replace")
            content_hash = compute_skill_hash(text)
            name, desc = _parse_skill_frontmatter(skill_md)
            dedup_key = (name.lower(), content_hash)
            if dedup_key in skills_by_key:
                entry = skills_by_key[dedup_key]
                if source not in entry["surfaces"]:
                    entry["surfaces"].append(source)
                continue
            skills_by_key[dedup_key] = {
                "id": f"{source.lower().replace(' ', '-')}:{child.name}",
                "name": name,
                "folder": child.name,
                "source": source,
                "surfaces": [source],
                "is_economy_core": child.name in bundled_folders,
                "description": desc,
                "path": resolved,
            }

    return sorted(
        skills_by_key.values(),
        key=lambda x: (not x["is_economy_core"], x["name"].lower()),
    )


def read_skill_content(
    skill_path: str,
    *,
    home_dir: Path | None = None,
    project_dir: str | Path | None = None,
) -> dict[str, Any] | None:
    """Safely read a SKILL.md only if it resides inside an authorized skill root."""
    home = Path(home_dir) if home_dir else get_user_home()
    proj = Path(project_dir) if project_dir else None
    target = Path(skill_path).resolve()
    if target.name != "SKILL.md" or not target.exists():
        return None
    allowed_roots = [r.resolve() for _, r in _skill_roots(home, proj) if r.exists()]
    if not any(target.is_relative_to(r) for r in allowed_roots):
        return None
    name, desc = _parse_skill_frontmatter(target)
    return {
        "name": name,
        "description": desc,
        "path": str(target),
        "content": target.read_text(encoding="utf-8", errors="replace"),
    }


def _safe_json(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except Exception:
        return {}


def discover_mcps(home_dir: Path | None = None) -> list[dict[str, Any]]:
    """Aggregate real MCP server definitions across Antigravity, Gemini CLI, Claude, and Codex."""
    home = Path(home_dir) if home_dir else get_user_home()
    merged: dict[str, dict[str, Any]] = {}

    def _add(name: str, surface: str, command: str, args: list[Any] | None = None) -> None:
        entry = merged.setdefault(
            name,
            {
                "name": name,
                "surfaces": [],
                "command": command,
                "args_preview": _redact_mcp_args(args),
                "is_economy_core": name in {"handoff", "codegraph", "context-mode", "playwright"},
            },
        )
        if surface not in entry["surfaces"]:
            entry["surfaces"].append(surface)

    # 1. Antigravity
    ag = (_safe_json(home / ".gemini" / "config" / "mcp_config.json").get("mcpServers") or {})
    for name, cfg in ag.items():
        if isinstance(cfg, dict):
            _add(name, "Antigravity", str(cfg.get("command", "")), cfg.get("args"))

    # 2. Gemini CLI
    gm = (_safe_json(home / ".gemini" / "settings.json").get("mcpServers") or {})
    for name, cfg in gm.items():
        if isinstance(cfg, dict):
            _add(name, "Gemini CLI", str(cfg.get("command", "")), cfg.get("args"))

    # 3. Claude Code
    cl = (_safe_json(home / ".claude.json").get("mcpServers") or {})
    for name, cfg in cl.items():
        if isinstance(cfg, dict):
            _add(name, "Claude Code", str(cfg.get("command", "")), cfg.get("args"))

    # 4. Codex CLI
    codex_toml = home / ".codex" / "config.toml"
    if codex_toml.exists():
        try:
            doc = tomlkit.parse(codex_toml.read_text(encoding="utf-8"))
            for name, cfg in (doc.get("mcp_servers") or {}).items():
                if isinstance(cfg, dict):
                    _add(str(name), "Codex CLI", str(cfg.get("command", "")), list(cfg.get("args") or []))
        except Exception:
            pass

    return sorted(merged.values(), key=lambda x: (not x["is_economy_core"], x["name"]))


def discover_rules_and_hooks(
    home_dir: Path | None = None, project_dir: str | Path | None = None
) -> dict[str, Any]:
    home = Path(home_dir) if home_dir else get_user_home()
    rules_path = get_master_rules_path()
    rules_text = rules_path.read_text(encoding="utf-8") if rules_path.exists() else ""
    digest = compute_rules_hash(rules_text) if rules_text else ""

    targets = {
        "gemini": inspect_rule_file(home / ".gemini" / "GEMINI.md", digest),
        "claude": inspect_rule_file(home / ".claude" / "CLAUDE.md", digest),
        "codex": inspect_rule_file(home / ".codex" / "AGENTS.md", digest),
    }
    if project_dir:
        targets["workspace"] = inspect_rule_file(Path(project_dir) / "AGENTS.md", digest)

    hooks_list: list[dict[str, str]] = []
    # Antigravity hooks
    ag_hooks = _safe_json(home / ".gemini" / "config" / "hooks.json")
    for k, v in ag_hooks.items():
        hooks_list.append({"surface": "Antigravity", "name": k, "events": ", ".join(v.keys()) if isinstance(v, dict) else "hook"})

    # Gemini CLI hooks
    gm_hooks = (_safe_json(home / ".gemini" / "settings.json").get("hooks") or {})
    for ev, groups in gm_hooks.items():
        if groups:
            hooks_list.append({"surface": "Gemini CLI", "name": ev, "events": f"{len(groups)} grupo(s)"})

    # Claude Code hooks
    cl_hooks = (_safe_json(home / ".claude" / "settings.json").get("hooks") or {})
    for ev, groups in cl_hooks.items():
        if groups:
            hooks_list.append({"surface": "Claude Code", "name": ev, "events": f"{len(groups)} grupo(s)"})

    # Codex hooks
    cx_hooks = (_safe_json(home / ".codex" / "hooks.json").get("hooks") or {})
    for ev, groups in cx_hooks.items():
        if groups:
            hooks_list.append({"surface": "Codex CLI", "name": ev, "events": f"{len(groups)} grupo(s)"})

    return {
        "master_rules_hash": digest,
        "master_rules_markdown": rules_text,
        "targets": targets,
        "hooks": hooks_list,
    }


def inspect_git_branches(project_dir: str | Path) -> dict[str, Any]:
    p = Path(project_dir)
    if not p.exists():
        return {"is_git_repo": False, "project_name": p.name, "current_branch": "", "branches": [], "dirty": False}

    git = shutil.which("git") or "git"

    def _run(args: list[str]) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [git, *args],
            cwd=str(p),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=10,
            shell=False,
        )

    check = _run(["rev-parse", "--is-inside-work-tree"])
    if check.returncode != 0 or check.stdout.strip().lower() != "true":
        return {"is_git_repo": False, "project_name": p.name, "current_branch": "", "branches": [], "dirty": False}

    cur = _run(["rev-parse", "--abbrev-ref", "HEAD"]).stdout.strip()
    br_res = _run(["branch", "--format=%(refname:short)"])
    branches = [b.strip() for b in br_res.stdout.splitlines() if b.strip()]
    if cur and cur not in branches and cur != "HEAD":
        branches.insert(0, cur)
    dirty = bool(_run(["status", "--porcelain"]).stdout.strip())
    return {
        "is_git_repo": True,
        "project_name": p.name,
        "project_dir": str(p),
        "current_branch": cur,
        "branches": branches,
        "dirty": dirty,
    }


def switch_git_branch(
    project_dir: str | Path, branch_name: str, *, create_new: bool = False
) -> dict[str, Any]:
    info = inspect_git_branches(project_dir)
    if not info["is_git_repo"]:
        return {"ok": False, "error": "Diretório não é um repositório Git."}
    if info["dirty"]:
        return {
            "ok": False,
            "error": "Árvore Git contém alterações pendentes. Faça commit ou stash antes de trocar de branch.",
        }
    clean_name = branch_name.strip()
    if not re.match(r"^[A-Za-z0-9._/-]+$", clean_name):
        return {"ok": False, "error": "Nome de branch inválido."}

    git = shutil.which("git") or "git"
    args = ["checkout", "-b", clean_name] if create_new else ["checkout", clean_name]
    res = subprocess.run(
        [git, *args],
        cwd=str(project_dir),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=15,
        shell=False,
    )
    if res.returncode != 0:
        return {"ok": False, "error": (res.stderr or res.stdout).strip()}
    return {"ok": True, **inspect_git_branches(project_dir)}


def create_git_worktree(
    project_dir: str | Path, branch_name: str
) -> dict[str, Any]:
    """Create an isolated git worktree keeping the user's main checkout untouched."""
    info = inspect_git_branches(project_dir)
    if not info["is_git_repo"]:
        return {"ok": False, "error": "Diretório não é um repositório Git."}
    clean_branch = branch_name.strip()
    if not re.match(r"^[A-Za-z0-9._/-]+$", clean_branch):
        return {"ok": False, "error": "Nome de branch inválido para worktree."}

    repo_root = Path(project_dir).resolve()
    safe_dir = re.sub(r"[^A-Za-z0-9._-]+", "-", clean_branch).strip("-") or "worktree"
    wt_root = repo_root.parent / f".agent-tide-worktrees" / repo_root.name / safe_dir
    wt_root.parent.mkdir(parents=True, exist_ok=True)

    git = shutil.which("git") or "git"
    exists_branch = clean_branch in info["branches"]
    args = (
        ["worktree", "add", str(wt_root), clean_branch]
        if exists_branch
        else ["worktree", "add", "-b", clean_branch, str(wt_root)]
    )
    res = subprocess.run(
        [git, *args],
        cwd=str(repo_root),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=20,
        shell=False,
    )
    if res.returncode != 0:
        return {"ok": False, "error": (res.stderr or res.stdout).strip()}
    return {
        "ok": True,
        "worktree_path": str(wt_root),
        "branch_name": clean_branch,
        **inspect_git_branches(repo_root),
    }


def discover_local_git_projects(home_dir: Path | None = None, limit: int = 24) -> list[dict[str, str]]:
    """Fast 1-level discovery of local Git repositories in common user directories."""
    home = Path(home_dir) if home_dir else get_user_home()
    roots = [
        home / "Desktop",
        home / "Documents",
        home / "projects",
        home / "Projects",
        home / "dev",
        home / "code",
    ]
    found: list[dict[str, str]] = []
    seen: set[str] = set()
    for base in roots:
        if not base.exists() or not base.is_dir():
            continue
        try:
            for child in sorted(base.iterdir(), key=lambda p: p.name.lower()):
                if not child.is_dir() or child.name.startswith("."):
                    continue
                if (child / ".git").exists():
                    resolved = str(child.resolve())
                    if resolved not in seen:
                        seen.add(resolved)
                        found.append({"name": child.name, "path": resolved})
                        if len(found) >= limit:
                            return found
        except Exception:
            continue
    return found
