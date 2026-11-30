"""Isolated tests for sync_rules.py and register_stack.py (idempotency, backups, safe merge)."""

from __future__ import annotations

import json
from pathlib import Path

import tomlkit

from backend.scripts.register_stack import inspect_provider_economy, register_all_stacks
from backend.scripts.sync_rules import sync_all_rules


def test_sync_rules_preserves_personal_rules_and_is_idempotent(tmp_path: Path) -> None:
    home = tmp_path / "home"
    ws = tmp_path / "workspace"
    backups = tmp_path / "backups"

    (home / ".gemini").mkdir(parents=True)
    (home / ".claude").mkdir(parents=True)
    (home / ".codex").mkdir(parents=True)
    ws.mkdir(parents=True)

    personal_claude = "# MINHAS REGRAS PESSOAIS\nNunca remover esta linha.\n"
    (home / ".claude" / "CLAUDE.md").write_text(personal_claude, encoding="utf-8")
    (home / ".gemini" / "GEMINI.md").write_text("# Gemini pessoal\n", encoding="utf-8")

    # 1st sync: injects blocks and creates backups
    r1 = sync_all_rules(home_dir=home, workspace_dir=ws, backup_dir=backups)
    assert r1["results"]["claude"]["action"] == "injected"
    assert r1["results"]["claude"]["backup"] is not None
    assert r1["results"]["gemini"]["action"] == "injected"
    assert r1["results"]["codex"]["action"] == "created"
    assert r1["results"]["workspace"]["action"] == "created"

    claude_content = (home / ".claude" / "CLAUDE.md").read_text(encoding="utf-8")
    assert "MINHAS REGRAS PESSOAIS" in claude_content
    assert "<!-- AGENT-TIDE:START" in claude_content
    assert "<!-- AGENT-TIDE:END -->" in claude_content

    # 2nd sync: 100% idempotent (unchanged, no duplicate block)
    r2 = sync_all_rules(home_dir=home, workspace_dir=ws, backup_dir=backups)
    assert r2["results"]["claude"]["action"] == "unchanged"
    assert r2["results"]["gemini"]["action"] == "unchanged"
    assert r2["results"]["codex"]["action"] == "unchanged"
    assert r2["results"]["workspace"]["action"] == "unchanged"
    assert claude_content.count("<!-- AGENT-TIDE:START") == 1


def test_register_stack_safe_merge_preserves_antigravity_tokless_and_codex_toml(tmp_path: Path) -> None:
    home = tmp_path / "home"
    backups = tmp_path / "backups"

    # Seed realistic configs mimicking user's Windows environment
    (home / ".gemini" / "config").mkdir(parents=True)
    (home / ".claude").mkdir(parents=True)
    (home / ".codex").mkdir(parents=True)

    # Existing Antigravity mcp_config with tokless wrappers (must NEVER be overwritten!)
    ag_mcp = {
        "mcpServers": {
            "codegraph": {"command": "tokless.exe", "args": ["run-mcp", "codegraph"]},
            "context-mode": {"command": "tokless.exe", "args": ["run-mcp", "context-mode"]},
        }
    }
    (home / ".gemini" / "config" / "mcp_config.json").write_text(
        json.dumps(ag_mcp, indent=2), encoding="utf-8"
    )
    ag_hooks = {
        "rtk": {
            "PreToolUse": [
                {"matcher": "run_command", "hooks": [{"type": "command", "command": "tokless.exe rtk-hook agy"}]}
            ]
        }
    }
    (home / ".gemini" / "config" / "hooks.json").write_text(
        json.dumps(ag_hooks, indent=2), encoding="utf-8"
    )

    # Gemini CLI settings stuck on gemini-api-key
    (home / ".gemini" / "settings.json").write_text(
        json.dumps({"security": {"auth": {"selectedType": "gemini-api-key"}}, "mcpServers": {}}),
        encoding="utf-8",
    )

    # Claude existing settings + .claude.json
    (home / ".claude.json").write_text(json.dumps({"userID": "keep-123"}), encoding="utf-8")
    (home / ".claude" / "settings.json").write_text(
        json.dumps({"permissions": {"allow": ["Bash(python)"]}}), encoding="utf-8"
    )

    # Codex config.toml with comment & existing table
    (home / ".codex" / "config.toml").write_text(
        '# Comentário pessoal preservado\nmodel = "gpt-5"\n\n[mcp_servers.node_repl]\ncommand = "node_repl.exe"\n',
        encoding="utf-8",
    )

    # Run rules + stack registration
    sync_all_rules(home_dir=home, backup_dir=backups)
    rep1 = register_all_stacks(
        home_dir=home,
        backup_dir=backups,
        python_exe=Path("/fake/venv/python"),
        handoff_script=Path("/fake/server.py"),
        fix_gemini_oauth=True,
        codex_hooks_supported=True,
    )

    # Verify Antigravity preserved tokless entries intact and ONLY added handoff
    ag_after = json.loads((home / ".gemini" / "config" / "mcp_config.json").read_text(encoding="utf-8"))
    assert ag_after["mcpServers"]["codegraph"]["command"] == "tokless.exe"
    assert ag_after["mcpServers"]["context-mode"]["command"] == "tokless.exe"
    assert "handoff" in ag_after["mcpServers"]
    ag_hooks_after = json.loads((home / ".gemini" / "config" / "hooks.json").read_text(encoding="utf-8"))
    assert "tokless.exe rtk-hook agy" in json.dumps(ag_hooks_after)

    # Verify Gemini CLI oauth switch + 3 MCPs
    gem_after = json.loads((home / ".gemini" / "settings.json").read_text(encoding="utf-8"))
    assert gem_after["security"]["auth"]["selectedType"] == "oauth-personal"
    assert {"handoff", "codegraph", "context-mode"}.issubset(gem_after["mcpServers"].keys())

    # Verify Claude preserved userID & permissions and added 3 MCPs
    cl_json = json.loads((home / ".claude.json").read_text(encoding="utf-8"))
    assert cl_json["userID"] == "keep-123"
    assert {"handoff", "codegraph", "context-mode"}.issubset(cl_json["mcpServers"].keys())
    cl_settings = json.loads((home / ".claude" / "settings.json").read_text(encoding="utf-8"))
    assert cl_settings["permissions"]["allow"] == ["Bash(python)"]

    # Verify Codex preserved comment & node_repl and added 3 MCPs
    codex_raw = (home / ".codex" / "config.toml").read_text(encoding="utf-8")
    assert "# Comentário pessoal preservado" in codex_raw
    codex_doc = tomlkit.parse(codex_raw)
    assert {"node_repl", "handoff", "codegraph", "context-mode"}.issubset(codex_doc["mcp_servers"].keys())

    # Verify idempotency on 2nd run (zero changes!)
    rep2 = register_all_stacks(
        home_dir=home,
        backup_dir=backups,
        python_exe=Path("/fake/venv/python"),
        handoff_script=Path("/fake/server.py"),
        fix_gemini_oauth=True,
        codex_hooks_supported=True,
    )
    assert rep2["antigravity"]["changes"] == []
    assert rep2["gemini"]["changes"] == []
    assert rep2["claude"]["changes"] == []
    assert rep2["codex"]["changes"] == []

    # Verify fallback status when Codex has no native hooks
    eco_no_hooks = inspect_provider_economy("codex", home_dir=home, codex_hooks_supported=False)
    assert eco_no_hooks["rtk"] == "unsupported_native"
    assert eco_no_hooks["handoff_mcp"] == "active"
