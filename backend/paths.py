"""Portable dynamic path resolution for Agent Tide (zero hardcoded user paths)."""

from __future__ import annotations

import os
import sys
from pathlib import Path


def get_repo_root() -> Path:
    """Resolve the repository root dynamically from this file's location."""
    override = os.environ.get("AGENT_TIDE_HOME")
    if override:
        return Path(override).expanduser().resolve()
    return Path(__file__).resolve().parent.parent


def get_data_dir() -> Path:
    data_dir = get_repo_root() / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    return data_dir


def get_db_path() -> Path:
    override = os.environ.get("AGENT_TIDE_DB")
    if override:
        p = Path(override).expanduser().resolve()
        p.parent.mkdir(parents=True, exist_ok=True)
        return p
    return get_data_dir() / "agent_tide.db"


def get_quota_cache_path() -> Path:
    return get_data_dir() / "quota_cache.json"


def get_config_dir() -> Path:
    return get_repo_root() / "config"


def get_master_rules_path() -> Path:
    return get_config_dir() / "MASTER_RULES.md"


def get_providers_config_path() -> Path:
    return get_config_dir() / "providers.yaml"


def get_providers_local_override_path() -> Path:
    return get_config_dir() / "providers.local.yaml"


def get_venv_python() -> Path:
    repo = get_repo_root()
    candidates = [
        repo / ".venv" / "Scripts" / "python.exe",
        repo / ".venv" / "bin" / "python",
        Path(sys.executable),
    ]
    for candidate in candidates:
        if candidate.exists():
            return candidate
    return Path(sys.executable)


def get_handoff_server_path() -> Path:
    return get_repo_root() / "backend" / "mcp_handoff" / "server.py"


def get_backup_dir() -> Path:
    backup_dir = get_data_dir() / "backups"
    backup_dir.mkdir(parents=True, exist_ok=True)
    return backup_dir


def get_bundled_skills_dir() -> Path:
    """Canonical git-tracked token/context economy skills bundled inside the repo."""
    return get_repo_root() / ".agents" / "skills"


def get_tools_dir() -> Path:
    """Local fallback install directory for auto-bootstrapped CLI tools (git-ignored)."""
    tools_dir = get_data_dir() / "tools"
    tools_dir.mkdir(parents=True, exist_ok=True)
    return tools_dir


def get_user_home() -> Path:
    return Path.home()
