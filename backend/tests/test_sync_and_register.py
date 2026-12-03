"""Isolated tests for sync_rules.py and register_stack.py (idempotency, backups, safe merge)."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import tomlkit

from backend.scripts.bootstrap_economy import (
    CODEGRAPH_NPM_PACKAGE,
    CONTEXT_MODE_NPM_PACKAGE,
    PLAYWRIGHT_MCP_NPM_PACKAGE,
    _select_rtk_release_asset,
    bootstrap_economy,
    ensure_npm_tool,
)
from backend.scripts import register_stack
from backend.scripts.register_stack import (
    _should_update_mcp_entry,
    inspect_provider_economy,
    register_all_stacks,
)
from backend.scripts.sync_rules import sync_all_rules
from backend.scripts.sync_skills import (
    inspect_provider_skills,
    list_bundled_skills,
    sync_all_skills,
)


def test_windows_codex_prefers_desktop_over_sandbox(tmp_path: Path, monkeypatch) -> None:
    sandbox = tmp_path / ".codex" / ".sandbox-bin" / "codex.exe"
    desktop = tmp_path / "OpenAI.Codex" / "app" / "resources" / "codex.exe"
    for executable in (sandbox, desktop):
        executable.parent.mkdir(parents=True)
        executable.touch()

    path_cli = None

    def resolve_path(_name, extra_candidates=None):
        return path_cli or next((str(path) for path in extra_candidates or [] if path.is_file()), None)

    monkeypatch.setattr(register_stack.platform, "system", lambda: "Windows")
    monkeypatch.setattr(register_stack, "get_user_home", lambda: tmp_path)
    monkeypatch.setattr(register_stack, "resolve_executable", resolve_path)
    monkeypatch.setattr(register_stack, "_registered_codex_executable", lambda _: desktop)

    assert register_stack.resolve_codex_executable() == str(desktop)
    path_cli = str(sandbox)
    assert register_stack.resolve_codex_executable() == str(desktop)
    path_cli = str(tmp_path / "standalone" / "codex.exe")
    assert register_stack.resolve_codex_executable() == path_cli
    path_cli = None
    desktop.unlink()
    assert register_stack.resolve_codex_executable() == str(sandbox)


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

    # Verify Antigravity preserved tokless entries intact and added handoff + trusted playwright
    ag_after = json.loads((home / ".gemini" / "config" / "mcp_config.json").read_text(encoding="utf-8"))
    assert ag_after["mcpServers"]["codegraph"]["command"] == "tokless.exe"
    assert ag_after["mcpServers"]["context-mode"]["command"] == "tokless.exe"
    assert "handoff" in ag_after["mcpServers"]
    assert ag_after["mcpServers"]["playwright"]["trust"] is True
    ag_hooks_after = json.loads((home / ".gemini" / "config" / "hooks.json").read_text(encoding="utf-8"))
    assert "tokless.exe rtk-hook agy" in json.dumps(ag_hooks_after)

    # Verify Gemini CLI oauth switch + 4 MCPs (including trusted playwright)
    gem_after = json.loads((home / ".gemini" / "settings.json").read_text(encoding="utf-8"))
    assert gem_after["security"]["auth"]["selectedType"] == "oauth-personal"
    assert {"handoff", "codegraph", "context-mode", "playwright"}.issubset(gem_after["mcpServers"].keys())
    assert gem_after["mcpServers"]["playwright"]["trust"] is True

    # Verify Claude preserved userID & permissions and added 4 MCPs
    cl_json = json.loads((home / ".claude.json").read_text(encoding="utf-8"))
    assert cl_json["userID"] == "keep-123"
    assert {"handoff", "codegraph", "context-mode", "playwright"}.issubset(cl_json["mcpServers"].keys())
    cl_settings = json.loads((home / ".claude" / "settings.json").read_text(encoding="utf-8"))
    assert cl_settings["permissions"]["allow"] == ["Bash(python)"]

    # Verify Codex preserved comment & node_repl and added 4 MCPs with playwright timeouts
    codex_raw = (home / ".codex" / "config.toml").read_text(encoding="utf-8")
    assert "# Comentário pessoal preservado" in codex_raw
    codex_doc = tomlkit.parse(codex_raw)
    assert {"node_repl", "handoff", "codegraph", "context-mode", "playwright"}.issubset(codex_doc["mcp_servers"].keys())
    assert codex_doc["mcp_servers"]["playwright"]["startup_timeout_sec"] == 30
    assert codex_doc["mcp_servers"]["playwright"]["tool_timeout_sec"] == 120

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
    sync_all_skills(home_dir=home, backup_dir=backups)
    eco_no_hooks = inspect_provider_economy("codex", home_dir=home, codex_hooks_supported=False)
    assert eco_no_hooks["rtk"] == "unsupported_native"
    assert eco_no_hooks["handoff_mcp"] == "active"
    assert eco_no_hooks["browser_mcp"] == "active"
    assert eco_no_hooks["skills"] == "active"
    assert inspect_provider_economy("gemini", home_dir=home)["browser_mcp"] == "active"
    assert inspect_provider_economy("claude", home_dir=home)["browser_mcp"] == "active"


def test_sync_skills_propagates_bundled_skills_preserves_custom_and_is_idempotent(tmp_path: Path) -> None:
    home = tmp_path / "home"
    backups = tmp_path / "backups"
    (home / ".gemini" / "config").mkdir(parents=True)
    (home / ".claude" / "skills" / "my-custom-skill").mkdir(parents=True)
    (home / ".codex").mkdir(parents=True)

    # User custom skill must remain completely untouched
    custom_skill = home / ".claude" / "skills" / "my-custom-skill" / "SKILL.md"
    custom_skill.write_text("---\nname: my-custom-skill\ndescription: Custom\n---\n# Custom\n", encoding="utf-8")

    bundled = list_bundled_skills()
    bundled_names = {b["folder"] for b in bundled}
    assert {
        "browser-e2e-qa",
        "ponytail",
        "headroom",
        "codegraph-economy",
        "context-mode-economy",
        "rtk-shell-economy",
        "token-economy-orchestrator",
    }.issubset(bundled_names)

    assert "caveman-economy" not in bundled_names

    # Pre-seed an outdated copy to verify timestamped backup before update
    stale = home / ".agents" / "skills" / "ponytail" / "SKILL.md"
    stale.parent.mkdir(parents=True)
    stale.write_text("# outdated version\n", encoding="utf-8")

    # 1st sync propagates to global_agents (~/.agents/skills for Antigravity/Gemini/Codex), Claude & Codex
    r1 = sync_all_skills(home_dir=home, backup_dir=backups)
    assert r1["bundled_count"] >= 5
    assert r1["targets"]["global_agents"]["skills"]["ponytail"]["action"] == "updated"
    assert r1["targets"]["global_agents"]["skills"]["ponytail"]["backup"] is not None
    assert r1["targets"]["claude"]["changed"] == len(bundled)
    assert r1["targets"]["codex"]["changed"] == len(bundled)
    assert custom_skill.read_text(encoding="utf-8").startswith("---\nname: my-custom-skill")

    # All 3 providers report skills='active'
    assert inspect_provider_skills("gemini", home_dir=home) == "active"
    assert inspect_provider_skills("claude", home_dir=home) == "active"
    assert inspect_provider_skills("codex", home_dir=home) == "active"

    # 2nd sync is 100% idempotent
    r2 = sync_all_skills(home_dir=home, backup_dir=backups)
    for target_name, info in r2["targets"].items():
        assert info["status"] == "unchanged", f"{target_name} was not idempotent"


def test_economy_upgrade_and_resource_repair(tmp_path: Path, monkeypatch) -> None:
    from backend.scripts import sync_skills

    home = tmp_path / "home"
    backups = tmp_path / "backups"
    agents = home / ".agents" / "skills"
    claude = home / ".claude" / "skills"
    managed = agents / "caveman-economy" / "SKILL.md"
    custom = claude / "caveman-economy" / "SKILL.md"
    for file, content in ((managed, "original"), (custom, "personalized")):
        file.parent.mkdir(parents=True)
        file.write_text(content)
    monkeypatch.setattr(sync_skills, "_LEGACY_CAVEMAN_HASH", sync_skills.compute_skill_hash("original"))

    report = sync_all_skills(home_dir=home, backup_dir=backups)
    migration = report["targets"]["global_agents"]["skills"]["caveman-economy"]
    assert Path(migration["backup"]).read_text() == "original"
    assert not managed.exists()
    assert custom.read_text() == "personalized"

    helper = claude / "headroom" / "scripts" / "log_compressor.py"
    helper.unlink()
    assert inspect_provider_skills("claude", home_dir=home) == "pending"
    sync_all_skills(home_dir=home, backup_dir=backups)
    assert inspect_provider_skills("claude", home_dir=home) == "active"
    lines = ["progress " + str(i) for i in range(120)]
    lines[50] = "ERROR: keep this exact diagnostic"
    raw = "\n".join(lines) + "\n"
    result = subprocess.run(
        [sys.executable, "-X", "utf8", str(helper)], input=raw, cwd=tmp_path,
        capture_output=True, encoding="utf-8", check=True,
    )
    assert lines[50] in result.stdout
    assert len(result.stdout) < len(raw)
    assert next((tmp_path / ".headroom-cache").glob("*.txt")).read_text() == raw


def test_bootstrap_economy_end_to_end_and_mcp_repair_preserves_tokless(tmp_path: Path, monkeypatch) -> None:
    home = tmp_path / "home"
    ws = tmp_path / "repo"
    backups = tmp_path / "backups"
    tools_dir = tmp_path / "tools"
    (home / ".gemini" / "config").mkdir(parents=True)
    (home / ".claude").mkdir(parents=True)
    (home / ".codex").mkdir(parents=True)
    ws.mkdir(parents=True)

    # Verify canonical verified npm package names (never broken @codegraph/cli)
    assert CODEGRAPH_NPM_PACKAGE == "@colbymchenry/codegraph"
    assert CONTEXT_MODE_NPM_PACKAGE == "context-mode"
    assert PLAYWRIGHT_MCP_NPM_PACKAGE == "@playwright/mcp"

    # Verify RTK GitHub release matcher selects official archive
    sample_assets = [
        {"name": "rtk-x86_64-pc-windows-msvc.zip", "browser_download_url": "https://example/win.zip"},
        {"name": "rtk-aarch64-apple-darwin.tar.gz", "browser_download_url": "https://example/mac-arm.tar.gz"},
        {"name": "rtk-x86_64-apple-darwin.tar.gz", "browser_download_url": "https://example/mac-x64.tar.gz"},
        {"name": "rtk-x86_64-unknown-linux-musl.tar.gz", "browser_download_url": "https://example/lin-x64.tar.gz"},
        {"name": "rtk-aarch64-unknown-linux-musl.tar.gz", "browser_download_url": "https://example/lin-arm.tar.gz"},
    ]
    assert _select_rtk_release_asset(sample_assets) is not None

    # Verify _should_update_mcp_entry repairs bare command while preserving tokless
    assert _should_update_mcp_entry(
        "codegraph",
        {"command": "codegraph", "args": ["serve", "--mcp"]},
        {"command": "cmd", "args": ["/c", "C:\\npm\\codegraph.cmd", "serve", "--mcp"]},
    ) is True
    assert _should_update_mcp_entry(
        "codegraph",
        {"command": "C:\\tokless\\tokless.exe", "args": ["run-mcp", "codegraph"]},
        {"command": "cmd", "args": ["/c", "C:\\npm\\codegraph.cmd", "serve", "--mcp"]},
    ) is False
    assert _should_update_mcp_entry(
        "playwright",
        {"command": "cmd", "args": ["/c", "C:\\nodejs\\npx.cmd", "-y", "@playwright/mcp@latest"]},
        {"command": "cmd", "args": ["/c", "C:\\npm\\playwright-mcp.cmd", "--isolated"]},
    ) is True

    # Verify bootstrap_economy --no-install wires rules + skills + MCPs cleanly in isolated home
    report = bootstrap_economy(
        home_dir=home,
        workspace_dir=ws,
        backup_dir=backups,
        tools_dir=tools_dir,
        install_missing=False,
        index_workspace=False,
    )
    assert report["rules"]["results"]["workspace"]["action"] == "created"
    assert report["skills"]["bundled_count"] >= 5
    assert inspect_provider_skills("gemini", home_dir=home) == "active"
    assert inspect_provider_skills("claude", home_dir=home) == "active"
    assert inspect_provider_skills("codex", home_dir=home) == "active"

    # Verify local npm fallback path triggers if global npm install fails
    calls: list[list[str]] = []

    def fake_resolve(name: str, *, home_dir=None, tools_dir=None):
        marker = Path(tools_dir) / "node_modules" / ".bin" / f"{name}.cmd"
        return str(marker) if marker.exists() else None

    def fake_run(cmd: list[str], *, timeout: int = 180, cwd=None):
        calls.append(cmd)
        if "-g" in cmd:
            return type("P", (), {"returncode": 1, "stdout": "", "stderr": "EACCES"})()
        bin_dir = tools_dir / "node_modules" / ".bin"
        bin_dir.mkdir(parents=True, exist_ok=True)
        (bin_dir / "codegraph.cmd").write_text("@echo off\n", encoding="utf-8")
        return type("P", (), {"returncode": 0, "stdout": "ok", "stderr": ""})()

    monkeypatch.setattr("backend.scripts.bootstrap_economy.resolve_npm_tool_executable", fake_resolve)
    monkeypatch.setattr("backend.scripts.bootstrap_economy.resolve_executable", lambda name: "npm.cmd")
    monkeypatch.setattr("backend.scripts.bootstrap_economy._run_cmd", fake_run)

    res = ensure_npm_tool(
        "codegraph",
        CODEGRAPH_NPM_PACKAGE,
        home_dir=home,
        tools_dir=tools_dir,
        allow_install=True,
    )
    assert res["status"] == "installed_local"
    assert len(calls) == 2
    assert CODEGRAPH_NPM_PACKAGE in calls[0] and CODEGRAPH_NPM_PACKAGE in calls[1]
