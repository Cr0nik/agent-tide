"""Tests for strict *_API_KEY env sanitization and stdin CLI command construction."""

from __future__ import annotations

from pathlib import Path

from backend.orchestrator.adapters.base import build_sanitized_env, detect_rate_limit
from backend.orchestrator.adapters.claude_cli import ClaudeCLIAdapter
from backend.orchestrator.adapters.codex_cli import CodexCLIAdapter
from backend.orchestrator.adapters.gemini_cli import GeminiCLIAdapter
from backend.orchestrator.models import load_providers_config


def test_env_sanitization_strips_all_paid_api_keys(tmp_path: Path) -> None:
    dirty_env = {
        "PATH": "/usr/bin",
        "HOME": str(tmp_path),
        "ANTHROPIC_API_KEY": "dummy-anthropic-value",
        "OPENAI_API_KEY": "dummy-openai-value",
        "GEMINI_API_KEY": "dummy-gemini-value",
        "GOOGLE_API_KEY": "dummy-google-value",
        "CODEX_API_KEY": "dummy-codex-value",
        "CUSTOM_VENDOR_API_KEY": "dummy-vendor-value",
        "ANTHROPIC_AUTH_TOKEN": "dummy-token-value",
        "SAFE_VAR": "keep-me",
    }
    clean = build_sanitized_env(dirty_env, run_id="run-123", db_path=tmp_path / "db.sqlite")

    for forbidden in (
        "ANTHROPIC_API_KEY",
        "OPENAI_API_KEY",
        "GEMINI_API_KEY",
        "GOOGLE_API_KEY",
        "CODEX_API_KEY",
        "CUSTOM_VENDOR_API_KEY",
        "ANTHROPIC_AUTH_TOKEN",
    ):
        assert forbidden not in clean

    assert clean["SAFE_VAR"] == "keep-me"
    assert clean["AGENT_TIDE_RUN_ID"] == "run-123"
    assert clean["AGENT_TIDE_DB"] == str(tmp_path / "db.sqlite")


def test_cli_commands_use_verified_flags_and_stdin(tmp_path: Path) -> None:
    cfg = load_providers_config()["providers"]

    claude = ClaudeCLIAdapter(cfg["claude"], home_dir=tmp_path)
    claude_cmd = claude.build_command(
        executable="claude.cmd", stage="plan", model="opus", project_dir=tmp_path
    )
    assert "-p" in claude_cmd
    assert "--model" in claude_cmd and "opus" in claude_cmd
    assert "--output-format" in claude_cmd and "json" in claude_cmd
    assert "--no-session-persistence" in claude_cmd

    gemini = GeminiCLIAdapter(cfg["gemini"], home_dir=tmp_path)
    gemini_cmd = gemini.build_command(
        executable="gemini.cmd", stage="execute", model="gemini-2.5-flash", project_dir=tmp_path
    )
    assert "-p" in gemini_cmd
    assert "-m" in gemini_cmd and "gemini-2.5-flash" in gemini_cmd
    assert "--skip-trust" in gemini_cmd
    assert "--approval-mode" in gemini_cmd and "auto_edit" in gemini_cmd

    codex = CodexCLIAdapter(cfg["codex"], home_dir=tmp_path)
    codex_cmd = codex.build_command(
        executable="codex.exe", stage="execute", model="gpt-5-mini", project_dir=tmp_path
    )
    assert codex_cmd[1] == "exec"
    assert "--json" in codex_cmd
    assert "--ephemeral" in codex_cmd
    assert codex_cmd[-1] == "-"  # stdin prompt marker


def test_rate_limit_detector() -> None:
    hit, reason = detect_rate_limit("", "HTTP 429 Too Many Requests: quota exceeded", 1)
    assert hit is True
    assert "429" in reason

    hit2, _ = detect_rate_limit("Usage limit reached, please try again later", "", 1)
    assert hit2 is True

    miss, _ = detect_rate_limit("All 12 tests passed.", "", 0)
    assert miss is False
