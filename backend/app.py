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
from fastapi.responses import Response, StreamingResponse

_REPO_ROOT = Path(__file__).resolve().parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from backend.db.store import StateStore
from backend.orchestrator.chat_service import ChatService
from backend.orchestrator.customizations import (
    create_git_worktree,
    discover_local_git_projects,
    discover_mcps,
    discover_rules_and_hooks,
    discover_skills,
    inspect_git_branches,
    read_skill_content,
    switch_git_branch,
)
from backend.orchestrator.engine import OrchestratorEngine
from backend.orchestrator.models import (
    AddProjectRequest,
    AdjustPlanRequest,
    ApproveRunRequest,
    CreateChatRequest,
    CreateRunRequest,
    CreateWorktreeRequest,
    OrchestratorSettingsRequest,
    PromoteChatRequest,
    ProviderOrderRequest,
    ResumeFlawRequest,
    RevalidateRequest,
    SendChatMessageRequest,
    SwitchBranchRequest,
    UpdateChatRequest,
    VoiceTTSRequest,
)
from backend.orchestrator.voice import VOICE_PRESETS, synthesize_speech_mp3
from backend.paths import get_repo_root


def create_app(
    *,
    store: StateStore | None = None,
    engine: OrchestratorEngine | None = None,
    dry_run_step_delay_s: float = 0.45,
) -> FastAPI:
    app = FastAPI(
        title="Agent Tide API",
        version="0.2.0",
        description="Local subscription-only multi-agent orchestrator, chat workspace & customizations hub.",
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
    chats = ChatService(orch)
    app.state.store = state_store
    app.state.engine = orch
    app.state.chats = chats

    @app.get("/api/health")
    def health() -> dict[str, Any]:
        default_dir = str(get_repo_root())
        branch_info = inspect_git_branches(default_dir)
        return {
            "ok": True,
            "wal_mode": state_store.get_journal_mode(),
            "default_project_dir": default_dir,
            "default_branch": branch_info.get("current_branch", ""),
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

    # ---- Global Orchestrator Settings & Subscription Usage ----
    @app.get("/api/settings/orchestrator")
    def get_orchestrator_settings() -> dict[str, Any]:
        return orch.get_orchestrator_settings()

    @app.put("/api/settings/orchestrator")
    def put_orchestrator_settings(body: OrchestratorSettingsRequest) -> dict[str, Any]:
        return orch.update_orchestrator_settings(
            mode=body.mode,
            cross_review=body.cross_review,
            dry_run=body.dry_run,
            default_project_dir=body.default_project_dir,
        )

    @app.get("/api/usage/summary")
    def get_usage_summary() -> dict[str, Any]:
        providers = orch.list_providers_status(refresh=False)
        return {
            "providers": [
                {
                    "provider": p["provider"],
                    "display_name": p["display_name"],
                    "status": p["status"],
                    "authenticated": p["authenticated"],
                    "remaining_seconds": p["remaining_seconds"],
                    "cooldown_until": p["cooldown_until"],
                    "usage": p.get("usage", {}),
                }
                for p in providers
            ]
        }

    # ---- Orchestrated Runs ----
    @app.get("/api/runs")
    def list_runs(limit: int = Query(default=25, ge=1, le=100)) -> dict[str, Any]:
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

    # ---- Direct Chats & Project-by-Branch Threads ----
    @app.get("/api/chats")
    def list_chats(limit: int = Query(default=60, ge=1, le=200)) -> dict[str, Any]:
        return {"threads": state_store.list_chat_threads(limit=limit)}

    @app.post("/api/chats")
    def create_chat(body: CreateChatRequest) -> dict[str, Any]:
        return chats.create_thread(
            title=body.title,
            kind=body.kind,
            project_dir=body.project_dir,
            branch_name=body.branch_name,
            worktree_path=body.worktree_path,
            provider=body.provider,
            model=body.model,
            effort=body.effort,
            dry_run=body.dry_run,
            plan_mode=body.plan_mode,
            orchestrator_enabled=body.orchestrator_enabled,
        )

    @app.get("/api/chats/{thread_id}")
    def get_chat(thread_id: str) -> dict[str, Any]:
        snap = chats.get_snapshot(thread_id)
        if not snap:
            raise HTTPException(status_code=404, detail=f"Conversa '{thread_id}' não encontrada.")
        return snap

    @app.patch("/api/chats/{thread_id}")
    def patch_chat(thread_id: str, body: UpdateChatRequest) -> dict[str, Any]:
        updated = state_store.update_chat_thread(
            thread_id,
            title=body.title,
            kind=body.kind,
            project_dir=body.project_dir,
            provider=body.provider,
            model=body.model,
            effort=body.effort,
            branch_name=body.branch_name,
            worktree_path=body.worktree_path,
            dry_run=body.dry_run,
            plan_mode=body.plan_mode,
            orchestrator_enabled=body.orchestrator_enabled,
            pinned=body.pinned,
        )
        if not updated:
            raise HTTPException(status_code=404, detail=f"Conversa '{thread_id}' não encontrada.")
        return chats.get_snapshot(thread_id)  # type: ignore[return-value]

    @app.delete("/api/chats/{thread_id}")
    def delete_chat(thread_id: str) -> dict[str, Any]:
        ok = state_store.delete_chat_thread(thread_id)
        if not ok:
            raise HTTPException(status_code=404, detail=f"Conversa '{thread_id}' não encontrada.")
        return {"ok": True}

    @app.post("/api/chats/{thread_id}/messages")
    def send_chat_message(thread_id: str, body: SendChatMessageRequest) -> dict[str, Any]:
        try:
            return chats.send_message(
                thread_id,
                content=body.content,
                provider=body.provider,
                model=body.model,
                effort=body.effort,
                dry_run=body.dry_run,
                plan_mode=body.plan_mode,
                orchestrator_enabled=body.orchestrator_enabled,
            )
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=str(exc))

    @app.post("/api/chats/{thread_id}/promote")
    def promote_chat(thread_id: str, body: PromoteChatRequest) -> dict[str, Any]:
        try:
            return chats.promote_to_run(
                thread_id,
                mode=body.mode,
                cross_review=body.cross_review,
                dry_run=body.dry_run,
            )
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=str(exc))

    # ---- Projects, Branches & Worktrees ----
    @app.get("/api/projects")
    def list_projects() -> dict[str, Any]:
        saved = state_store.list_projects()
        if not saved:
            default_repo = get_repo_root()
            if default_repo.exists():
                state_store.add_project(str(default_repo), default_repo.name)
                saved = state_store.list_projects()
        discovered = discover_local_git_projects(home_dir=orch.home_dir)
        return {"projects": saved, "discovered": discovered}

    @app.post("/api/projects")
    def add_project(body: AddProjectRequest) -> dict[str, Any]:
        p = Path(body.path).expanduser()
        if not p.exists() or not p.is_dir():
            raise HTTPException(status_code=400, detail="Diretório não encontrado.")
        proj = state_store.add_project(str(p), body.name)
        return {"project": proj, "projects": state_store.list_projects()}

    @app.delete("/api/projects/{project_id}")
    def remove_project(project_id: str) -> dict[str, Any]:
        ok = state_store.delete_project(project_id)
        if not ok:
            raise HTTPException(status_code=404, detail="Projeto não encontrado.")
        return {"ok": True, "projects": state_store.list_projects()}

    @app.get("/api/projects/branches")
    def get_project_branches(project_dir: str = Query(..., min_length=1)) -> dict[str, Any]:
        return inspect_git_branches(project_dir)

    @app.post("/api/projects/branches/switch")
    def post_switch_branch(body: SwitchBranchRequest) -> dict[str, Any]:
        res = switch_git_branch(
            body.project_dir, body.branch_name, create_new=body.create_new
        )
        if not res.get("ok"):
            raise HTTPException(status_code=400, detail=res.get("error", "Erro ao trocar branch."))
        return res

    @app.post("/api/projects/worktree")
    def post_create_worktree(body: CreateWorktreeRequest) -> dict[str, Any]:
        res = create_git_worktree(body.project_dir, body.branch_name)
        if not res.get("ok"):
            raise HTTPException(status_code=400, detail=res.get("error", "Erro ao criar worktree."))
        return res

    # ---- Customizations Discovery (Skills, MCPs, Rules & Hooks) ----
    @app.get("/api/customizations/overview")
    def get_customizations_overview(project_dir: str | None = None) -> dict[str, Any]:
        return {
            "skills": discover_skills(home_dir=orch.home_dir, project_dir=project_dir),
            "mcps": discover_mcps(home_dir=orch.home_dir),
            "rules_and_hooks": discover_rules_and_hooks(
                home_dir=orch.home_dir, project_dir=project_dir
            ),
        }

    @app.get("/api/customizations/skill")
    def get_skill_detail(path: str = Query(..., min_length=1), project_dir: str | None = None) -> dict[str, Any]:
        detail = read_skill_content(path, home_dir=orch.home_dir, project_dir=project_dir)
        if not detail:
            raise HTTPException(status_code=404, detail="Skill não encontrada ou fora das pastas autorizadas.")
        return detail

    # ---- Jarvis Neural Voice TTS (Zero API Key) ----
    @app.get("/api/voice/presets")
    def list_voice_presets() -> dict[str, Any]:
        return {"presets": list(VOICE_PRESETS.values())}

    @app.post("/api/voice/tts")
    async def voice_tts(body: VoiceTTSRequest) -> Response:
        try:
            mp3_bytes, _ = await synthesize_speech_mp3(body.text, preset_id=body.preset_id)
            if not mp3_bytes:
                raise HTTPException(status_code=400, detail="Texto vazio para síntese de voz.")
            return Response(content=mp3_bytes, media_type="audio/mpeg")
        except HTTPException:
            raise
        except Exception as exc:
            raise HTTPException(status_code=503, detail=f"Falha ao sintetizar voz neural: {exc}")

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
