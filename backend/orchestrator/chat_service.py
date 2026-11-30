"""Direct chat & project-by-branch conversation service with seamless inline Orchestrator toggle."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from backend.orchestrator.customizations import inspect_git_branches
from backend.orchestrator.engine import OrchestratorEngine
from backend.paths import get_data_dir, get_repo_root


class ChatService:
    """Manages unified Gemini-style conversations (Direct Chat OR inline Orchestrated Runs)."""

    def __init__(self, engine: OrchestratorEngine) -> None:
        self.engine = engine
        self.store = engine.store

    def _get_lightweight_chat_cwd(self) -> Path:
        sandbox = get_data_dir() / "chat_sandbox"
        sandbox.mkdir(parents=True, exist_ok=True)
        return sandbox

    def get_snapshot(self, thread_id: str) -> dict[str, Any] | None:
        snap = self.store.get_chat_snapshot(thread_id)
        if not snap:
            return None
        linked_id = snap["thread"].get("linked_run_id") or ""
        snap["linked_run"] = self.store.get_run_snapshot(linked_id) if linked_id else None
        return snap

    def create_thread(
        self,
        *,
        title: str | None = None,
        kind: str = "normal",
        project_dir: str = "",
        branch_name: str = "",
        worktree_path: str = "",
        provider: str = "gemini",
        model: str = "",
        effort: str = "",
        dry_run: bool | None = None,
        plan_mode: bool = False,
        orchestrator_enabled: bool = False,
    ) -> dict[str, Any]:
        settings = self.engine.get_orchestrator_settings()
        use_dry = settings["dry_run"] if dry_run is None else dry_run

        adapter = self.engine.adapters.get(provider) or self.engine.adapters["gemini"]
        default_role = "planner" if (orchestrator_enabled or plan_mode or kind == "project_branch") else "executor"
        default_mode = settings["mode"] if (orchestrator_enabled or plan_mode or kind == "project_branch") else "eco"
        default_model, default_effort = adapter.resolve_profile(default_mode, default_role)
        resolved_model = model or default_model
        resolved_effort = effort or default_effort

        resolved_branch = branch_name
        if kind == "project_branch" and project_dir and not resolved_branch:
            binfo = inspect_git_branches(project_dir)
            resolved_branch = binfo.get("current_branch") or "main"

        thread = self.store.create_chat_thread(
            title=title,
            kind=kind,
            project_dir=project_dir,
            branch_name=resolved_branch,
            worktree_path=worktree_path,
            provider=provider,
            model=resolved_model,
            effort=resolved_effort,
            dry_run=use_dry,
            plan_mode=plan_mode,
            orchestrator_enabled=orchestrator_enabled,
        )
        self.engine._emit(
            "chat.created",
            provider=provider,
            payload={
                "thread_id": thread["id"],
                "kind": kind,
                "branch": resolved_branch,
                "orchestrator_enabled": orchestrator_enabled,
            },
        )
        return self.get_snapshot(thread["id"])  # type: ignore[return-value]

    def send_message(
        self,
        thread_id: str,
        *,
        content: str,
        provider: str | None = None,
        model: str | None = None,
        effort: str | None = None,
        dry_run: bool | None = None,
        plan_mode: bool | None = None,
        orchestrator_enabled: bool | None = None,
    ) -> dict[str, Any]:
        thread = self.store.get_chat_thread(thread_id)
        if not thread:
            raise ValueError(f"Conversa '{thread_id}' não encontrada.")

        settings = self.engine.get_orchestrator_settings()
        use_orch = (
            thread["orchestrator_enabled"]
            if orchestrator_enabled is None
            else orchestrator_enabled
        )
        use_plan = thread["plan_mode"] if plan_mode is None else plan_mode
        use_provider = provider or thread["provider"] or "gemini"
        adapter = self.engine.adapters.get(use_provider)
        if not adapter:
            raise ValueError(f"Provedor '{use_provider}' desconhecido.")

        default_model, default_effort = adapter.resolve_profile(settings["mode"], "planner")
        use_model = model or thread["model"] or default_model
        use_effort = effort or thread["effort"] or default_effort
        use_dry = thread["dry_run"] if dry_run is None else dry_run

        existing_msgs = self.store.list_chat_messages(thread_id)
        updates: dict[str, Any] = {
            "provider": use_provider,
            "model": use_model,
            "effort": use_effort,
            "dry_run": use_dry,
            "plan_mode": use_plan,
            "orchestrator_enabled": use_orch,
        }
        if not existing_msgs and thread["title"] in {"Nova Conversa", ""}:
            updates["title"] = content.strip().splitlines()[0][:56]
        self.store.update_chat_thread(thread_id, **updates)

        self.store.add_chat_message(
            thread_id=thread_id,
            role="user",
            content=content,
            provider=use_provider,
            model=use_model,
            effort=use_effort,
        )

        effective_project_dir = (
            thread.get("worktree_path")
            or thread["project_dir"]
            or settings["default_project_dir"]
            or str(get_repo_root())
        )

        # ---- Branch A: Orchestrator Mode ON -> Plan + Critique Gate inline inside this chat ----
        if use_orch:
            proj = effective_project_dir
            order = list(settings["provider_order"])
            if use_provider in order:
                order = [use_provider] + [p for p in order if p != use_provider]

            run = self.store.create_run(
                goal=content,
                project_dir=proj,
                title=content.strip().splitlines()[0][:64],
                mode=settings["mode"],
                cross_review=bool(settings["cross_review"]),
                dry_run=bool(use_dry),
                provider_order=order,
            )
            self.store.update_chat_thread(thread_id, linked_run_id=run["id"])
            run_snap = self.engine.run_plan(run["id"])

            cp_count = len(run_snap["checkpoints"])
            unverified_count = len(
                [c for c in run_snap["critiques"] if c["kind"] == "unverified"]
            )
            mode_label = {"power": "Máximo", "standard": "Padrão", "eco": "Eco"}.get(
                settings["mode"], settings["mode"]
            )
            reply_text = (
                f"Plano gerado com {cp_count} checkpoints no perfil {mode_label} "
                f"({unverified_count} itens [NÃO VERIFICADO] identificados). "
                "Revise o card abaixo para aprovar ou ajustar antes de executar."
                if run_snap["run"]["status"] == "awaiting_approval"
                else f"Status do planejamento: {run_snap['run']['status']} — {run_snap['run'].get('last_error') or run_snap['run'].get('plan_summary')}"
            )
            self.store.add_chat_message(
                thread_id=thread_id,
                role="assistant",
                content=reply_text,
                provider=run_snap["run"].get("active_provider") or use_provider,
                model=use_model,
                effort=use_effort,
                metadata={"orchestrated_run_id": run["id"]},
            )
            self.engine._emit(
                "chat.message_created",
                run_id=run["id"],
                provider=use_provider,
                payload={"thread_id": thread_id, "orchestrated_run_id": run["id"]},
            )
            return self.get_snapshot(thread_id)  # type: ignore[return-value]

        # ---- Branch B: Direct Conversation Mode (NO /plan mode; reuse CLI session for prompt cache) ----
        is_normal_chat = thread["kind"] == "normal"
        prev_session_id = (thread.get("cli_session_id") or "") if thread["provider"] == use_provider else ""
        app_settings = self.store.get_app_settings()
        profile_bits: list[str] = []
        if app_settings.get("user_name"):
            profile_bits.append(f"Nome: {app_settings['user_name']}")
        if app_settings.get("user_role"):
            profile_bits.append(f"Papel: {app_settings['user_role']}")
        if app_settings.get("user_context"):
            profile_bits.append(f"Contexto: {str(app_settings['user_context']).strip()[:600]}")
        profile_prefix = (
            f"[Perfil do usuário — {' | '.join(profile_bits)}]\n"
            if (profile_bits and not prev_session_id and len(existing_msgs) == 0)
            else ""
        )

        if prev_session_id:
            # Continuing existing CLI session -> send ONLY the new message (hits prompt cache!)
            prompt = content
        elif is_normal_chat:
            # Cold normal chat: keep prompt ultra-lean (zero coding/repo bloat)
            prompt = f"{profile_prefix}{content}"
        else:
            history = self.store.list_chat_messages(thread_id)[-6:]
            ctx_header = (
                f"[Projeto: {Path(thread['project_dir']).name} | "
                f"Branch: {thread['branch_name'] or 'main'}]\n"
                if thread["project_dir"]
                else ""
            )
            if len(history) <= 1:
                prompt = f"{profile_prefix}{ctx_header}{content}"
            else:
                transcript = "\n".join(
                    f"{'Usuário' if m['role'] == 'user' else 'Assistente'}: {m['content']}"
                    for m in history
                )
                prompt = f"{profile_prefix}{ctx_header}{transcript}"

        usage_tokens = {
            "input_tokens": 0,
            "output_tokens": 0,
            "cache_read_tokens": 0,
            "total_tokens": 0,
        }
        if use_dry:
            scope = (
                f"na branch `{thread['branch_name'] or 'main'}` de `{Path(thread['project_dir']).name}`"
                if thread["kind"] == "project_branch" and thread["project_dir"]
                else "em conversa direta"
            )
            mode_tag = "Modo Plan · " if use_plan else ""
            reply_text = (
                f"[Simulação · {mode_tag}{adapter.config.get('display_name', use_provider)} · {use_model} · {use_effort}]\n\n"
                f"Recebi sua mensagem {scope}:\n> {content[:240]}\n\n"
                + (
                    "- Modo Plan ativo: resposta em modo somente leitura para planejamento antes de editar arquivos.\n"
                    if use_plan
                    else "- Para planejamento somente leitura ative Plan; para esteira completa com Checkpoints e Failover ative Orquestrador.\n"
                )
                + "- Para enviar ao CLI autenticado via assinatura OAuth, alterne Simulação → OAuth Real."
            )
            reply_meta = {"dry_run": True, "plan_mode": use_plan}
        else:
            work_dir = (
                self._get_lightweight_chat_cwd()
                if (is_normal_chat and not use_plan)
                else (
                    Path(effective_project_dir)
                    if effective_project_dir and Path(effective_project_dir).exists()
                    else get_repo_root()
                )
            )
            cli_stage = "plan" if use_plan else "chat"
            res = adapter.invoke(
                stage=cli_stage,
                prompt=prompt,
                model_tier="planner" if use_plan else ("executor_eco" if is_normal_chat else "planner"),
                project_dir=work_dir,
                run_id=thread_id,
                db_path=self.store.db_path,
                model_override=use_model,
                effort_override=use_effort,
                session_id="" if use_plan else prev_session_id,
                lightweight_chat=is_normal_chat and not use_plan,
                timeout=180,
            )
            usage_tokens = res.usage or usage_tokens
            if res.session_id:
                self.store.update_chat_thread(thread_id, cli_session_id=res.session_id)

            if res.rate_limited:
                self.engine.cooldown.trigger_cooldown(use_provider, res.rate_limit_reason)
                reply_text = (
                    f"⚠️ Limite de cota atingido em {use_provider} ({use_model}): {res.rate_limit_reason}\n\n"
                    "Assinatura colocada em cooldown de 5h. Troque o provedor na barra abaixo para continuar sem perder o histórico."
                )
                reply_meta = {"rate_limited": True}
            elif not res.ok:
                reply_text = f"⚠️ Erro ao executar {use_provider} ({use_model} / {use_effort}):\n{res.error_summary}"
                reply_meta = {"error": True}
            else:
                reply_text = res.output_text or "(sem saída textual)"
                reply_meta = {"dry_run": False, "exit_code": res.exit_code, "usage": usage_tokens}

        self.store.record_usage(
            provider=use_provider,
            model=use_model,
            effort=use_effort,
            kind="chat",
            input_tokens=usage_tokens.get("input_tokens", 0),
            output_tokens=usage_tokens.get("output_tokens", 0),
            cache_read_tokens=usage_tokens.get("cache_read_tokens", 0),
            total_tokens=usage_tokens.get("total_tokens", 0),
            dry_run=bool(use_dry),
        )
        if not use_dry:
            self.engine.quota.invalidate(use_provider)

        assistant_msg = self.store.add_chat_message(
            thread_id=thread_id,
            role="assistant",
            content=reply_text,
            provider=use_provider,
            model=use_model,
            effort=use_effort,
            metadata=reply_meta,
        )
        self.engine._emit(
            "chat.message_created",
            provider=use_provider,
            payload={
                "thread_id": thread_id,
                "message_id": assistant_msg["id"],
                "model": use_model,
                "effort": use_effort,
            },
        )
        return self.get_snapshot(thread_id)  # type: ignore[return-value]

    def promote_to_run(
        self,
        thread_id: str,
        *,
        mode: str = "power",
        cross_review: bool = True,
        dry_run: bool = True,
    ) -> dict[str, Any]:
        thread = self.store.get_chat_thread(thread_id)
        if not thread:
            raise ValueError(f"Conversa '{thread_id}' não encontrada.")

        msgs = self.store.list_chat_messages(thread_id)
        user_prompts = [m["content"] for m in msgs if m["role"] == "user"]
        goal = "\n".join(user_prompts[-3:]).strip() or thread["title"]
        project_dir = thread["project_dir"] or str(get_repo_root())
        order = self.engine.get_provider_order()
        if thread["provider"] in order:
            order = [thread["provider"]] + [p for p in order if p != thread["provider"]]

        run = self.store.create_run(
            goal=goal,
            project_dir=project_dir,
            title=thread["title"],
            mode=mode,
            cross_review=cross_review,
            dry_run=dry_run,
            provider_order=order,
        )
        self.store.update_chat_thread(
            thread_id, linked_run_id=run["id"], orchestrator_enabled=True
        )
        return self.engine.run_plan(run["id"])
