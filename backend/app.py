"""FastAPI + SSE backend server for Agent Tide (default port 8420)."""

from __future__ import annotations

import asyncio
import json
import os
import queue
import sys
from pathlib import Path
from time import monotonic
from typing import Any, AsyncIterator

from fastapi import FastAPI, File, Form, HTTPException, Query, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, Response, StreamingResponse

_REPO_ROOT = Path(__file__).resolve().parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from backend.db.store import StateStore
from backend.orchestrator.artifacts import output_folder, published_file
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
    AppSettingsUpdateRequest,
    ApproveRunRequest,
    CreateChatRequest,
    CreateRunRequest,
    CreateWorktreeRequest,
    EditChatMessageRequest,
    OrchestratorSettingsRequest,
    PromoteChatRequest,
    ProviderOrderRequest,
    ReorderChatsRequest,
    ResumeFlawRequest,
    ResumeRunRequest,
    RevalidateRequest,
    ReviewPlanRequest,
    SendChatMessageRequest,
    SwitchBranchRequest,
    UpdateChatRequest,
    VoiceCallTurnRequest,
    VoiceTTSRequest,
    VoiceWarmupRequest,
)
from backend.orchestrator.voice import (
    VOICE_PRESETS,
    build_jarvis_greeting,
    clear_tts_cache,
    detect_voice_capabilities,
    synthesize_speech_mp3,
    transcribe_audio_bytes,
    warmup_voice_engine,
)
from backend.paths import get_repo_root, get_user_home
from backend.scripts.bootstrap_economy import bootstrap_economy


def create_app(
    *,
    store: StateStore | None = None,
    engine: OrchestratorEngine | None = None,
    dry_run_step_delay_s: float = 0.45,
    warmup_voice: bool = False,
    auto_sync_economy: bool = False,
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
        allow_origin_regex=r"^https?://(localhost|127\.0\.0\.1|\[::1\])(:\d+)?$",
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
            "service": "agent-tide",
            "pid": os.getpid(),
            "quota_api": True,
            "wal_mode": state_store.get_journal_mode(),
            "default_project_dir": default_dir,
            "default_branch": branch_info.get("current_branch", ""),
        }

    # ---- Providers ----
    @app.get("/api/providers")
    def get_providers(refresh: bool = False, refresh_quota: bool | None = None) -> dict[str, Any]:
        return {
            "order": orch.get_provider_order(),
            "providers": orch.list_providers_status(
                refresh=refresh,
                include_quota=True,
                refresh_quota=refresh_quota,
            ),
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
            install_missing=body.install_missing,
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
        updated = orch.update_orchestrator_settings(
            mode=body.mode,
            cross_review=body.cross_review,
            dry_run=body.dry_run,
            default_project_dir=body.default_project_dir,
            model_profiles=body.model_dump(exclude_none=True).get("model_profiles"),
        )
        if body.dry_run is not None:
            state_store.update_app_settings({"default_dry_run": bool(body.dry_run)})
        return updated

    @app.get("/api/usage/summary")
    def get_usage_summary(refresh: bool = False) -> dict[str, Any]:
        providers = orch.list_providers_status(
            refresh=False,
            include_quota=True,
            refresh_quota=refresh,
        )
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

    @app.post("/api/usage/refresh")
    def post_refresh_usage(provider: str | None = None) -> dict[str, Any]:
        if provider and provider not in orch.adapters:
            raise HTTPException(status_code=404, detail=f"Provedor '{provider}' desconhecido.")
        providers = orch.refresh_quotas(provider=provider)
        return {
            "order": orch.get_provider_order(),
            "providers": providers,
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

    @app.post("/api/runs/{run_id}/resume")
    def resume_run(run_id: str, body: ResumeRunRequest | None = None) -> dict[str, Any]:
        try:
            note = body.user_note if body else ""
            return orch.resume_run_background(run_id, user_note=note)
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
            permission_mode=body.permission_mode,
            web_search_enabled=body.web_search_enabled,
            browser_enabled=body.browser_enabled,
        )

    @app.get("/api/chats/{thread_id}")
    def get_chat(thread_id: str) -> dict[str, Any]:
        snap = chats.get_snapshot(thread_id)
        if not snap:
            raise HTTPException(status_code=404, detail=f"Conversa '{thread_id}' não encontrada.")
        return snap

    @app.post("/api/chats/reorder")
    def reorder_chats(body: ReorderChatsRequest) -> dict[str, Any]:
        threads = state_store.reorder_chat_threads(body.thread_ids)
        return {"threads": threads}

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
            service_tier=body.service_tier,
            branch_name=body.branch_name,
            worktree_path=body.worktree_path,
            dry_run=body.dry_run,
            plan_mode=body.plan_mode,
            orchestrator_enabled=body.orchestrator_enabled,
            orchestrator_mode=body.orchestrator_mode,
            permission_mode=body.permission_mode,
            web_search_enabled=body.web_search_enabled,
            browser_enabled=body.browser_enabled,
            pinned=body.pinned,
            color=body.color,
            sort_order=body.sort_order,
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

    @app.post("/api/chats/{thread_id}/attachments")
    async def upload_chat_attachments(
        thread_id: str,
        files: list[UploadFile] = File(...),
    ) -> dict[str, Any]:
        if not state_store.get_chat_thread(thread_id):
            raise HTTPException(status_code=404, detail=f"Conversa '{thread_id}' não encontrada.")
        saved: list[dict[str, Any]] = []
        for f in files[:10]:
            raw = await f.read()
            try:
                att = chats.save_attachment(
                    thread_id,
                    filename=f.filename or "arquivo",
                    raw_bytes=raw,
                    mime_type=f.content_type or "",
                )
                saved.append(att)
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc))
        return {"attachments": saved}

    @app.get("/api/chats/{thread_id}/attachments/{attachment_id}")
    def get_chat_attachment_file(
        thread_id: str,
        attachment_id: str,
        download: bool = Query(default=False),
    ) -> FileResponse:
        resolved = chats.resolve_attachment_file(thread_id, attachment_id)
        if not resolved:
            raise HTTPException(status_code=404, detail="Anexo não encontrado.")
        file_path, mime_type, original_name = resolved
        return FileResponse(
            path=str(file_path),
            media_type=mime_type,
            filename=original_name,
            content_disposition_type="attachment" if download else "inline",
            headers={"X-Content-Type-Options": "nosniff"},
        )

    @app.get("/api/chats/{thread_id}/artifacts/{message_id}/{name}")
    def open_artifact(
        thread_id: str,
        message_id: str,
        name: str,
        download: bool = Query(default=False),
    ) -> FileResponse:
        with state_store.connect() as conn:
            row = conn.execute(
                "SELECT metadata FROM chat_messages WHERE thread_id=? AND id=? AND role='assistant'",
                (thread_id, message_id),
            ).fetchone()
        artifacts = json.loads(row["metadata"]).get("artifacts", []) if row else []
        artifact = next((item for item in artifacts if item["name"] == name), None)
        if not artifact:
            raise HTTPException(status_code=404, detail="Artefato não encontrado.")
        path = published_file(output_folder(state_store.db_path, thread_id, message_id), name)
        if path is None:
            raise HTTPException(status_code=404, detail="Artefato não encontrado.")
        mime = str(artifact.get("mime_type") or "application/octet-stream")
        is_raster_image = mime.startswith("image/") and mime != "image/svg+xml"
        csp = (
            "default-src 'none'; img-src 'self' data:; style-src 'unsafe-inline'"
            if is_raster_image
            else "sandbox allow-scripts; default-src 'none'; img-src 'self' data:; style-src 'unsafe-inline'; script-src 'unsafe-inline'"
        )
        return FileResponse(
            path,
            media_type=mime,
            filename=name,
            content_disposition_type="attachment" if download else "inline",
            headers={"Content-Security-Policy": csp, "X-Content-Type-Options": "nosniff"},
        )

    @app.delete("/api/chats/{thread_id}/attachments/{attachment_id}")
    def delete_chat_attachment_file(thread_id: str, attachment_id: str) -> dict[str, Any]:
        ok = chats.delete_attachment(thread_id, attachment_id)
        if not ok:
            raise HTTPException(status_code=404, detail="Anexo não encontrado.")
        return {"ok": True}

    @app.post("/api/chats/{thread_id}/messages")
    def send_chat_message(thread_id: str, body: SendChatMessageRequest) -> dict[str, Any]:
        started_at = monotonic() - body.preparation_ms / 1000
        try:
            with chats.turn_lock(thread_id):
                return chats.send_message(
                    thread_id,
                    content=body.content,
                    attachment_ids=body.attachment_ids,
                    provider=body.provider,
                    model=body.model,
                    effort=body.effort,
                    dry_run=body.dry_run,
                    plan_mode=body.plan_mode,
                    orchestrator_enabled=body.orchestrator_enabled,
                    permission_mode=body.permission_mode,
                    web_search_enabled=body.web_search_enabled,
                    browser_enabled=body.browser_enabled,
                    started_at=started_at,
                )
        except ValueError as exc:
            msg = str(exc)
            status = 404 if "não encontrada" in msg else 400
            raise HTTPException(status_code=status, detail=msg)

    @app.post("/api/chats/{thread_id}/messages/{message_id}/review")
    def review_chat_plan(thread_id: str, message_id: str, body: ReviewPlanRequest) -> dict[str, Any]:
        try:
            with chats.turn_lock(thread_id):
                return chats.review_plan(thread_id, message_id, body.action, body.content)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    @app.patch("/api/chats/{thread_id}/messages/{message_id}")
    def edit_chat_message(thread_id: str, message_id: str, body: EditChatMessageRequest) -> dict[str, Any]:
        lock = chats.turn_lock(thread_id)
        if not lock.acquire(blocking=False):
            raise HTTPException(status_code=409, detail="Aguarde a resposta atual terminar.")
        try:
            return chats.send_message(thread_id, content=body.content, edit_message_id=message_id)
        except ValueError as exc:
            raise HTTPException(status_code=404 if "não encontrada" in str(exc) else 409, detail=str(exc))
        finally:
            lock.release()

    @app.post("/api/chats/{thread_id}/messages/{message_id}/retry")
    def retry_chat_message(thread_id: str, message_id: str) -> dict[str, Any]:
        lock = chats.turn_lock(thread_id)
        if not lock.acquire(blocking=False):
            raise HTTPException(status_code=409, detail="Aguarde a tentativa atual terminar.")
        try:
            return chats.send_message(thread_id, retry_message_id=message_id)
        except ValueError as exc:
            msg = str(exc)
            status = 404 if "não encontrada" in msg else 409
            raise HTTPException(status_code=status, detail=msg)
        finally:
            lock.release()

    @app.post("/api/chats/{thread_id}/stop")
    def stop_chat(thread_id: str) -> dict[str, Any]:
        try:
            return chats.stop_thread(thread_id)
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

    # ---- Persistent Local User Profile & App Settings ----
    @app.get("/api/settings/app")
    def get_app_settings() -> dict[str, Any]:
        return state_store.get_app_settings()

    @app.put("/api/settings/app")
    def put_app_settings(body: AppSettingsUpdateRequest) -> dict[str, Any]:
        patch = body.model_dump(exclude_none=True)
        updated = state_store.update_app_settings(patch)
        if "default_dry_run" in patch:
            orch.update_orchestrator_settings(dry_run=bool(patch["default_dry_run"]))
        if "voice_pronunciation" in patch or "voice_custom_greeting" in patch or "user_name" in patch:
            clear_tts_cache()
        return updated

    # ---- J.A.R.V.I.S Voice: Local STT (CPU/GPU), Neural TTS & Real-Time Streaming Call Turn ----
    @app.get("/api/voice/presets")
    def list_voice_presets() -> dict[str, Any]:
        return {"presets": list(VOICE_PRESETS.values())}

    @app.get("/api/voice/capabilities")
    def voice_capabilities() -> dict[str, Any]:
        return detect_voice_capabilities()

    @app.post("/api/voice/warmup")
    async def voice_warmup(body: VoiceWarmupRequest) -> dict[str, Any]:
        user_cfg = state_store.get_app_settings()
        result = await asyncio.to_thread(warmup_voice_engine, body.compute_mode)
        # Pre-cache opening greeting MP3 with user's name & pronunciation so Call Mode speaks immediately
        greeting = build_jarvis_greeting(
            body.project_name,
            user_name=user_cfg.get("user_name", ""),
            custom_greeting=user_cfg.get("voice_custom_greeting", ""),
        )
        try:
            await synthesize_speech_mp3(
                greeting,
                preset_id=body.preset_id,
                pronunciation=user_cfg.get("voice_pronunciation", "Javis"),
            )
        except Exception:
            pass
        return {**result, "greeting": greeting}

    @app.post("/api/voice/tts")
    async def voice_tts(body: VoiceTTSRequest) -> Response:
        user_cfg = state_store.get_app_settings()
        pronunciation = (
            body.pronunciation
            if body.pronunciation is not None and body.pronunciation.strip()
            else user_cfg.get("voice_pronunciation", "Javis")
        )
        try:
            mp3_bytes, _ = await synthesize_speech_mp3(
                body.text,
                preset_id=body.preset_id,
                pronunciation=pronunciation,
            )
            if not mp3_bytes:
                raise HTTPException(status_code=400, detail="Texto vazio para síntese de voz.")
            return Response(content=mp3_bytes, media_type="audio/mpeg")
        except HTTPException:
            raise
        except Exception as exc:
            raise HTTPException(status_code=503, detail=f"Falha ao sintetizar voz neural: {exc}")

    @app.post("/api/voice/transcribe")
    async def voice_transcribe(
        audio: UploadFile = File(...),
        language: str = Form(default="pt"),
        compute_mode: str = Form(default="cpu"),
    ) -> dict[str, Any]:
        raw = await audio.read()
        if not raw:
            return {
                "text": "",
                "elapsed_ms": 0.0,
                "actual_device": "cpu",
                "model_name": "base",
                "fallback_reason": None,
            }
        try:
            return await asyncio.to_thread(
                transcribe_audio_bytes,
                raw,
                filename=audio.filename or "audio.webm",
                language=language,
                compute_mode=compute_mode,
            )
        except Exception as exc:
            raise HTTPException(status_code=500, detail=f"Falha na transcrição local: {exc}")

    @app.post("/api/voice/call/turn")
    async def voice_call_turn(body: VoiceCallTurnRequest) -> StreamingResponse:
        if not state_store.get_chat_thread(body.thread_id):
            raise HTTPException(status_code=404, detail="Conversa não encontrada.")

        async def sse_gen() -> AsyncIterator[str]:
            q: queue.Queue[dict[str, Any] | None] = queue.Queue()

            def _worker() -> None:
                try:
                    with chats.turn_lock(body.thread_id):
                        chats.send_voice_turn(body.thread_id, body.content, q.put)
                except Exception as exc:
                    q.put({"type": "error", "error": str(exc)})
                finally:
                    q.put(None)

            import threading as _th

            _th.Thread(target=_worker, daemon=True).start()
            while True:
                item = await asyncio.to_thread(q.get)
                if item is None:
                    break
                yield f"data: {json.dumps(item, ensure_ascii=False)}\n\n"

        return StreamingResponse(
            sse_gen(),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "Connection": "keep-alive",
                "X-Accel-Buffering": "no",
            },
        )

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

    if auto_sync_economy:
        import threading as _eco_th

        def _sync_economy_bg() -> None:
            try:
                bootstrap_economy(
                    home_dir=None if orch.home_dir == get_user_home() else orch.home_dir,
                    workspace_dir=get_repo_root(),
                    install_missing=True,
                    index_workspace=True,
                )
                orch.list_providers_status(refresh=True, include_quota=False)
            except Exception:
                pass

        _eco_th.Thread(target=_sync_economy_bg, daemon=True, name="economy-bootstrap").start()

    if warmup_voice:
        import threading as _bg_th

        def _prewarm_voice_bg() -> None:
            try:
                user_cfg = state_store.get_app_settings()
                mode = str(user_cfg.get("voice_engine_mode") or "browser")
                # Only load local Whisper at boot if user selected CPU/GPU local mode (0% CPU in browser mode!)
                if mode in {"cpu", "gpu"}:
                    warmup_voice_engine(mode)
                greeting = build_jarvis_greeting(
                    user_name=user_cfg.get("user_name", ""),
                    custom_greeting=user_cfg.get("voice_custom_greeting", ""),
                )
                asyncio.run(
                    synthesize_speech_mp3(
                        greeting,
                        preset_id=user_cfg.get("voice_preset_id", "jarvis_pt"),
                        pronunciation=user_cfg.get("voice_pronunciation", "Javis"),
                    )
                )
            except Exception:
                pass

        _bg_th.Thread(target=_prewarm_voice_bg, daemon=True, name="voice-warmup").start()

    return app


_IN_TEST = "pytest" in sys.modules or bool(os.environ.get("PYTEST_CURRENT_TEST"))
app = create_app(
    warmup_voice=not _IN_TEST,
    auto_sync_economy=(not _IN_TEST) and (os.environ.get("AGENT_TIDE_NO_AUTO_SYNC") != "1"),
)

if __name__ == "__main__":
    import uvicorn

    host = os.environ.get("AGENT_TIDE_HOST", "127.0.0.1")
    port = int(
        os.environ.get("AGENT_TIDE_BACKEND_PORT")
        or os.environ.get("BACKEND_PORT")
        or os.environ.get("PORT")
        or "8420"
    )
    reload_enabled = os.environ.get("AGENT_TIDE_RELOAD", "0") == "1"
    uvicorn.run("backend.app:app", host=host, port=port, reload=reload_enabled)
