"""Self-configuring, zero-manual-download bootstrapper for Agent Tide's token/context economy stack.

Ensures that after `git clone`, any user on Windows, macOS, or Linux gets:
1. Auto-installed tools (only if missing):
   - `@colbymchenry/codegraph` (npm global, fallback to repo-local `data/tools`)
   - `context-mode` (npm global, fallback to repo-local `data/tools`)
   - `rtk` (`rtk-ai/rtk` via winget/brew, fallback to official GitHub Releases binary in `~/.local/bin`)
2. Unified `MASTER_RULES.md` synced safely by hash to Gemini, Claude, Codex, and workspace `AGENTS.md`.
3. All git-tracked economy skills (`.agents/skills/*/SKILL.md`) propagated to every global CLI skill root.
4. MCP servers (`handoff`, `codegraph`, `context-mode`) and RTK hooks registered across all detected CLIs.
5. `.codegraph/codegraph.db` index initialized automatically when absent.
"""

from __future__ import annotations

import argparse
import io
import json
import os
import platform
import shutil
import stat
import subprocess
import sys
import tarfile
import urllib.request
import zipfile
from pathlib import Path
from typing import Any

_REPO_ROOT = Path(__file__).resolve().parent.parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from backend.paths import get_backup_dir, get_repo_root, get_tools_dir, get_user_home
from backend.scripts.register_stack import (
    register_all_stacks,
    resolve_executable,
    resolve_npm_tool_executable,
    resolve_rtk_executable,
)
from backend.scripts.sync_rules import sync_all_rules
from backend.scripts.sync_skills import sync_all_skills

CODEGRAPH_NPM_PACKAGE = "@colbymchenry/codegraph"
CONTEXT_MODE_NPM_PACKAGE = "context-mode"
PLAYWRIGHT_MCP_NPM_PACKAGE = "@playwright/mcp"
RTK_WINGET_ID = "rtk-ai.rtk"
RTK_RELEASES_API = "https://api.github.com/repos/rtk-ai/rtk/releases/latest"


def _run_cmd(cmd: list[str], *, timeout: int = 180, cwd: Path | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        cmd,
        cwd=str(cwd) if cwd else None,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
        shell=False,
    )


def _prepend_process_path(directory: Path) -> None:
    dir_str = str(directory)
    current = os.environ.get("PATH", "")
    parts = current.split(os.pathsep) if current else []
    if dir_str.lower() not in {p.lower() for p in parts}:
        os.environ["PATH"] = f"{dir_str}{os.pathsep}{current}" if current else dir_str


def _ensure_windows_user_path(directory: Path) -> bool:
    """Append directory to HKCU\\Environment\\Path on Windows if absent (non-fatal)."""
    if platform.system().lower() != "windows":
        return False
    try:
        import winreg

        target = str(directory)
        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            "Environment",
            0,
            winreg.KEY_READ | winreg.KEY_SET_VALUE,
        ) as key:
            try:
                existing, reg_type = winreg.QueryValueEx(key, "Path")
            except FileNotFoundError:
                existing, reg_type = "", winreg.REG_EXPAND_SZ
            entries = [p for p in str(existing).split(";") if p.strip()]
            if any(p.strip().rstrip("\\").lower() == target.rstrip("\\").lower() for p in entries):
                return False
            entries.append(target)
            winreg.SetValueEx(key, "Path", 0, reg_type, ";".join(entries))
            return True
    except Exception:
        return False


def ensure_npm_tool(
    tool_name: str,
    npm_package: str,
    *,
    home_dir: Path | None = None,
    tools_dir: Path | None = None,
    allow_install: bool = True,
) -> dict[str, Any]:
    """Ensure an npm-distributed CLI tool is available, auto-installing globally or into repo-local `data/tools`."""
    home = Path(home_dir) if home_dir else get_user_home()
    tdir = Path(tools_dir) if tools_dir else get_tools_dir()

    existing = resolve_npm_tool_executable(tool_name, home_dir=home, tools_dir=tdir)
    if existing:
        return {"tool": tool_name, "package": npm_package, "status": "already_installed", "binary": existing}

    if not allow_install:
        return {"tool": tool_name, "package": npm_package, "status": "missing_skipped", "binary": None}

    npm_bin = resolve_executable("npm")
    if not npm_bin:
        return {
            "tool": tool_name,
            "package": npm_package,
            "status": "failed",
            "binary": None,
            "error": "npm não encontrado no PATH.",
        }

    # 1. Try global install first so standalone CLI sessions also find it directly
    try:
        proc = _run_cmd([npm_bin, "install", "-g", "--no-audit", "--no-fund", npm_package], timeout=240)
        if proc.returncode == 0:
            found = resolve_npm_tool_executable(tool_name, home_dir=home, tools_dir=tdir)
            if found:
                return {
                    "tool": tool_name,
                    "package": npm_package,
                    "status": "installed_global",
                    "binary": found,
                }
        global_err = (proc.stderr or proc.stdout or "").strip()[:300]
    except Exception as exc:
        global_err = str(exc)

    # 2. Fallback: install into repo-local `data/tools` (zero admin/sudo permissions needed)
    try:
        tdir.mkdir(parents=True, exist_ok=True)
        proc_local = _run_cmd(
            [npm_bin, "install", "--prefix", str(tdir), "--no-audit", "--no-fund", npm_package],
            timeout=240,
        )
        found_local = resolve_npm_tool_executable(tool_name, home_dir=home, tools_dir=tdir)
        if proc_local.returncode == 0 and found_local:
            return {
                "tool": tool_name,
                "package": npm_package,
                "status": "installed_local",
                "binary": found_local,
            }
        local_err = (proc_local.stderr or proc_local.stdout or "").strip()[:300]
        return {
            "tool": tool_name,
            "package": npm_package,
            "status": "failed",
            "binary": None,
            "error": f"global: {global_err} | local: {local_err}",
        }
    except Exception as exc:
        return {
            "tool": tool_name,
            "package": npm_package,
            "status": "failed",
            "binary": None,
            "error": f"global: {global_err} | local: {exc}",
        }


def _select_rtk_release_asset(assets: list[dict[str, Any]]) -> dict[str, Any] | None:
    """Match the verified official `rtk-ai/rtk` GitHub release archive for current OS & architecture."""
    sys_name = platform.system().lower()
    arch = platform.machine().lower()
    is_arm = arch in {"arm64", "aarch64"}

    if sys_name == "windows":
        preferred = ["rtk-x86_64-pc-windows-msvc.zip"]
    elif sys_name == "darwin":
        preferred = (
            ["rtk-aarch64-apple-darwin.tar.gz", "rtk-x86_64-apple-darwin.tar.gz"]
            if is_arm
            else ["rtk-x86_64-apple-darwin.tar.gz"]
        )
    else:
        preferred = (
            ["rtk-aarch64-unknown-linux-musl.tar.gz", "rtk-aarch64-unknown-linux-gnu.tar.gz"]
            if is_arm
            else ["rtk-x86_64-unknown-linux-musl.tar.gz"]
        )

    by_name = {str(a.get("name", "")): a for a in assets if isinstance(a, dict)}
    for name in preferred:
        if name in by_name and by_name[name].get("browser_download_url"):
            return by_name[name]
    return None


def _download_rtk_from_github(dest_dir: Path) -> Path | None:
    """Download official pre-built `rtk` binary from GitHub Releases into `dest_dir`."""
    req = urllib.request.Request(
        RTK_RELEASES_API,
        headers={"Accept": "application/vnd.github+json", "User-Agent": "agent-tide-bootstrap"},
    )
    with urllib.request.urlopen(req, timeout=20) as resp:
        release = json.loads(resp.read().decode("utf-8"))

    asset = _select_rtk_release_asset(release.get("assets") or [])
    if not asset:
        return None

    url = str(asset["browser_download_url"])
    asset_name = str(asset["name"])
    dl_req = urllib.request.Request(url, headers={"User-Agent": "agent-tide-bootstrap"})
    with urllib.request.urlopen(dl_req, timeout=60) as resp:
        raw = resp.read()

    dest_dir.mkdir(parents=True, exist_ok=True)
    is_win = platform.system().lower() == "windows"
    bin_name = "rtk.exe" if is_win else "rtk"
    target = dest_dir / bin_name

    if asset_name.endswith(".zip"):
        with zipfile.ZipFile(io.BytesIO(raw)) as zf:
            member = next(
                (m for m in zf.namelist() if Path(m).name.lower() == bin_name.lower()),
                None,
            )
            if not member:
                return None
            target.write_bytes(zf.read(member))
    elif asset_name.endswith((".tar.gz", ".tgz")):
        with tarfile.open(fileobj=io.BytesIO(raw), mode="r:gz") as tf:
            member = next(
                (m for m in tf.getmembers() if m.isfile() and Path(m.name).name == bin_name),
                None,
            )
            if not member:
                return None
            extracted = tf.extractfile(member)
            if not extracted:
                return None
            target.write_bytes(extracted.read())
    else:
        return None

    if not is_win:
        target.chmod(target.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return target if target.exists() else None


def ensure_rtk(
    *,
    home_dir: Path | None = None,
    tools_dir: Path | None = None,
    allow_install: bool = True,
) -> dict[str, Any]:
    """Ensure RTK (`rtk-ai/rtk`) binary is available, auto-installing via package manager or GitHub Release."""
    is_real_home = home_dir is None
    home = Path(home_dir) if home_dir else get_user_home()
    tdir = Path(tools_dir) if tools_dir else get_tools_dir()

    existing = resolve_rtk_executable(home_dir=home, tools_dir=tdir)
    if existing:
        _prepend_process_path(Path(existing).parent)
        return {"tool": "rtk", "status": "already_installed", "binary": existing}

    if not allow_install:
        return {"tool": "rtk", "status": "missing_skipped", "binary": None}

    sys_name = platform.system().lower()
    errors: list[str] = []

    # 1. Native package manager (winget on Windows, brew on macOS/Linux)
    if sys_name == "windows":
        winget = resolve_executable("winget")
        if winget:
            try:
                proc = _run_cmd(
                    [
                        winget,
                        "install",
                        "--id",
                        RTK_WINGET_ID,
                        "-e",
                        "--accept-source-agreements",
                        "--accept-package-agreements",
                        "--silent",
                    ],
                    timeout=180,
                )
                found = resolve_rtk_executable(home_dir=home, tools_dir=tdir)
                if proc.returncode == 0 and found:
                    _prepend_process_path(Path(found).parent)
                    return {"tool": "rtk", "status": "installed_winget", "binary": found}
                errors.append(f"winget rc={proc.returncode}")
            except Exception as exc:
                errors.append(f"winget: {exc}")
    else:
        brew = resolve_executable("brew")
        if brew:
            try:
                proc = _run_cmd([brew, "install", "rtk"], timeout=180)
                found = resolve_rtk_executable(home_dir=home, tools_dir=tdir)
                if proc.returncode == 0 and found:
                    _prepend_process_path(Path(found).parent)
                    return {"tool": "rtk", "status": "installed_brew", "binary": found}
                errors.append(f"brew rc={proc.returncode}")
            except Exception as exc:
                errors.append(f"brew: {exc}")

    # 2. Direct official GitHub Release binary into ~/.local/bin (works with zero external installers)
    dest_dir = home / ".local" / "bin"
    try:
        downloaded = _download_rtk_from_github(dest_dir)
        if downloaded:
            _prepend_process_path(dest_dir)
            if is_real_home and sys_name == "windows":
                _ensure_windows_user_path(dest_dir)
            return {
                "tool": "rtk",
                "status": "installed_github_release",
                "binary": str(downloaded),
            }
        errors.append("github release asset não encontrado para esta arquitetura")
    except Exception as exc:
        errors.append(f"github release: {exc}")

    return {
        "tool": "rtk",
        "status": "failed",
        "binary": None,
        "error": " | ".join(errors) if errors else "falha ao instalar rtk",
    }


def ensure_codegraph_index(
    workspace_dir: Path | None,
    *,
    home_dir: Path | None = None,
    tools_dir: Path | None = None,
) -> dict[str, Any]:
    """Ensure `.codegraph/codegraph.db` exists for the workspace using `codegraph init -y`."""
    if not workspace_dir:
        return {"status": "skipped_no_workspace"}
    ws = Path(workspace_dir)
    if not ws.exists():
        return {"status": "skipped_missing_workspace"}

    db_file = ws / ".codegraph" / "codegraph.db"
    if db_file.exists():
        return {"status": "already_indexed", "path": str(db_file)}

    cg_bin = resolve_npm_tool_executable("codegraph", home_dir=home_dir, tools_dir=tools_dir)
    if not cg_bin:
        return {"status": "skipped_no_binary"}

    try:
        is_win = platform.system().lower() == "windows"
        cmd = (
            ["cmd", "/c", cg_bin, "init", "-y", str(ws)]
            if (is_win and cg_bin.lower().endswith((".cmd", ".bat")))
            else [cg_bin, "init", "-y", str(ws)]
        )
        proc = _run_cmd(cmd, timeout=180, cwd=ws)
        if proc.returncode == 0 and db_file.exists():
            return {"status": "indexed", "path": str(db_file)}
        return {
            "status": "failed",
            "error": (proc.stderr or proc.stdout or f"rc={proc.returncode}").strip()[:300],
        }
    except Exception as exc:
        return {"status": "failed", "error": str(exc)}


def bootstrap_economy(
    *,
    home_dir: Path | None = None,
    workspace_dir: Path | None = None,
    backup_dir: Path | None = None,
    tools_dir: Path | None = None,
    install_missing: bool = True,
    fix_gemini_oauth: bool = False,
    index_workspace: bool = True,
    force_all_skill_roots: bool = False,
) -> dict[str, Any]:
    """Run full self-configuring token/context economy bootstrap idempotently."""
    home = Path(home_dir) if home_dir else get_user_home()
    ws = Path(workspace_dir) if workspace_dir else get_repo_root()
    bdir = Path(backup_dir) if backup_dir else get_backup_dir()
    tdir = Path(tools_dir) if tools_dir else get_tools_dir()

    tools = {
        "codegraph": ensure_npm_tool(
            "codegraph",
            CODEGRAPH_NPM_PACKAGE,
            home_dir=home,
            tools_dir=tdir,
            allow_install=install_missing,
        ),
        "context-mode": ensure_npm_tool(
            "context-mode",
            CONTEXT_MODE_NPM_PACKAGE,
            home_dir=home,
            tools_dir=tdir,
            allow_install=install_missing,
        ),
        "playwright-mcp": ensure_npm_tool(
            "playwright-mcp",
            PLAYWRIGHT_MCP_NPM_PACKAGE,
            home_dir=home,
            tools_dir=tdir,
            allow_install=install_missing,
        ),
        "rtk": ensure_rtk(
            home_dir=home_dir,  # preserve None vs override semantics for Windows PATH persistence
            tools_dir=tdir,
            allow_install=install_missing,
        ),
    }

    rules = sync_all_rules(
        home_dir=home_dir,
        workspace_dir=ws,
        backup_dir=bdir / "rules",
    )
    skills = sync_all_skills(
        home_dir=home_dir,
        backup_dir=bdir / "skills",
        force_all_roots=force_all_skill_roots,
    )
    stack = register_all_stacks(
        home_dir=home_dir,
        backup_dir=bdir / "stack",
        tools_dir=tdir,
        fix_gemini_oauth=fix_gemini_oauth,
    )
    index = (
        ensure_codegraph_index(ws, home_dir=home, tools_dir=tdir)
        if index_workspace
        else {"status": "skipped"}
    )

    return {
        "tools": tools,
        "rules": rules,
        "skills": skills,
        "stack": stack,
        "codegraph_index": index,
    }


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Auto-configura toda a stack de economia de tokens/contexto (ferramentas, skills, regras, MCPs, hooks e índice CodeGraph)."
    )
    parser.add_argument("--home", type=Path, default=None, help="Override do diretório home.")
    parser.add_argument("--workspace", type=Path, default=None, help="Diretório do workspace/repositório.")
    parser.add_argument("--backup-dir", type=Path, default=None, help="Diretório para backups.")
    parser.add_argument("--tools-dir", type=Path, default=None, help="Diretório local de fallback para ferramentas.")
    parser.add_argument(
        "--no-install",
        action="store_true",
        help="Não instala binários ausentes (apenas sincroniza regras, skills, MCPs e hooks).",
    )
    parser.add_argument(
        "--fix-gemini-oauth",
        action="store_true",
        help="Altera security.auth.selectedType em ~/.gemini/settings.json para oauth-personal.",
    )
    parser.add_argument(
        "--skip-index",
        action="store_true",
        help="Pula a criação automática do índice .codegraph/codegraph.db.",
    )
    parser.add_argument(
        "--force-all-skill-roots",
        action="store_true",
        help="Cria pastas de skills mesmo para CLIs ainda sem diretório local.",
    )
    args = parser.parse_args()

    report = bootstrap_economy(
        home_dir=args.home,
        workspace_dir=args.workspace,
        backup_dir=args.backup_dir,
        tools_dir=args.tools_dir,
        install_missing=not args.no_install,
        fix_gemini_oauth=args.fix_gemini_oauth,
        index_workspace=not args.skip_index,
        force_all_skill_roots=args.force_all_skill_roots,
    )
    print(json.dumps(report, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
