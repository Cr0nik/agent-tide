"""Direct chat & project-by-branch conversation service (subscription-only CLIs + Dry-Run)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from backend.orchestrator.customizations import inspect_git_branches
from backend.orchestrator.engine import OrchestratorEngine
from backend.paths import get_repo_root


class ChatService:
    """Manages Gemini-style direct chats (normal & project-by-branch) backed by SQLite WAL."""

    def __init__(self, engine: OrchestratorEngine) -> None:
        self.engine = engine
        self.store = engine.store

    def create_thread(
        self,
        *,
        title: str | None = None,
        kind: str = "normal",
        project_dir: str = "",
        branch_name: str = "",
        provider: str = "gemini",
        model: str = "",
        effort: str = "",
        dry_run: bool = True,
    ) -> dict[str, Any]:
        adapter = self.engine.adapters.get(provider) or self.engine.adapters["gemini"]
        default_model, default_effort = adapter.resolve_profile("power", "planner")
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
            provider=provider,
            model=resolved_model,
            effort=resolved_effort,
            dry_run=dry_run,
        )
        self.engine._emit(
            "chat.created",
            provider=provider,
            payload={"thread_id": thread["id"], "kind": kind, "branch": resolved_branch},
        )
        return self.store.get_chat_snapshot(thread["id"])  # type: ignore[return-value]

    def send_message(
        self,
        thread_id: str,
        *,
        content: str,
        provider: str | None = None,
        model: str | None = None,
        effort: str | None = None,
        dry_run: bool | None = None,
    ) -> dict[str, Any]:
        thread = self.store.get_chat_thread(thread_id)
        if not thread:
            raise ValueError(f"Conversa '{thread_id}' não encontrada.")

        use_provider = provider or thread["provider"] or "gemini"
        adapter = self.engine.adapters.get(use_provider)
        if not adapter:
            raise ValueError(f"Provedor '{use_provider}' desconhecido.")

        default_model, default_effort = adapter.resolve_profile("power", "planner")
        use_model = model or thread["model"] or default_model
        use_effort = effort or thread["effort"] or default_effort
        use_dry = thread["dry_run"] if dry_run is None else dry_run

        # Auto-title new thread from first user prompt
        existing_msgs = self.store.list_chat_messages(thread_id)
        updates: dict[str, Any] = {
            "provider": use_provider,
            "model": use_model,
            "effort": use_effort,
            "dry_run": use_dry,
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

        # Build compact sliding-window conversation prompt (token-economic)
        history = self.store.list_chat_messages(thread_id)[-8:]
        ctx_header = ""
        if thread["kind"] == "project_branch" and thread["project_dir"]:
            ctx_header = (
                f"[Projeto: {Path(thread['project_dir']).name} | "
                f"Branch: {thread['branch_name'] or 'main'}]\n"
            )
        transcript = "\n".join(
            f"{'Usuário' if m['role'] == 'user' else 'Assistente'}: {m['content']}"
            for m in history
        )
        prompt = (
            f"{ctx_header}"
            "Responda de forma concisa, crítica e sem inventar fatos ou símbolos não verificados "
            "(marque com `[NÃO VERIFICADO]` o que não foi inspecionado).\n\n"
            f"{transcript}\n\nAssistente:"
        )

        if use_dry:
            scope = (
                f"no projeto `{Path(thread['project_dir']).name}` (branch `{thread['branch_name'] or 'main'}`)"
                if thread["kind"] == "project_branch" and thread["project_dir"]
                else "em conversa direta"
            )
            reply_text = (
                f"**[Modo Simulação · {adapter.config.get('display_name', use_provider)} · `{use_model}` · esforço `{use_effort}`]**\n\n"
                f"Recebi sua mensagem {scope}:\n> {content[:240]}\n\n"
                "- **Leitura econômica ativa:** contexto limitado às últimas mensagens da thread.\n"
                "- **Senso crítico:** se isso envolver edição multi-etapas no repositório, você pode clicar em **Promover para Run Orquestrada** "
                "para ativar Critique Gate, Revisão Cruzada, Checkpoints com commit limpo e Failover automático.\n"
                "- Desative **Modo Simulação** no topo quando quiser enviar diretamente ao CLI autenticado via OAuth."
            )
            reply_meta = {"dry_run": True}
        else:
            work_dir = Path(thread["project_dir"]) if thread["project_dir"] and Path(thread["project_dir"]).exists() else get_repo_root()
            res = adapter.invoke(
                stage="chat",
                prompt=prompt,
                model_tier="planner",
                project_dir=work_dir,
                run_id=thread_id,
                db_path=self.store.db_path,
                model_override=use_model,
                effort_override=use_effort,
                timeout=180,
            )
            if res.rate_limited:
                self.engine.cooldown.trigger_cooldown(use_provider, res.rate_limit_reason)
                reply_text = (
                    f"⚠️ **Rate limit / cota atingida em `{use_provider}` (`{use_model}`):** {res.rate_limit_reason}\n\n"
                    "Provedor colocado em cooldown de 5h. Troque o provedor no seletor acima para continuar a conversa preservando o histórico."
                )
                reply_meta = {"rate_limited": True}
            elif not res.ok:
                reply_text = f"⚠️ **Erro ao executar `{use_provider}` (`{use_model}` / `{use_effort}`):**\n```\n{res.error_summary}\n```"
                reply_meta = {"error": True}
            else:
                reply_text = res.output_text or "(sem saída textual)"
                reply_meta = {"dry_run": False, "exit_code": res.exit_code}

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
            payload={"thread_id": thread_id, "message_id": assistant_msg["id"], "model": use_model, "effort": use_effort},
        )
        return self.store.get_chat_snapshot(thread_id)  # type: ignore[return-value]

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
        self.store.update_chat_thread(thread_id, linked_run_id=run["id"])
        snap = self.engine.run_plan(run["id"])
        return snap
