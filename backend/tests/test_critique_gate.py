"""Tests for the deterministic Critique Gate blocking plans without `## Crítica & Premissas`."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient

from backend.app import create_app
from backend.db.store import StateStore
from backend.orchestrator.adapters.base import AdapterResult
from backend.orchestrator.adapters.mock_cli import MockCLIAdapter
from backend.orchestrator.critique_gate import validate_and_parse_plan
from backend.orchestrator.engine import OrchestratorEngine


def test_critique_gate_rejects_missing_and_empty_block() -> None:
    missing = "# Plano\n\n## Checkpoints\n1. **Passo 1** — fazer algo\n"
    res = validate_and_parse_plan(missing)
    assert res.passed is False
    assert any("Crítica & Premissas" in r for r in res.reasons)

    empty_section = "# Plano\n\n## Crítica & Premissas\n\n## Checkpoints\n1. **Passo 1** — fazer\n"
    res2 = validate_and_parse_plan(empty_section)
    assert res2.passed is False


def test_engine_blocks_plan_permanently_when_critique_missing(tmp_path: Path) -> None:
    class AlwaysMissingCritiqueMock(MockCLIAdapter):
        def simulate_plan(self, **kwargs):  # type: ignore[override]
            return AdapterResult(
                ok=True,
                provider=kwargs["provider"],
                model=kwargs["model"],
                output_text="# Plano sem crítica\n\n## Checkpoints\n1. **Algo** — fazer\n",
            )

    store = StateStore(db_path=tmp_path / "gate_block.db")
    engine = OrchestratorEngine(
        store=store,
        home_dir=tmp_path,
        mock_adapter=AlwaysMissingCritiqueMock(),
        dry_run_step_delay_s=0.0,
    )
    run = store.create_run(
        goal="Testar bloqueio Critique Gate",
        project_dir=str(tmp_path),
        dry_run=True,
        cross_review=False,
    )
    snap = engine.run_plan(run["id"])
    assert snap["run"]["status"] == "failed"
    assert "Critique Gate" in snap["run"]["last_error"]
    rejected_events = [e for e in snap["events"] if e["event_type"] == "critique_gate.rejected"]
    assert len(rejected_events) == 2


def test_engine_recovers_after_critique_gate_rejection_revision(tmp_path: Path) -> None:
    store = StateStore(db_path=tmp_path / "gate_recover.db")
    engine = OrchestratorEngine(
        store=store,
        home_dir=tmp_path,
        mock_adapter=MockCLIAdapter(missing_critique_once=True),
        dry_run_step_delay_s=0.0,
    )
    run = store.create_run(
        goal="Testar revisão automática no Critique Gate",
        project_dir=str(tmp_path),
        dry_run=True,
        cross_review=False,
    )
    snap = engine.run_plan(run["id"])
    assert snap["run"]["status"] == "awaiting_approval"
    event_types = [e["event_type"] for e in snap["events"]]
    assert "critique_gate.rejected" in event_types
    assert "critique_gate.passed" in event_types


@pytest.mark.parametrize("retry_succeeds", [False, True])
def test_empty_gemini_plan_reports_denial_and_invoked_profile(tmp_path: Path, monkeypatch, retry_succeeds: bool) -> None:
    store = StateStore(db_path=tmp_path / "gemini_plan.db")
    engine = OrchestratorEngine(store=store, home_dir=tmp_path)
    engine.update_orchestrator_settings(mode="standard", cross_review=False)
    monkeypatch.setattr(engine, "_select_provider", lambda *args, **kwargs: "gemini")
    monkeypatch.setattr(engine.adapters["gemini"], "resolve_binary", lambda: "agy.exe")

    empty = {"status": "SUCCESS", "response": "", "denied_actions": [{"action": "read_file"}]}
    mock_plan = engine.mock_adapter.simulate_plan(run_id="fixture", provider="gemini", model="fixture", goal="Teste")
    revised = {"status": "SUCCESS", "response": mock_plan.output_text} if retry_succeeds else empty
    execute = Mock(side_effect=[
        subprocess.CompletedProcess([], 0, json.dumps(result), "") for result in (empty, revised)
    ])
    monkeypatch.setattr(subprocess, "run", execute)

    client = TestClient(create_app(store=store, engine=engine))
    thread = client.post("/api/chats", json={
        "provider": "gemini", "model": "gemini-4-neon-medium", "effort": "medium",
        "dry_run": False, "orchestrator_enabled": True, "project_dir": str(tmp_path),
    }).json()["thread"]
    response = client.post(f"/api/chats/{thread['id']}/messages", json={"content": "Planejar alteração"})
    assert response.is_success
    snapshot = response.json()
    run = snapshot["linked_run"]
    for invocation in execute.call_args_list:
        command = invocation.args[0]
        assert command[command.index("--model") + 1] == "gemini-4-neon-xhigh"
        assert command[command.index("--effort") + 1] == "xhigh"
        assert command[command.index("--mode") + 1] == "plan"
    assert execute.call_count == 2
    first_prompt = execute.call_args_list[0].args[0][-1]
    retry_prompt = execute.call_args_list[1].args[0][-1]
    for prompt in (first_prompt, retry_prompt):
        assert "o Agent Tide já executou `read_state(run_id)`" in prompt
        assert '"active_decisions": []' in prompt
        assert '"run_id": "' + run["run"]["id"] + '"' in prompt
    assert "Não chame ferramentas" not in first_prompt
    assert "Não chame ferramentas" in retry_prompt
    assert "Ações bloqueadas pelo CLI: read_file." in retry_prompt
    attempts = [event["payload"] for event in run["events"] if event["event_type"] == "run.planning_started"]
    assert [attempt["context_only"] for attempt in attempts] == [False, True]

    message = snapshot["messages"][-1]
    assert (message["model"], message["effort"]) == ("gemini-4-neon-xhigh", "xhigh")
    assert message["metadata"]["planner_attempt"] == 2
    assert snapshot["thread"]["effort"] == "medium"
    if retry_succeeds:
        assert run["run"]["status"] == "awaiting_approval"
        assert run["checkpoints"]
    else:
        assert run["run"]["status"] == "failed"
        assert run["run"]["plan_markdown"] == ""
        assert "Saída do Planejador está vazia." in message["content"]
        assert "read_file" in message["content"]
        assert not run["checkpoints"]
