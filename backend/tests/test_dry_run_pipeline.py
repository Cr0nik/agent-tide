"""End-to-end Dry-Run pipeline test covering all 5 required orchestration scenarios in a real Git repo."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path
from unittest.mock import Mock

from fastapi.testclient import TestClient

from backend.app import create_app
from backend.db.store import StateStore
from backend.orchestrator.adapters.mock_cli import MockCLIAdapter
from backend.orchestrator.engine import OrchestratorEngine


def _init_temp_git_repo(repo_dir: Path) -> None:
    git = shutil.which("git") or "git"
    repo_dir.mkdir(parents=True, exist_ok=True)
    subprocess.run([git, "init", "-b", "main"], cwd=str(repo_dir), check=True, capture_output=True)
    subprocess.run([git, "config", "user.name", "TestBot"], cwd=str(repo_dir), check=True, capture_output=True)
    subprocess.run([git, "config", "user.email", "test@example.com"], cwd=str(repo_dir), check=True, capture_output=True)
    (repo_dir / "README.md").write_text("# Target Repo\n", encoding="utf-8")
    subprocess.run([git, "add", "."], cwd=str(repo_dir), check=True, capture_output=True)
    subprocess.run([git, "commit", "-m", "chore: initial"], cwd=str(repo_dir), check=True, capture_output=True)


def test_full_dry_run_pipeline_with_escalation_flaw_and_429_failover(tmp_path: Path) -> None:
    project_repo = tmp_path / "target_repo"
    _init_temp_git_repo(project_repo)
    initial_head = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=project_repo)

    store = StateStore(db_path=tmp_path / "e2e_tide.db")
    engine = OrchestratorEngine(
        store=store,
        home_dir=tmp_path / "fake_home",
        mock_adapter=MockCLIAdapter(),
        dry_run_step_delay_s=0.0,
    )
    client = TestClient(create_app(store=store, engine=engine))
    settings_path = "/api/settings/orchestrator"
    gemini_eco = {
        "planner": {"model": "gemini-4-carbon-high", "effort": "high"},
        "executor": {"model": "gemini-3.8-flash-low", "effort": "low"},
        "escalation": {"model": "gemini-4-hydrogen-xhigh", "effort": "xhigh"},
    }
    claude_eco = {
        "planner": {"model": "fable", "effort": "max"},
        "executor": {"model": "opus[1m]", "effort": "high"},
    }
    assert client.put(settings_path, json={"model_profiles": {"gemini": {"eco": gemini_eco}}}).is_success
    assert client.put(settings_path, json={"model_profiles": {"claude": {"eco": claude_eco}}}).is_success
    saved = OrchestratorEngine(store=store).get_orchestrator_settings()["model_profiles"]
    assert saved == {"gemini": {"eco": gemini_eco}, "claude": {"eco": claude_eco}}
    assert engine.resolve_run_profile("gemini", "standard", "planner") == ("gemini-4-neon-xhigh", "xhigh")
    engine.mock_adapter.simulate_plan = Mock(wraps=engine.mock_adapter.simulate_plan)
    engine.mock_adapter.simulate_cross_review = Mock(wraps=engine.mock_adapter.simulate_cross_review)

    # 1. Create run & Plan (with Critique Gate + Adversarial Cross-Review)
    run = store.create_run(
        goal="Construir pipeline resiliente com validação de contrato",
        project_dir=str(project_repo),
        mode="eco",
        cross_review=True,
        dry_run=True,
        provider_order=["gemini", "claude", "codex"],
    )
    planned = engine.run_plan(run["id"])
    assert planned["run"]["status"] == "awaiting_approval"
    assert len(planned["checkpoints"]) == 3
    assert engine.mock_adapter.simulate_plan.call_args.kwargs["model"] == "gemini-4-carbon-high (high)"
    assert engine.mock_adapter.simulate_cross_review.call_args.kwargs["model"] == "fable"

    # Verify [NÃO VERIFICADO] items and Cross-Review objection persisted
    kinds = {c["kind"] for c in planned["critiques"]}
    assert {"risk", "tradeoff", "unverified", "objection"}.issubset(kinds)
    assert len(planned["decisions"]) >= 1
    initial_unverified_count = len([c for c in planned["critiques"] if c["kind"] == "unverified"])
    assert initial_unverified_count >= 2

    # 2. Execute -> Checkpoint #1 fails 2x in Eco -> auto-escalates with local edits;
    #    Checkpoint #2 triggers `flag_premise_flaw` -> pauses at `paused_flaw`!
    mid = engine.execute_run_sync(run["id"])
    assert mid["run"]["status"] == "paused_flaw"

    cp1, cp2, cp3 = mid["checkpoints"]
    assert cp1["status"] == "completed"
    assert cp1["model_tier"] == "escalation"
    assert cp1["model_name"] == "gemini-4-hydrogen-xhigh · xhigh"
    assert cp1["attempts"] == 2  # 2 recorded failures before attempt 3 succeeded
    assert cp1["commit_sha"] == ""
    assert cp2["status"] == "paused_flaw"
    assert cp2["model_name"] == "gemini-3.8-flash-low · low"
    assert any(c["kind"] == "premise_flaw" and c["status"] == "open" for c in mid["critiques"])

    # 3. Human resolves premise flaw -> Checkpoint #2 completes -> Checkpoint #3 hits 429 on gemini
    #    -> git stash + 5h cooldown on gemini + failover to claude preserving decisions & unverified -> completed!
    final = engine.resume_after_flaw(
        run["id"],
        resolution_note="Exigir `version >= 2` com adaptador de compatibilidade explícito.",
        background=False,
    )
    assert final["run"]["status"] == "completed"
    assert all(c["status"] == "completed" for c in final["checkpoints"])

    # Verify 429 failover rotated active provider from gemini -> claude
    assert final["run"]["active_provider"] == "claude"
    assert final["checkpoints"][2]["provider"] == "claude"
    assert final["checkpoints"][2]["model_name"] == "opus[1m] · high"
    assert final["checkpoints"][2]["stash_ref"] != ""

    # Verify 5h cooldown is active on gemini
    gemini_cd = engine.cooldown.get_state("gemini")
    assert gemini_cd["status"] == "cooldown"
    assert gemini_cd["remaining_seconds"] > 4 * 3600

    # Verify the backup was kept and local changes survived without advancing HEAD.
    diff_info = engine.git_guard.get_diff_summary(project_repo)
    assert any("agent-tide:failover:" in s for s in diff_info["stashes"])
    assert subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=project_repo) == initial_head
    assert engine.git_guard.has_changes(project_repo)
    assert (project_repo / ".agent-tide-sim/checkpoint_3_partial_wip.tmp").is_file()

    # Verify decisions & [NÃO VERIFICADO] items were preserved across failover in SQLite
    assert len(final["decisions"]) >= 3
    final_unverified = [c for c in final["critiques"] if c["kind"] == "unverified"]
    assert len(final_unverified) >= initial_unverified_count
    assert "Preservadas" in final["checkpoints"][2]["summary"]
