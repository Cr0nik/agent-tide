"""Tests for the deterministic Critique Gate blocking plans without `## Crítica & Premissas`."""

from __future__ import annotations

from pathlib import Path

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
