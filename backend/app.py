"""FastAPI + SSE backend server for Agent Tide (default port 8420)."""

from __future__ import annotations

import asyncio
import json
import queue
import sys
from pathlib import Path
from typing import Any, AsyncIterator

from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse

_REPO_ROOT = Path(__file__).resolve().parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from backend.db.store import StateStore
from backend.orchestrator.engine import OrchestratorEngine
from backend.orchestrator.models import (
    AdjustPlanRequest,
    ApproveRunRequest,
    CreateRunRequest,
    ProviderOrderRequest,
    ResumeFlawRequest,
    RevalidateRequest,
)
from backend.paths import get_repo_root


def create_app(
    *,
    store: StateStore | None = None,
    engine: OrchestratorEngine | None = None,
    dry_run_step_delay_s: float = 0.45,
) -> FastAPI:
    app = FastAPI(
        title="Agent Tide API",
        version="0.1.0",
        description="Local subscription-only multi-agent orchestrator (Gemini, Claude, ChatGPT).",
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=[
            "http://localhost:5173",
            "http://127.0.0.1:5173",
            "http://localhost:4173",
            "http://127.0.0.1:4173",
        ],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    state_store = store or StateStore()
    orch = engine or OrchestratorEngine(
        store=state_store, dry_run_step_delay_s=dry_run_step_delay_s
    )
    app.state.store = state_store
    app.state.engine = orch

    @app.get("/api/health")
    def health() -> dict[str, Any]:
        return {
            "ok": True,
            "wal_mode": state_store.get_journal_mode(),
            "default_project_dir": str(get_repo_root()),
        }

    # ---- Providers ----
    @app.get("/api/providers")
    def get_providers(refresh: bool = False) -> dict[str, Any]:
        return {
            "order": orch.get_provider_order(),
            "providers": orch.list_providers_status(refresh=refresh),
        }

    @app.put("/api/providers/order")
    def put_provider_order(body: ProviderOrderRequest) -> dict[str, Any]:
        order = orch.set_provider_order(body.order)
        return {
            "order": order,
            "providers": orch.list_providers_status(refresh=False),
        }

    @app.post("/api/providers/revalidate")
    def post_revalidate(body: RevalidateRequest) -> dict[str, Any]:
        return orch.revalidate_and_propagate(
            provider=body.provider,
            workspace_dir=body.workspace_dir,
            fix_gemini_oauth=body.fix_gemini_oauth,
        )

    @app.post("/api/providers/{provider}/unlock")
    def post_unlock_provider(provider: str) -> dict[str, Any]:
        if provider not in orch.adapters:
            raise HTTPException(status_code=404, detail=f"Provedor '{provider}' desconhecido.")
        cd = orch.unlock_provider(provider)
        return {"cooldown": cd, "providers": orch.list_providers_status(refresh=False)}

    # ---- Runs ----
    @app.get("/api/runs")
    def list_runs(limit: int = Query(default=20, ge=1, le=100)) -> dict[str, Any]:
        return {"runs": state_store.list_runs(limit=limit)}

    @app.post("/api/runs")
    def create_run(body: CreateRunRequest) -> dict[str, Any]:
        order = body.provider_order or orch.get_provider_order()
        run = state_store.create_run(
            goal=body.goal,
            project_dir=body.project_dir,
            title=body.title,
            mode=body.mode,
            cross_review=body.cross_review,
            dry_run=body.dry_run,
            provider_order=order,
        )
        orch._emit(
            "run.created",
            run_id=run["id"],
            provider=run.get("active_provider") or "",
            payload={"goal": run["goal"], "dry_run": run["dry_run"], "mode": run["mode"]},
        )
        return state_store.get_run_snapshot(run["id"])  # type: ignore[return-value]

    @app.get("/api/runs/{run_id}")
    def get_run(run_id: str) -> dict[str, Any]:
        snap = state_store.get_run_snapshot(run_id)
        if not snap:
            raise HTTPException(status_code=404, detail=f"Run '{run_id}' não encontrada.")
        return snap

    @app.post("/api/runs/{run_id}/plan")
    def plan_run(run_id: str) -> dict[str, Any]:
        try:
            return orch.run_plan(run_id)
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=str(exc))

    @app.post("/api/runs/{run_id}/adjust")
    def adjust_plan(run_id: str, body: AdjustPlanRequest) -> dict[str, Any]:
        try:
            return orch.run_plan(run_id, feedback=body.feedback)
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=str(exc))

    @app.post("/api/runs/{run_id}/approve")
    def approve_run(run_id: str, body: ApproveRunRequest) -> dict[str, Any]:
        try:
            return orch.approve_and_start_background(run_id, adjustment_note=body.adjustment_note)
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=str(exc))

    @app.post("/api/runs/{run_id}/pause")
    def pause_run(run_id: str) -> dict[str, Any]:
        try:
            return orch.pause_run(run_id)
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=str(exc))

    @app.post("/api/runs/{run_id}/resume-flaw")
    def resume_flaw(run_id: str, body: ResumeFlawRequest) -> dict[str, Any]:
        try:
            if body.action == "replan":
                return orch.run_plan(run_id, feedback=body.resolution_note)
            return orch.resume_after_flaw(
                run_id,
                resolution_note=body.resolution_note,
                critique_id=body.critique_id,
                background=True,
            )
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=str(exc))

    @app.post("/api/runs/{run_id}/failover")
    def failover_run(run_id: str) -> dict[str, Any]:
        try:
            return orch.force_failover(run_id)
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=str(exc))

    @app.get("/api/runs/{run_id}/diff")
    def get_run_diff(run_id: str) -> dict[str, Any]:
        run = state_store.get_run(run_id)
        if not run:
            raise HTTPException(status_code=404, detail=f"Run '{run_id}' não encontrada.")
        return orch.git_guard.get_diff_summary(run["project_dir"])

    # ---- Real-Time SSE Stream ----
    @app.get("/api/events/stream")
    async def stream_events(run_id: str | None = None) -> StreamingResponse:
        sub = orch.bus.subscribe()

        async def event_generator() -> AsyncIterator[str]:
            try:
                yield f"event: connected\ndata: {json.dumps({'ok': True, 'run_id': run_id})}\n\n"
                while True:
                    try:
                        evt = await asyncio.to_thread(sub.get, True, 15.0)
                        if run_id and evt.get("run_id") and evt.get("run_id") != run_id:
                            continue
                        payload = json.dumps(evt, ensure_ascii=False)
                        yield f"event: {evt.get('event_type', 'message')}\ndata: {payload}\n\n"
                    except queue.Empty:
                        yield ": keepalive\n\n"
            except asyncio.CancelledError:
                pass
            finally:
                orch.bus.unsubscribe(sub)

        return StreamingResponse(
            event_generator(),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "Connection": "keep-alive",
                "X-Accel-Buffering": "no",
            },
        )

    return app


app = create_app()

if __name__ == "__main__":
    import uvicorn

    uvicorn.run("backend.app:app", host="127.0.0.1", port=8420, reload=False)
