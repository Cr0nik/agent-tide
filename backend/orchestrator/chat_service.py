"""Direct chat & project-by-branch conversation service with file attachments,
web research, browser capabilities, and seamless inline Orchestrator toggle."""

from __future__ import annotations

import mimetypes
import re
import uuid
from pathlib import Path
from typing import Any

from backend.orchestrator.adapters.codex_cli import CodexCLIAdapter
from backend.orchestrator.customizations import inspect_git_branches
from backend.orchestrator.engine import OrchestratorEngine
from backend.paths import get_data_dir, get_repo_root

MAX_ATTACHMENT_BYTES = 25 * 1024 * 1024  # 25 MB per file
MAX_ATTACHMENTS_PER_MESSAGE = 10
MAX_INLINE_FILE_BYTES = 8 * 1024
MAX_INLINE_TOTAL_BYTES = 16 * 1024

IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp", ".svg"}
TEXT_LIKE_EXTENSIONS = {
    ".txt",
    ".md",
    ".markdown",
    ".py",
    ".ts",
    ".tsx",
    ".js",
    ".jsx",
    ".mjs",
    ".cjs",
    ".json",
    ".yaml",
    ".yml",
    ".toml",
    ".ini",
    ".cfg",
    ".csv",
    ".tsv",
    ".html",
    ".htm",
    ".css",
    ".scss",
    ".sql",
    ".sh",
    ".ps1",
    ".bat",
    ".xml",
    ".log",
    ".java",
    ".go",
    ".rs",
    ".c",
    ".cpp",
    ".h",
    ".hpp",
    ".cs",
    ".rb",
    ".php",
    ".r",
}


def _sanitize_filename(raw_name: str) -> str:
    leaf = Path(raw_name or "arquivo").name
    cleaned = re.sub(r"[^A-Za-z0-9._\- ]+", "_", leaf).strip(" .")
    if not cleaned:
        cleaned = "arquivo"
    if len(cleaned) > 100:
        stem = Path(cleaned).stem[:80]
        suffix = Path(cleaned).suffix[:16]
        cleaned = f"{stem}{suffix}"
    return cleaned


def _format_size(size_bytes: int) -> str:
    if size_bytes < 1024:
        return f"{size_bytes} B"
    if size_bytes < 1024 * 1024:
        return f"{size_bytes / 1024:.1f} KB"
    return f"{size_bytes / (1024 * 1024):.1f} MB"


def _is_text_like(path: Path, mime_type: str) -> bool:
    if path.suffix.lower() in TEXT_LIKE_EXTENSIONS:
        return True
    mt = (mime_type or "").lower()
    return mt.startswith("text/") or mt in {
        "application/json",
        "application/xml",
        "application/javascript",
        "application/x-yaml",
        "application/toml",
    }


def _public_attachment(rec: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": rec["id"],
        "thread_id": rec["thread_id"],
        "original_name": rec["original_name"],
        "mime_type": rec["mime_type"],
        "size_bytes": rec["size_bytes"],
        "is_image": bool(rec["is_image"]),
        "url": f"/api/chats/{rec['thread_id']}/attachments/{rec['id']}",
        "created_at": rec["created_at"],
    }


class ChatService:
    """Manages unified Gemini-style conversations (Direct Chat OR inline Orchestrated Runs)."""

    def __init__(self, engine: OrchestratorEngine) -> None:
        self.engine = engine
        self.store = engine.store

    def _get_lightweight_chat_cwd(self) -> Path:
        sandbox = get_data_dir() / "chat_sandbox"
        sandbox.mkdir(parents=True, exist_ok=True)
        return sandbox

    def _get_attachments_root(self) -> Path:
        root = self.store.db_path.parent / "attachments"
        root.mkdir(parents=True, exist_ok=True)
        return root

    def _get_thread_attachments_dir(self, thread_id: str) -> Path:
        safe_tid = re.sub(r"[^A-Za-z0-9_\-]+", "", thread_id) or "thread"
        d = self._get_attachments_root() / safe_tid
        d.mkdir(parents=True, exist_ok=True)
        return d

    def save_attachment(
        self,
        thread_id: str,
        *,
        filename: str,
        raw_bytes: bytes,
        mime_type: str = "",
    ) -> dict[str, Any]:
        thread = self.store.get_chat_thread(thread_id)
        if not thread:
            raise ValueError(f"Conversa '{thread_id}' não encontrada.")
        if not raw_bytes:
            raise ValueError("Arquivo vazio.")
        if len(raw_bytes) > MAX_ATTACHMENT_BYTES:
            raise ValueError(
                f"Arquivo excede o limite de {_format_size(MAX_ATTACHMENT_BYTES)}."
            )

        safe_name = _sanitize_filename(filename)
        guessed_mime, _ = mimetypes.guess_type(safe_name)
        resolved_mime = (mime_type or "").strip() or guessed_mime or "application/octet-stream"
        is_image = (
            resolved_mime.lower().startswith("image/")
            or Path(safe_name).suffix.lower() in IMAGE_EXTENSIONS
        )

        att_id = f"att-{uuid.uuid4().hex[:10]}"
        dest_dir = self._get_thread_attachments_dir(thread_id)
        dest_path = (dest_dir / f"{att_id}_{safe_name}").resolve()
        dest_path.write_bytes(raw_bytes)

        rec = self.store.add_chat_attachment(
            attachment_id=att_id,
            thread_id=thread_id,
            original_name=safe_name,
            stored_path=str(dest_path),
            mime_type=resolved_mime,
            size_bytes=len(raw_bytes),
            is_image=is_image,
        )
        return _public_attachment(rec)

    def delete_attachment(self, thread_id: str, attachment_id: str) -> bool:
        rec = self.store.delete_chat_attachment(thread_id, attachment_id)
        if not rec:
            return False
        try:
            stored = Path(rec["stored_path"]).resolve()
            root = self._get_attachments_root().resolve()
            if root in stored.parents and stored.exists():
                stored.unlink(missing_ok=True)
        except Exception:
            pass
        return True

    def resolve_attachment_file(
        self, thread_id: str, attachment_id: str
    ) -> tuple[Path, str, str] | None:
        rec = self.store.get_chat_attachment(attachment_id)
        if not rec or rec["thread_id"] != thread_id:
            return None
        stored = Path(rec["stored_path"]).resolve()
        root = self._get_attachments_root().resolve()
        if root not in stored.parents or not stored.exists():
            return None
        return stored, rec["mime_type"], rec["original_name"]

    @staticmethod
    def _format_attachments_prompt(attachments: list[dict[str, Any]]) -> str:
        if not attachments:
            return ""
        lines = [
            "[Arquivos anexados pelo usuário — leia-os diretamente pelo caminho absoluto quando precisar inspecionar conteúdo, imagens ou PDFs]:"
        ]
        inline_blocks: list[str] = []
        inline_budget = MAX_INLINE_TOTAL_BYTES

        for att in attachments:
            p = Path(att["stored_path"])
            kind_tag = "imagem" if att["is_image"] else att["mime_type"]
            lines.append(
                f"- {att['original_name']} ({kind_tag}, {_format_size(att['size_bytes'])}) → `{p}`"
            )
            if (
                not att["is_image"]
                and att["size_bytes"] <= MAX_INLINE_FILE_BYTES
                and inline_budget > 0
                and _is_text_like(p, att["mime_type"])
                and p.exists()
            ):
                try:
                    raw_text = p.read_text(encoding="utf-8", errors="replace")
                    if len(raw_text) <= inline_budget:
                        inline_budget -= len(raw_text)
                        inline_blocks.append(
                            f"--- Conteúdo de {att['original_name']} ---\n{raw_text}\n--- Fim de {att['original_name']} ---"
                        )
                except Exception:
                    pass

        block = "\n".join(lines)
        if inline_blocks:
            block += "\n\n" + "\n\n".join(inline_blocks)
        return block

    @staticmethod
    def _format_capabilities_note(
        *,
        allow_web_search: bool,
        allow_browser: bool,
        has_attachments: bool,
        permission_mode: str = "turbo",
    ) -> str:
        caps: list[str] = []
        if allow_web_search:
            caps.append("pesquisa na web e consulta de páginas online")
        if allow_browser:
            caps.append(
                "abertura e automação do navegador (browser / Chrome DevTools) e execução de ferramentas"
            )
        if has_attachments:
            caps.append("leitura direta dos arquivos anexados")

        perm_notes = {
            "review": "Modo Request Review (somente leitura): antes de executar qualquer comando ou alterar arquivos, apresente o plano/comandos e solicite aprovação explícita do usuário.",
            "default": "Modo Default: peça confirmação explícita do usuário antes de operações sensíveis, destrutivas ou comandos externos.",
            "auto": "Modo Auto: decida automaticamente quando executar comandos de forma segura.",
            "turbo": "Modo Turbo: execute comandos e ferramentas livremente sem restrições.",
        }
        perm_line = perm_notes.get((permission_mode or "turbo").strip().lower(), "")
        parts: list[str] = []
        if perm_line:
            parts.append(f"[Permissões locais: {perm_line}]")
        if caps:
            parts.append(f"[Capacidades ativas nesta sessão: {'; '.join(caps)}.]")
        return ("\n".join(parts) + "\n") if parts else ""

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
        permission_mode: str = "turbo",
        web_search_enabled: bool = True,
        browser_enabled: bool = True,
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
            permission_mode=permission_mode,
            web_search_enabled=web_search_enabled,
            browser_enabled=browser_enabled,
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
        attachment_ids: list[str] | None = None,
        provider: str | None = None,
        model: str | None = None,
        effort: str | None = None,
        dry_run: bool | None = None,
        plan_mode: bool | None = None,
        orchestrator_enabled: bool | None = None,
        permission_mode: str | None = None,
        web_search_enabled: bool | None = None,
        browser_enabled: bool | None = None,
    ) -> dict[str, Any]:
        thread = self.store.get_chat_thread(thread_id)
        if not thread:
            raise ValueError(f"Conversa '{thread_id}' não encontrada.")

        clean_ids = [aid for aid in (attachment_ids or []) if aid][:MAX_ATTACHMENTS_PER_MESSAGE]
        attachments = (
            self.store.list_chat_attachments(thread_id, attachment_ids=clean_ids)
            if clean_ids
            else []
        )
        clean_content = (content or "").strip()
        if not clean_content and not attachments:
            raise ValueError("Envie uma mensagem de texto ou ao menos um arquivo anexo.")

        settings = self.engine.get_orchestrator_settings()
        use_orch = (
            thread["orchestrator_enabled"]
            if orchestrator_enabled is None
            else orchestrator_enabled
        )
        use_plan = thread["plan_mode"] if plan_mode is None else plan_mode
        use_perm = (
            (permission_mode or thread.get("permission_mode") or "turbo").strip().lower()
        )
        if use_perm not in {"review", "default", "auto", "turbo"}:
            use_perm = "turbo"
        use_web_search = (
            thread.get("web_search_enabled", True)
            if web_search_enabled is None
            else web_search_enabled
        )
        use_browser = (
            thread.get("browser_enabled", True)
            if browser_enabled is None
            else browser_enabled
        )
        use_provider = provider or thread["provider"] or "gemini"
        adapter = self.engine.adapters.get(use_provider)
        if not adapter:
            raise ValueError(f"Provedor '{use_provider}' desconhecido.")

        default_model, default_effort = adapter.resolve_profile(settings["mode"], "planner")
        use_model = model or thread["model"] or default_model
        use_effort = effort or thread["effort"] or default_effort
        use_model, use_effort = adapter.resolve_model_choice(use_model, use_effort)
        service_tier = ""
        if isinstance(adapter, CodexCLIAdapter) and not use_orch:
            same_model = use_model == thread["model"] and use_provider == thread["provider"]
            saved_tier = thread["service_tier"] if same_model else ""
            use_effort, service_tier = adapter.resolve_chat_options(use_model, use_effort, saved_tier)
        use_dry = thread["dry_run"] if dry_run is None else dry_run

        existing_msgs = self.store.list_chat_messages(thread_id)
        updates: dict[str, Any] = {
            "provider": use_provider,
            "model": use_model,
            "effort": use_effort,
            "dry_run": use_dry,
            "plan_mode": use_plan,
            "orchestrator_enabled": use_orch,
            "permission_mode": use_perm,
            "web_search_enabled": use_web_search,
            "browser_enabled": use_browser,
        }
        if not existing_msgs and thread["title"] in {"Nova Conversa", ""}:
            if clean_content:
                updates["title"] = clean_content.splitlines()[0][:56]
            elif attachments:
                updates["title"] = f"Anexo: {attachments[0]['original_name']}"[:56]
        self.store.update_chat_thread(thread_id, **updates)

        public_attachments = [_public_attachment(a) for a in attachments]
        user_meta = {"attachments": public_attachments} if public_attachments else {}
        user_msg = self.store.add_chat_message(
            thread_id=thread_id,
            role="user",
            content=clean_content,
            provider=use_provider,
            model=use_model,
            effort=use_effort,
            metadata=user_meta,
        )
        if attachments:
            self.store.bind_attachments_to_message(
                thread_id, [a["id"] for a in attachments], user_msg["id"]
            )

        attachments_prompt = self._format_attachments_prompt(attachments)
        effective_user_text = clean_content or "Analise os arquivos anexados pelo usuário."
        user_payload_with_files = (
            f"{effective_user_text}\n\n{attachments_prompt}"
            if attachments_prompt
            else effective_user_text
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
            mode = thread["orchestrator_mode"] or settings["mode"]
            order = list(settings["provider_order"])
            if use_provider in order:
                order = [use_provider] + [p for p in order if p != use_provider]

            run = self.store.create_run(
                goal=user_payload_with_files,
                project_dir=proj,
                title=effective_user_text.splitlines()[0][:64],
                mode=mode,
                cross_review=bool(settings["cross_review"]),
                dry_run=bool(use_dry),
                provider_order=order,
            )
            self.store.update_chat_thread(thread_id, linked_run_id=run["id"])
            run_snap = self.engine.run_plan(run["id"])
            planner_event = next(
                (event for event in reversed(run_snap["events"]) if event["event_type"] == "run.planning_started"),
                None,
            )
            planner_details = planner_event["payload"] if planner_event else {}

            cp_count = len(run_snap["checkpoints"])
            unverified_count = len(
                [c for c in run_snap["critiques"] if c["kind"] == "unverified"]
            )
            mode_label = {"power": "Máximo", "standard": "Padrão", "eco": "Eco"}.get(
                mode, mode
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
                provider=planner_event["provider"] if planner_event else use_provider,
                model=planner_details.get("model", ""),
                effort=planner_details.get("effort", ""),
                metadata={"orchestrated_run_id": run["id"], "planner_attempt": planner_details.get("attempt")},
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
        caps_prefix = self._format_capabilities_note(
            allow_web_search=use_web_search,
            allow_browser=use_browser,
            has_attachments=bool(attachments),
            permission_mode=use_perm,
        )

        if prev_session_id:
            # Continuing existing CLI session -> send ONLY the new message + any attachments (hits prompt cache!)
            prompt = (
                f"{caps_prefix}{user_payload_with_files}"
                if (attachments or use_web_search or use_browser or use_perm != "turbo")
                else user_payload_with_files
            )
        elif is_normal_chat:
            prompt = f"{profile_prefix}{caps_prefix}{user_payload_with_files}"
        else:
            history = self.store.list_chat_messages(thread_id)[-6:]
            ctx_header = (
                f"[Projeto: {Path(thread['project_dir']).name} | "
                f"Branch: {thread['branch_name'] or 'main'}]\n"
                if thread["project_dir"]
                else ""
            )
            if len(history) <= 1:
                prompt = f"{profile_prefix}{ctx_header}{caps_prefix}{user_payload_with_files}"
            else:
                prior = history[:-1]
                transcript = "\n".join(
                    f"{'Usuário' if m['role'] == 'user' else 'Assistente'}: {m['content']}"
                    for m in prior
                )
                prompt = (
                    f"{profile_prefix}{ctx_header}{caps_prefix}"
                    f"{transcript}\nUsuário: {user_payload_with_files}"
                )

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
            perm_labels = {
                "review": "Request Review",
                "default": "Default",
                "auto": "Auto",
                "turbo": "Turbo",
            }
            mode_tag = f"Modo Plan · " if use_plan else f"{perm_labels.get(use_perm, use_perm)} · "
            caps_tags: list[str] = []
            if use_web_search:
                caps_tags.append("Pesquisa Web")
            if use_browser:
                caps_tags.append("Navegador")
            caps_line = (
                f"- Capacidades ativas: {', '.join(caps_tags)}.\n" if caps_tags else ""
            )
            files_line = (
                "- Anexos recebidos: "
                + ", ".join(
                    f"`{a['original_name']}` ({_format_size(a['size_bytes'])})"
                    for a in attachments
                )
                + ".\n"
                if attachments
                else ""
            )
            reply_text = (
                f"[Simulação · {mode_tag}{adapter.config.get('display_name', use_provider)} · {use_model} · {use_effort}]\n\n"
                f"Recebi sua mensagem {scope}:\n> {effective_user_text[:240]}\n\n"
                + files_line
                + caps_line
                + (
                    "- Modo Plan ativo: resposta em modo somente leitura para planejamento antes de editar arquivos.\n"
                    if use_plan
                    else "- Para planejamento somente leitura ative Plan; para esteira completa com Checkpoints e Failover ative Orquestrador.\n"
                )
                + "- Para enviar ao CLI autenticado via assinatura OAuth, alterne Simulação → OAuth Real."
            )
            reply_meta = {
                "dry_run": True,
                "plan_mode": use_plan,
                "permission_mode": use_perm,
                "web_search_enabled": use_web_search,
                "browser_enabled": use_browser,
            }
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
            extra_dirs: list[Path] = []
            image_paths: list[Path] = []
            if attachments:
                extra_dirs.append(self._get_thread_attachments_dir(thread_id))
                for att in attachments:
                    if att["is_image"]:
                        p = Path(att["stored_path"])
                        if p.exists():
                            image_paths.append(p)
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
                allow_web_search=use_web_search,
                allow_browser=use_browser,
                permission_mode=use_perm,
                service_tier=service_tier,
                extra_dirs=extra_dirs or None,
                image_paths=image_paths or None,
                timeout=240 if (use_browser or use_web_search) else 180,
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
        mode: str | None = None,
        cross_review: bool = True,
        dry_run: bool = True,
    ) -> dict[str, Any]:
        thread = self.store.get_chat_thread(thread_id)
        if not thread:
            raise ValueError(f"Conversa '{thread_id}' não encontrada.")

        msgs = self.store.list_chat_messages(thread_id)
        user_prompts = [m["content"] for m in msgs if m["role"] == "user" and m["content"].strip()]
        goal = "\n".join(user_prompts[-3:]).strip() or thread["title"]
        project_dir = thread["project_dir"] or str(get_repo_root())
        order = self.engine.get_provider_order()
        if thread["provider"] in order:
            order = [thread["provider"]] + [p for p in order if p != thread["provider"]]

        run = self.store.create_run(
            goal=goal,
            project_dir=project_dir,
            title=thread["title"],
            mode=mode or thread["orchestrator_mode"] or self.engine.get_orchestrator_settings()["mode"],
            cross_review=cross_review,
            dry_run=dry_run,
            provider_order=order,
        )
        self.store.update_chat_thread(
            thread_id, linked_run_id=run["id"], orchestrator_enabled=True
        )
        return self.engine.run_plan(run["id"])
