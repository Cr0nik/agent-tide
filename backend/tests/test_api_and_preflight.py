"""FastAPI integration tests (REST endpoints, partial subscriptions preflight, Dry-Run flow)."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from backend.app import create_app
from backend.db.store import StateStore
from backend.orchestrator.adapters.mock_cli import MockCLIAdapter
from backend.orchestrator.engine import OrchestratorEngine


def test_api_health_providers_and_dry_run_endpoints(tmp_path: Path) -> None:
    store = StateStore(db_path=tmp_path / "api_test.db")
    engine = OrchestratorEngine(
        store=store,
        home_dir=tmp_path / "empty_home",
        mock_adapter=MockCLIAdapter(),
        dry_run_step_delay_s=0.0,
    )
    app = create_app(store=store, engine=engine, dry_run_step_delay_s=0.0)
    client = TestClient(app)

    # 1. Health check confirms WAL mode
    h = client.get("/api/health")
    assert h.status_code == 200
    assert h.json()["ok"] is True
    assert h.json()["wal_mode"] == "wal"

    # 2. Providers preflight never crashes even with missing/logged-out subscriptions
    p = client.get("/api/providers?refresh=true")
    assert p.status_code == 200
    provs = p.json()["providers"]
    assert len(provs) == 3
    for item in provs:
        assert item["status"] in {"ready", "needs_login", "not_installed", "cooldown", "disabled"}
        assert set(item["economy"].keys()) == {"rules", "skills", "handoff_mcp", "browser_mcp", "context_mode", "codegraph", "rtk"}

    # 3. Reorder providers rail
    ro = client.put("/api/providers/order", json={"order": ["claude", "gemini", "codex"]})
    assert ro.status_code == 200
    assert ro.json()["order"] == ["claude", "gemini", "codex"]

    # 4. Create & Plan Dry-Run via HTTP
    cr = client.post(
        "/api/runs",
        json={
            "goal": "Validar API completa do Agent Tide",
            "project_dir": str(tmp_path),
            "mode": "eco",
            "cross_review": True,
            "dry_run": True,
        },
    )
    assert cr.status_code == 200
    run_id = cr.json()["run"]["id"]

    pl = client.post(f"/api/runs/{run_id}/plan")
    assert pl.status_code == 200
    assert pl.json()["run"]["status"] == "awaiting_approval"
    assert len(pl.json()["checkpoints"]) == 3
    assert len(pl.json()["critiques"]) >= 4

    # 5. Diff endpoint responds gracefully on non-git folder
    df = client.get(f"/api/runs/{run_id}/diff")
    assert df.status_code == 200
    assert df.json()["is_git_repo"] is False
