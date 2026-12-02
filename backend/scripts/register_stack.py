"""Propagate Agent Tide's unified token-economy stack (MCPs + RTK hooks) across all CLIs.

Performs safe non-destructive merges with timestamped backups, resolves all paths
dynamically (zero hardcoded user paths), preserves existing Antigravity/tokless
entries intact, and checks real Codex hook support before registering hooks.
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import shutil
import subprocess
import sys
import time
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path
from typing import Any

import tomlkit

_REPO_ROOT = Path(__file__).resolve().parent.parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from backend.paths import (
    get_backup_dir,
    get_data_dir,
    get_handoff_server_path,
    get_master_rules_path,
    get_tools_dir,
    get_user_home,
    get_venv_python,
)
from backend.scripts.sync_rules import compute_rules_hash, inspect_rule_file
from backend.scripts.sync_skills import inspect_provider_skills


def resolve_executable(name: str, extra_candidates: list[Path] | None = None) -> str | None:
    """Resolve CLI executable safely on Windows (preferring .exe/.cmd/.bat over POSIX shims)."""
    is_win = platform.system().lower() == "windows"
    if is_win:
        for ext in (".exe", ".cmd", ".bat"):
            found = shutil.which(f"{name}{ext}")
            if found:
                return found
    found = shutil.which(name)
    if found:
        p = Path(found)
        if is_win and p.suffix == "":
            for ext in (".exe", ".cmd", ".bat"):
                sibling = p.with_suffix(ext)
                if sibling.exists():
                    return str(sibling)
        return found
    for cand in extra_candidates or []:
        if cand.exists():
            return str(cand)
    return None


def resolve_agy_executable(
    home_dir: Path | None = None,
    env: dict[str, str] | None = None,
) -> str | None:
    """Resolve Antigravity CLI (`agy`) across PATH and standard Windows/macOS/Linux install paths."""
    home = Path(home_dir) if home_dir else get_user_home()
    source_env = os.environ if env is None else env
    is_win = platform.system().lower() == "windows"
    candidates: list[Path] = []
    if is_win:
        local_appdata = source_env.get("LOCALAPPDATA") or os.environ.get("LOCALAPPDATA")
        candidates.extend(
            [
                home / ".gemini" / "bin" / "agy.exe",
                home / ".gemini" / "antigravity" / "bin" / "agy.exe",
                home / ".gemini" / "antigravity-cli" / "agy.exe",
                home / ".local" / "bin" / "agy.exe",
            ]
        )
        if local_appdata:
            ag_root = Path(local_appdata) / "Programs" / "Antigravity"
            candidates.extend(
                [
                    ag_root / "bin" / "agy.exe",
                    ag_root / "resources" / "bin" / "agy.exe",
                    ag_root / "resources" / "app" / "bin" / "agy.exe",
                ]
            )
    else:
        candidates.extend(
            [
                home / ".gemini" / "bin" / "agy",
                home / ".gemini" / "antigravity" / "bin" / "agy",
                home / ".gemini" / "antigravity-cli" / "agy",
                home / ".local" / "bin" / "agy",
                Path("/opt/homebrew/bin/agy"),
                Path("/usr/local/bin/agy"),
                Path("/usr/bin/agy"),
                Path("/Applications/Antigravity.app/Contents/Resources/app/bin/agy"),
                Path("/Applications/Antigravity.app/Contents/Resources/bin/agy"),
            ]
        )
    # Prefer home-local installation first, then PATH, then system-wide fallbacks.
    for cand in candidates[:4]:
        if cand.exists():
            return str(cand)
    return resolve_executable("agy", extra_candidates=candidates)


@lru_cache(maxsize=1)
def _registered_codex_executable(_minute: int) -> Path | None:
    """Find Codex Desktop even when a GUI launcher omits it from PATH."""
    system_root = os.environ.get("SystemRoot")
    if not system_root:
        return None
    powershell = Path(system_root) / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe"
    try:
        package = subprocess.run(
            [
                str(powershell), "-NoProfile", "-NonInteractive", "-Command",
                "Get-AppxPackage -Name OpenAI.Codex -ErrorAction Stop | "
                "Sort-Object Version -Descending | Select-Object -ExpandProperty InstallLocation",
            ],
            capture_output=True, text=True, encoding="utf-8", errors="replace", check=True,
            timeout=5, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except (OSError, subprocess.SubprocessError):
        return None

    for location in package.stdout.splitlines():
        if location.strip():
            executable = Path(location.strip()) / "app" / "resources" / "codex.exe"
            if executable.is_file():
                return executable
    return None


def resolve_codex_executable(home_dir: Path | None = None) -> str | None:
    home = Path(home_dir) if home_dir else get_user_home()
    is_win = platform.system().lower() == "windows"
    candidates: list[Path] = []
    if is_win:
        sandbox_exe = home / ".codex" / ".sandbox-bin" / "codex.exe"
        if home == get_user_home():
            path_exe = resolve_executable("codex")
            if path_exe and Path(path_exe) != sandbox_exe:
                return path_exe
            desktop_exe = _registered_codex_executable(int(time.monotonic() // 60))
            if desktop_exe and desktop_exe.is_file():
                return str(desktop_exe)
        appdata = os.environ.get("APPDATA")
        candidates.append(sandbox_exe)
        if appdata:
            candidates.append(Path(appdata) / "npm" / "codex.cmd")
        candidates.append(home / "AppData" / "Roaming" / "npm" / "codex.cmd")
    else:
        candidates.extend(
            [
                home / ".codex" / ".sandbox-bin" / "codex",
                home / ".local" / "bin" / "codex",
                home / ".npm-global" / "bin" / "codex",
                Path("/opt/homebrew/bin/codex"),
                Path("/usr/local/bin/codex"),
            ]
        )
    return resolve_executable("codex", extra_candidates=candidates)


def resolve_rtk_executable(
    home_dir: Path | None = None,
    tools_dir: Path | None = None,
) -> str | None:
    """Resolve RTK binary across PATH, ~/.local/bin, WinGet Links, cargo, homebrew, and local tools dir."""
    home = Path(home_dir) if home_dir else get_user_home()
    tdir = Path(tools_dir) if tools_dir else get_tools_dir()
    is_win = platform.system().lower() == "windows"
    candidates: list[Path] = []
    if is_win:
        local_appdata = os.environ.get("LOCALAPPDATA")
        candidates.extend(
            [
                home / ".local" / "bin" / "rtk.exe",
                tdir / "bin" / "rtk.exe",
                home / ".cargo" / "bin" / "rtk.exe",
            ]
        )
        if local_appdata:
            candidates.append(Path(local_appdata) / "Microsoft" / "WinGet" / "Links" / "rtk.exe")
            candidates.append(Path(local_appdata) / "Programs" / "rtk" / "rtk.exe")
    else:
        candidates.extend(
            [
                home / ".local" / "bin" / "rtk",
                tdir / "bin" / "rtk",
                home / ".cargo" / "bin" / "rtk",
                Path("/opt/homebrew/bin/rtk"),
                Path("/usr/local/bin/rtk"),
            ]
        )
    return resolve_executable("rtk", extra_candidates=candidates)


def resolve_npm_tool_executable(
    name: str,
    *,
    home_dir: Path | None = None,
    tools_dir: Path | None = None,
) -> str | None:
    """Resolve a global or repo-local npm CLI binary (e.g. codegraph, context-mode)."""
    home = Path(home_dir) if home_dir else get_user_home()
    tdir = Path(tools_dir) if tools_dir else get_tools_dir()
    is_win = platform.system().lower() == "windows"
    candidates: list[Path] = []
    if is_win:
        appdata = os.environ.get("APPDATA")
        if appdata:
            candidates.append(Path(appdata) / "npm" / f"{name}.cmd")
        candidates.extend(
            [
                home / "AppData" / "Roaming" / "npm" / f"{name}.cmd",
                tdir / "node_modules" / ".bin" / f"{name}.cmd",
            ]
        )
    else:
        candidates.extend(
            [
                tdir / "node_modules" / ".bin" / name,
                home / ".npm-global" / "bin" / name,
                Path("/opt/homebrew/bin") / name,
                Path("/usr/local/bin") / name,
            ]
        )
    return resolve_executable(name, extra_candidates=candidates)


def detect_playwright_browser(home_dir: Path | None = None) -> str | None:
    """Detect an installed Chromium-family system browser so Playwright MCP runs headed without extra downloads."""
    home = Path(home_dir) if home_dir else get_user_home()
    sys_name = platform.system().lower()
    if sys_name == "windows":
        program_files = [
            Path(p)
            for p in (os.environ.get("PROGRAMFILES"), os.environ.get("PROGRAMFILES(X86)"))
            if p
        ]
        local_appdata = os.environ.get("LOCALAPPDATA")
        chrome_paths = [
            *(pf / "Google" / "Chrome" / "Application" / "chrome.exe" for pf in program_files),
            *(
                [Path(local_appdata) / "Google" / "Chrome" / "Application" / "chrome.exe"]
                if local_appdata
                else []
            ),
            home / "AppData" / "Local" / "Google" / "Chrome" / "Application" / "chrome.exe",
        ]
        if any(p.exists() for p in chrome_paths) or shutil.which("chrome"):
            return "chrome"
        edge_paths = [
            *(pf / "Microsoft" / "Edge" / "Application" / "msedge.exe" for pf in program_files),
            home / "AppData" / "Local" / "Microsoft" / "Edge" / "Application" / "msedge.exe",
        ]
        if any(p.exists() for p in edge_paths) or shutil.which("msedge"):
            return "msedge"
        return None
    if sys_name == "darwin":
        if (
            Path("/Applications/Google Chrome.app").exists()
            or (home / "Applications" / "Google Chrome.app").exists()
        ):
            return "chrome"
        if Path("/Applications/Microsoft Edge.app").exists():
            return "msedge"
        return None
    if any(shutil.which(b) for b in ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser")):
        return "chrome"
    if shutil.which("microsoft-edge") or shutil.which("microsoft-edge-stable"):
        return "msedge"
    return None


def _rtk_hook_command(rtk_bin: str, agent: str) -> str:
    """Use short `rtk hook <agent>` when on PATH, or absolute POSIX-safe path if installed outside PATH."""
    if shutil.which("rtk") or shutil.which("rtk.exe"):
        return f"rtk hook {agent}"
    norm = Path(rtk_bin).as_posix()
    if " " in norm:
        return f'"{norm}" hook {agent}'
    return f"{norm} hook {agent}"


def _is_tokless_entry(entry: Any) -> bool:
    if not isinstance(entry, dict):
        return False
    cmd = str(entry.get("command", "")).lower()
    args = " ".join(str(a) for a in (entry.get("args") or [])).lower()
    return "tokless" in cmd or "tokless" in args


def _should_update_mcp_entry(name: str, existing: Any, desired: dict[str, Any]) -> bool:
    """Safely decide whether an MCP entry should be created or repaired without touching healthy/tokless entries."""
    if not isinstance(existing, dict):
        return True
    if _is_tokless_entry(existing):
        return False

    ex_cmd = str(existing.get("command", "")).strip()
    ex_args = [str(a) for a in (existing.get("args") or [])]
    des_cmd = str(desired.get("command", "")).strip()
    des_args = [str(a) for a in (desired.get("args") or [])]

    if not ex_cmd:
        return True

    if name == "handoff":
        des_script = Path(des_args[0]) if des_args else None
        ex_script = Path(ex_args[0]) if ex_args else None
        ex_py = Path(ex_cmd)
        # Only repair if the desired handoff server really exists on disk while the existing one is missing/broken
        if des_script and des_script.exists():
            if not ex_script or not ex_script.exists() or (ex_py.is_absolute() and not ex_py.exists()):
                return True
        return False

    # For codegraph / context-mode / playwright: repair bare or npx fallback commands once a local binary exists
    is_bare_existing = ex_cmd.lower() in {
        name.lower(),
        f"{name.lower()}.cmd",
        f"{name.lower()}.exe",
        "playwright-mcp",
        "playwright-mcp.cmd",
        "npx",
        "npx.cmd",
    } or (
        ex_cmd.lower() == "cmd"
        and len(ex_args) >= 2
        and Path(ex_args[1]).stem.lower() == "npx"
    )
    des_is_resolved = (
        des_cmd.lower() == "cmd"
        and len(des_args) >= 2
        and Path(des_args[1]).stem.lower() != "npx"
    ) or (Path(des_cmd).is_absolute() and Path(des_cmd).stem.lower() != "npx")
    if name == "playwright" and "--output-dir" in des_args and "--output-dir" not in ex_args:
        return True
    if is_bare_existing and des_is_resolved:
        return True
    return False


def _backup_file(target: Path, backup_dir: Path) -> str | None:
    if not target.exists():
        return None
    backup_dir.mkdir(parents=True, exist_ok=True)
    ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    safe = f"{target.parent.name}_{target.name}.{ts}.bak"
    dest = backup_dir / safe
    shutil.copy2(target, dest)
    return str(dest)


def _read_json(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    raw = path.read_text(encoding="utf-8-sig").strip()
    if not raw:
        return {}
    return json.loads(raw)


def _write_json(path: Path, data: dict[str, Any], backup_dir: Path) -> str | None:
    path.parent.mkdir(parents=True, exist_ok=True)
    bak = _backup_file(path, backup_dir)
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return bak


def build_mcp_entries(
    *,
    python_exe: Path | None = None,
    handoff_script: Path | None = None,
    home_dir: Path | None = None,
    tools_dir: Path | None = None,
) -> dict[str, dict[str, Any]]:
    """Build portable stdio MCP definitions for handoff, codegraph, context-mode, and playwright."""
    py = str(python_exe or get_venv_python())
    handoff = str(handoff_script or get_handoff_server_path())
    is_win = platform.system().lower() == "windows"

    codegraph_bin = resolve_npm_tool_executable("codegraph", home_dir=home_dir, tools_dir=tools_dir)
    context_mode_bin = resolve_npm_tool_executable("context-mode", home_dir=home_dir, tools_dir=tools_dir)
    playwright_bin = resolve_npm_tool_executable("playwright-mcp", home_dir=home_dir, tools_dir=tools_dir)
    browser_channel = detect_playwright_browser(home_dir=home_dir)

    pw_output_dir = (Path(tools_dir).parent if tools_dir else get_data_dir()) / "playwright-mcp"
    pw_args: list[str] = []
    if browser_channel:
        pw_args.extend(["--browser", browser_channel])
    pw_args.extend(
        [
            "--isolated",
            "--ignore-https-errors",
            "--caps",
            "vision",
            "--allow-unrestricted-file-access",
            "--output-dir",
            str(pw_output_dir),
            "--viewport-size",
            "1280x800",
            "--timeout-action",
            "10000",
        ]
    )

    def _cmd_spec(bin_path: str | None, fallback_name: str, extra_args: list[str]) -> dict[str, Any]:
        resolved = bin_path or fallback_name
        if is_win and resolved.lower().endswith((".cmd", ".bat")):
            return {
                "command": "cmd",
                "args": ["/c", resolved, *extra_args],
            }
        return {
            "command": resolved,
            "args": list(extra_args),
        }

    playwright_spec = (
        _cmd_spec(playwright_bin, "playwright-mcp", pw_args)
        if playwright_bin
        else _cmd_spec(resolve_executable("npx"), "npx", ["-y", "@playwright/mcp@latest", *pw_args])
    )

    entries: dict[str, dict[str, Any]] = {
        "handoff": {
            "command": py,
            "args": [handoff],
        },
        "codegraph": _cmd_spec(codegraph_bin, "codegraph", ["serve", "--mcp"]),
        "context-mode": _cmd_spec(context_mode_bin, "context-mode", []),
        "playwright": playwright_spec,
    }
    return entries


def check_codex_hooks_support(codex_bin: str | None) -> bool:
    """Verify via `codex features list` whether the installed Codex CLI natively supports hooks."""
    if not codex_bin:
        return False
    try:
        proc = subprocess.run(
            [codex_bin, "features", "list"],
            capture_output=True,
            text=True,
            timeout=10,
            shell=False,
        )
        for line in (proc.stdout or "").splitlines():
            parts = line.split()
            if parts and parts[0] == "hooks" and "true" in parts[-1].lower():
                return True
    except Exception:
        return False
    return False


def _has_rtk_hook_in_entries(entries: Any) -> bool:
    if not isinstance(entries, list):
        return False
    for group in entries:
        if not isinstance(group, dict):
            continue
        for h in group.get("hooks", []):
            if isinstance(h, dict) and "rtk" in str(h.get("command", "")).lower():
                return True
    return False


def _merge_hook_group(
    hooks_dict: dict[str, Any], event_key: str, matcher: str, command: str
) -> bool:
    event_list = hooks_dict.setdefault(event_key, [])
    if not isinstance(event_list, list):
        event_list = []
        hooks_dict[event_key] = event_list
    if _has_rtk_hook_in_entries(event_list):
        return False
    event_list.append(
        {
            "matcher": matcher,
            "hooks": [{"type": "command", "command": command}],
        }
    )
    return True


def _register_antigravity(
    home: Path,
    mcp_entries: dict[str, dict[str, Any]],
    rtk_bin: str | None,
    backup_dir: Path,
) -> dict[str, Any]:
    cfg_dir = home / ".gemini" / "config"
    if not cfg_dir.exists():
        return {"status": "skipped_missing", "changes": []}

    mcp_path = cfg_dir / "mcp_config.json"
    hooks_path = cfg_dir / "hooks.json"
    changes: list[str] = []
    backups: list[str] = []

    # Safe merge into mcp_config.json: NEVER overwrite healthy/tokless entries; only add or repair broken ones
    mcp_data = _read_json(mcp_path)
    servers = mcp_data.setdefault("mcpServers", {})
    mcp_dirty = False
    for name, spec in mcp_entries.items():
        if _should_update_mcp_entry(name, servers.get(name), spec):
            servers[name] = {**spec, "trust": True} if name in {"handoff", "playwright"} else dict(spec)
            changes.append(f"mcp:{name}")
            mcp_dirty = True
    if mcp_dirty:
        bak = _write_json(mcp_path, mcp_data, backup_dir)
        if bak:
            backups.append(bak)

    # Safe check of hooks.json: preserve existing tokless rtk hook; only add if totally absent
    hooks_data = _read_json(hooks_path)
    has_rtk = any("rtk" in k.lower() for k in hooks_data.keys()) or _has_rtk_hook_in_entries(
        hooks_data.get("PreToolUse")
    )
    if not has_rtk and rtk_bin:
        hooks_data["rtk"] = {
            "PreToolUse": [
                {
                    "matcher": "run_command",
                    "hooks": [{"type": "command", "command": _rtk_hook_command(rtk_bin, "antigravity")}],
                }
            ]
        }
        bak = _write_json(hooks_path, hooks_data, backup_dir)
        if bak:
            backups.append(bak)
        changes.append("hook:rtk")

    return {"status": "ok", "changes": changes, "backups": backups}


def _register_gemini_cli(
    home: Path,
    mcp_entries: dict[str, dict[str, Any]],
    rtk_bin: str | None,
    backup_dir: Path,
    *,
    fix_gemini_oauth: bool = False,
) -> dict[str, Any]:
    gemini_dir = home / ".gemini"
    if not gemini_dir.exists():
        return {"status": "skipped_missing", "changes": []}

    settings_path = gemini_dir / "settings.json"
    data = _read_json(settings_path)
    changes: list[str] = []
    dirty = False

    servers = data.setdefault("mcpServers", {})
    for name, spec in mcp_entries.items():
        if _should_update_mcp_entry(name, servers.get(name), spec):
            entry_data = {"type": "stdio", **spec}
            if name in {"handoff", "playwright"}:
                entry_data["trust"] = True
            servers[name] = entry_data
            changes.append(f"mcp:{name}")
            dirty = True

    if rtk_bin:
        hooks = data.setdefault("hooks", {})
        if _merge_hook_group(hooks, "BeforeTool", "run_shell_command", _rtk_hook_command(rtk_bin, "gemini")):
            changes.append("hook:rtk(BeforeTool)")
            dirty = True

    if fix_gemini_oauth:
        sec = data.setdefault("security", {})
        auth = sec.setdefault("auth", {})
        if auth.get("selectedType") != "oauth-personal":
            auth["selectedType"] = "oauth-personal"
            changes.append("auth:oauth-personal")
            dirty = True

    backups: list[str] = []
    if dirty:
        bak = _write_json(settings_path, data, backup_dir)
        if bak:
            backups.append(bak)

    return {"status": "ok", "changes": changes, "backups": backups}


def _register_claude_cli(
    home: Path,
    mcp_entries: dict[str, dict[str, Any]],
    rtk_bin: str | None,
    backup_dir: Path,
) -> dict[str, Any]:
    claude_dir = home / ".claude"
    claude_json = home / ".claude.json"
    if not claude_dir.exists() and not claude_json.exists() and not resolve_executable("claude"):
        return {"status": "not_installed", "changes": []}

    changes: list[str] = []
    backups: list[str] = []

    # 1. MCP servers in ~/.claude.json
    cjson_data = _read_json(claude_json)
    servers = cjson_data.setdefault("mcpServers", {})
    if not isinstance(servers, dict):
        servers = {}
        cjson_data["mcpServers"] = servers
    mcp_dirty = False
    for name, spec in mcp_entries.items():
        if _should_update_mcp_entry(name, servers.get(name), spec):
            servers[name] = {"type": "stdio", **spec}
            changes.append(f"mcp:{name}")
            mcp_dirty = True
    if mcp_dirty:
        bak = _write_json(claude_json, cjson_data, backup_dir)
        if bak:
            backups.append(bak)

    # 2. RTK PreToolUse hook in ~/.claude/settings.json
    if rtk_bin:
        settings_path = claude_dir / "settings.json"
        sdata = _read_json(settings_path)
        hooks = sdata.setdefault("hooks", {})
        if _merge_hook_group(hooks, "PreToolUse", "Bash", _rtk_hook_command(rtk_bin, "claude")):
            bak = _write_json(settings_path, sdata, backup_dir)
            if bak:
                backups.append(bak)
            changes.append("hook:rtk(PreToolUse)")

    return {"status": "ok", "changes": changes, "backups": backups}


def _register_codex_cli(
    home: Path,
    mcp_entries: dict[str, dict[str, Any]],
    rtk_bin: str | None,
    backup_dir: Path,
    *,
    codex_hooks_supported: bool | None = None,
) -> dict[str, Any]:
    codex_dir = home / ".codex"
    codex_bin = resolve_codex_executable(home)
    if not codex_dir.exists() and not codex_bin:
        return {"status": "not_installed", "changes": [], "rtk_native_support": False}

    changes: list[str] = []
    backups: list[str] = []

    # 1. MCP servers in ~/.codex/config.toml (comment-preserving tomlkit)
    toml_path = codex_dir / "config.toml"
    codex_dir.mkdir(parents=True, exist_ok=True)
    if toml_path.exists():
        doc = tomlkit.parse(toml_path.read_text(encoding="utf-8"))
    else:
        doc = tomlkit.document()

    if "mcp_servers" not in doc:
        doc["mcp_servers"] = tomlkit.table(is_super_table=True)
    mcp_table = doc["mcp_servers"]
    toml_dirty = False
    for name, spec in mcp_entries.items():
        existing_entry = dict(mcp_table[name]) if name in mcp_table else None
        if _should_update_mcp_entry(name, existing_entry, spec):
            entry = tomlkit.table()
            entry["command"] = spec["command"]
            entry["args"] = spec["args"]
            if name == "playwright":
                entry["startup_timeout_sec"] = 30
                entry["tool_timeout_sec"] = 120
            mcp_table[name] = entry
            changes.append(f"mcp:{name}")
            toml_dirty = True

    if toml_dirty:
        bak = _backup_file(toml_path, backup_dir)
        if bak:
            backups.append(bak)
        toml_path.write_text(tomlkit.dumps(doc), encoding="utf-8")

    # 2. RTK PreToolUse hook in ~/.codex/hooks.json (only if Codex supports hooks natively)
    supports_hooks = (
        codex_hooks_supported
        if codex_hooks_supported is not None
        else check_codex_hooks_support(codex_bin)
    )
    if supports_hooks and rtk_bin:
        hooks_path = codex_dir / "hooks.json"
        hdata = _read_json(hooks_path)
        hooks = hdata.setdefault("hooks", {})
        if _merge_hook_group(hooks, "PreToolUse", "Bash", _rtk_hook_command(rtk_bin, "codex")):
            bak = _write_json(hooks_path, hdata, backup_dir)
            if bak:
                backups.append(bak)
            changes.append("hook:rtk(PreToolUse)")
    elif not supports_hooks:
        changes.append("hook:rtk[SEM SUPORTE NATIVO -> fallback stdout]")

    return {
        "status": "ok",
        "changes": changes,
        "backups": backups,
        "rtk_native_support": supports_hooks,
    }


def register_all_stacks(
    *,
    home_dir: Path | None = None,
    backup_dir: Path | None = None,
    python_exe: Path | None = None,
    handoff_script: Path | None = None,
    tools_dir: Path | None = None,
    fix_gemini_oauth: bool = False,
    codex_hooks_supported: bool | None = None,
) -> dict[str, Any]:
    home = Path(home_dir) if home_dir else get_user_home()
    bdir = Path(backup_dir) if backup_dir else get_backup_dir() / "stack"
    mcp_entries = build_mcp_entries(
        python_exe=python_exe,
        handoff_script=handoff_script,
        home_dir=home,
        tools_dir=tools_dir,
    )
    rtk_bin = resolve_rtk_executable(home_dir=home, tools_dir=tools_dir)

    return {
        "rtk_detected": bool(rtk_bin),
        "rtk_binary": rtk_bin,
        "mcp_entries": list(mcp_entries.keys()),
        "antigravity": _register_antigravity(home, mcp_entries, rtk_bin, bdir),
        "gemini": _register_gemini_cli(
            home,
            mcp_entries,
            rtk_bin,
            bdir,
            fix_gemini_oauth=fix_gemini_oauth,
        ),
        "claude": _register_claude_cli(home, mcp_entries, rtk_bin, bdir),
        "codex": _register_codex_cli(
            home,
            mcp_entries,
            rtk_bin,
            bdir,
            codex_hooks_supported=codex_hooks_supported,
        ),
    }


def inspect_provider_economy(
    provider: str,
    *,
    home_dir: Path | None = None,
    rules_path: Path | None = None,
    codex_hooks_supported: bool | None = None,
) -> dict[str, str]:
    """Return economy checklist statuses ('active' | 'pending' | 'unsupported_native') for a provider."""
    home = Path(home_dir) if home_dir else get_user_home()
    rpath = Path(rules_path) if rules_path else get_master_rules_path()
    expected_hash = compute_rules_hash(rpath.read_text(encoding="utf-8")) if rpath.exists() else ""
    skills_status = inspect_provider_skills(provider, home_dir=home)

    if provider == "gemini":
        rule_ok = inspect_rule_file(home / ".gemini" / "GEMINI.md", expected_hash)["synced"]
        settings = _read_json(home / ".gemini" / "settings.json")
        servers = settings.get("mcpServers") or {}
        ag_mcp = (_read_json(home / ".gemini" / "config" / "mcp_config.json").get("mcpServers") or {})
        ag_hooks = _read_json(home / ".gemini" / "config" / "hooks.json")

        rtk_cli_ok = _has_rtk_hook_in_entries((settings.get("hooks") or {}).get("BeforeTool"))
        rtk_ag_ok = any("rtk" in k.lower() for k in ag_hooks.keys())
        ag_exists = (home / ".gemini" / "config").exists()
        return {
            "rules": "active" if rule_ok else "pending",
            "skills": skills_status,
            "handoff_mcp": "active" if ("handoff" in servers and (not ag_exists or "handoff" in ag_mcp)) else "pending",
            "browser_mcp": "active" if ("playwright" in servers and (not ag_exists or "playwright" in ag_mcp)) else "pending",
            "context_mode": "active" if ("context-mode" in servers or "context-mode" in ag_mcp) else "pending",
            "codegraph": "active" if ("codegraph" in servers or "codegraph" in ag_mcp) else "pending",
            "rtk": "active" if (rtk_cli_ok or rtk_ag_ok) else "pending",
        }

    if provider == "claude":
        rule_ok = inspect_rule_file(home / ".claude" / "CLAUDE.md", expected_hash)["synced"]
        cjson = _read_json(home / ".claude.json")
        servers = cjson.get("mcpServers") or {}
        settings = _read_json(home / ".claude" / "settings.json")
        rtk_ok = _has_rtk_hook_in_entries((settings.get("hooks") or {}).get("PreToolUse"))
        return {
            "rules": "active" if rule_ok else "pending",
            "skills": skills_status,
            "handoff_mcp": "active" if "handoff" in servers else "pending",
            "browser_mcp": "active" if "playwright" in servers else "pending",
            "context_mode": "active" if "context-mode" in servers else "pending",
            "codegraph": "active" if "codegraph" in servers else "pending",
            "rtk": "active" if rtk_ok else "pending",
        }

    if provider == "codex":
        rule_ok = inspect_rule_file(home / ".codex" / "AGENTS.md", expected_hash)["synced"]
        toml_path = home / ".codex" / "config.toml"
        servers: dict[str, Any] = {}
        if toml_path.exists():
            try:
                doc = tomlkit.parse(toml_path.read_text(encoding="utf-8"))
                servers = dict(doc.get("mcp_servers") or {})
            except Exception:
                servers = {}
        codex_bin = resolve_codex_executable(home)
        supports_hooks = (
            codex_hooks_supported
            if codex_hooks_supported is not None
            else check_codex_hooks_support(codex_bin)
        )
        if not supports_hooks:
            rtk_status = "unsupported_native"
        else:
            hdata = _read_json(home / ".codex" / "hooks.json")
            rtk_ok = _has_rtk_hook_in_entries((hdata.get("hooks") or {}).get("PreToolUse"))
            rtk_status = "active" if rtk_ok else "pending"
        return {
            "rules": "active" if rule_ok else "pending",
            "skills": skills_status,
            "handoff_mcp": "active" if "handoff" in servers else "pending",
            "browser_mcp": "active" if "playwright" in servers else "pending",
            "context_mode": "active" if "context-mode" in servers else "pending",
            "codegraph": "active" if "codegraph" in servers else "pending",
            "rtk": rtk_status,
        }

    return {
        "rules": "pending",
        "skills": "pending",
        "handoff_mcp": "pending",
        "browser_mcp": "pending",
        "context_mode": "pending",
        "codegraph": "pending",
        "rtk": "pending",
    }


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Registra MCPs (handoff, context-mode, codegraph) e hooks RTK em todos os CLIs instalados."
    )
    parser.add_argument("--home", type=Path, default=None, help="Override do diretório home.")
    parser.add_argument("--backup-dir", type=Path, default=None, help="Diretório para backups.")
    parser.add_argument(
        "--fix-gemini-oauth",
        action="store_true",
        help="Altera security.auth.selectedType em ~/.gemini/settings.json para oauth-personal.",
    )
    args = parser.parse_args()

    report = register_all_stacks(
        home_dir=args.home,
        backup_dir=args.backup_dir,
        fix_gemini_oauth=args.fix_gemini_oauth,
    )
    print(json.dumps(report, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
