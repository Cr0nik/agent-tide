"""Direct chat & project-by-branch conversation service with file attachments,
web research, browser capabilities, and seamless inline Orchestrator toggle."""

from __future__ import annotations

import mimetypes
import re
import threading
import time
import uuid
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Lock
from typing import Any, Callable

from backend.db.store import utc_now

from backend.orchestrator.adapters.base import AdapterResult
from backend.orchestrator.adapters.codex_cli import CodexCLIAdapter
from backend.orchestrator.adapters.gemini_cli import GeminiCLIAdapter
from backend.orchestrator.artifacts import BROWSER_INSTRUCTION, collect_outputs, output_folder, output_instructions
from backend.orchestrator.customizations import inspect_git_branches
from backend.orchestrator.engine import OrchestratorEngine
from backend.orchestrator.voice import build_jarvis_voice_prompt, stream_agy_voice_turn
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


def _truncate_title(text: str, limit: int = 56) -> str:
    clean = " ".join(text.split())
    if len(clean) <= limit:
        return clean
    clipped = clean[:limit]
    cut = clipped.rfind(" ")
    if cut >= 28:
        clipped = clipped[:cut]
    return clipped.rstrip(" ,;:-([") + "…"


def _derive_chat_title(clean_content: str, attachments: list[dict[str, Any]]) -> str:
    """Derive a clean conversation title from the first user message or attachment."""
    if clean_content:
        generic_headings = {"objetivo", "contexto", "tarefa", "resumo", "introdução", "introducao"}
        candidates: list[str] = []
        for raw_line in clean_content.splitlines():
            stripped = re.sub(r"^[#>*\-\s]+", "", raw_line).strip()
            stripped = re.sub(r"[`*]+", "", stripped).strip()
            if not stripped or re.fullmatch(r"[-=_]{3,}", stripped):
                continue
            candidates.append(stripped)
        for line in candidates:
            if line.lower().rstrip(":") not in generic_headings:
                return _truncate_title(line, 56)
        if candidates:
            return _truncate_title(candidates[0], 56)
    if attachments:
        return _truncate_title(f"Anexo: {attachments[0]['original_name']}", 56)
    return ""


class ChatService:
    """Manages unified Gemini-style conversations (Direct Chat OR inline Orchestrated Runs)."""

    def __init__(self, engine: OrchestratorEngine) -> None:
        self.engine = engine
        self.store = engine.store
        self._turn_locks: dict[str, Any] = {}
        self._cancel_lock = Lock()
        self._cancel_events: dict[str, threading.Event] = {}

    def turn_lock(self, thread_id: str):
        return self._turn_locks.setdefault(thread_id, Lock())

    def _begin_turn_cancel_event(self, thread_id: str) -> threading.Event:
        ev = threading.Event()
        with self._cancel_lock:
            self._cancel_events[thread_id] = ev
        return ev

    def _end_turn_cancel_event(self, thread_id: str, ev: threading.Event) -> None:
        with self._cancel_lock:
            if self._cancel_events.get(thread_id) is ev:
                self._cancel_events.pop(thread_id, None)

    def stop_thread(self, thread_id: str) -> dict[str, Any]:
        """Interrupt any in-flight chat turn or orchestrated run linked to `thread_id`."""
        thread = self.store.get_chat_thread(thread_id)
        if not thread:
            raise ValueError(f"Conversa '{thread_id}' não encontrada.")

        with self._cancel_lock:
            ev = self._cancel_events.get(thread_id)
            if ev is not None:
                ev.set()

        linked_id = str(thread.get("linked_run_id") or "")
        if linked_id:
            run = self.store.get_run(linked_id)
            if run and run["status"] in {
                "planning",
                "critique_gate",
                "cross_review",
                "executing",
                "failover",
            }:
                self.engine.pause_run(linked_id, reason="Interrompido pelo usuário")

        self.engine._emit(
            "chat.stopped",
            run_id=linked_id or None,
            payload={"thread_id": thread_id, "linked_run_id": linked_id},
        )
        return self.get_snapshot(thread_id)  # type: ignore[return-value]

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
                "automação real em navegador visível via MCP `playwright` "
                "(`browser_navigate`, `browser_snapshot`, `browser_click`, `browser_fill_form`, "
                "`browser_type`, `browser_tabs`, `browser_resize`, `browser_console_messages`, "
                "`browser_network_requests`, `browser_take_screenshot`) e abertura de abas"
            )
        if has_attachments:
            caps.append("leitura direta dos arquivos anexados")

        perm_notes = {
            "review": "Modo Request Review (somente leitura): antes de executar qualquer comando ou alterar arquivos, apresente o plano/comandos e solicite aprovação explícita do usuário.",
            "default": "Modo Default: peça confirmação explícita do usuário antes de operações sensíveis, destrutivas ou comandos externos.",
            "auto": "Modo Auto: decida automaticamente quando executar comandos de forma segura.",
            "turbo": "Acesso livre (sem restrições): execute comandos e ferramentas livremente sem restrições.",
        }
        perm_line = perm_notes.get((permission_mode or "turbo").strip().lower(), "")
        parts: list[str] = []
        if perm_line:
            parts.append(f"[Permissões locais: {perm_line}]")
        if caps:
            parts.append(f"[Capacidades ativas nesta sessão: {'; '.join(caps)}.]")
        if allow_browser and (permission_mode or "turbo").strip().lower() != "review":
            parts.append(
                "[QA em Navegador: ao testar ou validar sites/apps web, abra a URL em uma aba real usando o MCP `playwright` "
                "(subindo o servidor local antes se necessário), navegue com `browser_navigate`, inspecione com `browser_snapshot`, "
                "clique/preencha os fluxos reais, verifique `browser_console_messages` e `browser_network_requests`, "
                "e salve prints (`browser_take_screenshot`) na pasta de saída do turno quando reportar bugs ou evidências visuais.]"
            )
        elif not allow_browser:
            parts.append(
                "[Navegador desativado nesta conversa: não abra nem automatize o navegador.]"
            )
        return ("\n".join(parts) + "\n") if parts else ""

    def get_snapshot(self, thread_id: str) -> dict[str, Any] | None:
        snap = self.store.get_chat_snapshot(thread_id)
        if not snap:
            return None
        linked_id = snap["thread"].get("linked_run_id") or ""
        snap["linked_run"] = self.store.get_run_snapshot(linked_id) if linked_id else None
        if snap["linked_run"] and not any(message["id"] == f"result-{linked_id}" for message in snap["messages"]):
            report = self.engine.execution_report(snap["linked_run"])
            if report:
                run = snap["linked_run"]["run"]
                snap["messages"].append({
                    "id": f"result-{linked_id}", "thread_id": thread_id, "role": "assistant",
                    "content": report, "provider": run["active_provider"] or "", "model": "", "effort": "",
                    "metadata": {"orchestrated_run_id": linked_id, "execution_report": True},
                    "created_at": run["updated_at"],
                })
        return snap

    def _history_context(
        self, thread_id: str, messages: list[dict[str, Any]], budget: int,
    ) -> tuple[str, list[Path]]:
        if not messages:
            return "", []
        if len(messages) >= 200:
            last_id = messages[-1]["id"]
            full_history = self.store.list_chat_messages(thread_id, limit=-1)
            last_index = next((index for index, item in enumerate(full_history) if item["id"] == last_id), None)
            if last_index is not None:
                messages = full_history[: last_index + 1]
        attachments = self.store.list_chat_attachments(thread_id) if any(
            message["metadata"].get("attachments") for message in messages
        ) else []
        files_by_message: dict[str, list[str]] = {}
        for attachment in attachments:
            files_by_message.setdefault(attachment["message_id"], []).append(
                f"{attachment['original_name']} → {attachment['stored_path']}"
            )
        turns = []
        for message in messages:
            meta = message["metadata"]
            partial = meta.get("partial_voice_text", "") or meta.get("partial_text", "")
            if (meta.get("error") or meta.get("rate_limited")) and not partial:
                continue
            role = "Usuário" if message["role"] == "user" else "Assistente"
            attached = files_by_message.get(message["id"], [])
            attached = [*attached, *(a["url"] for a in meta.get("artifacts", []))]
            if meta.get("stopped"):
                body = (
                    f"[Execução interrompida pelo usuário. Saída parcial: {partial}]"
                    if partial
                    else "[Execução interrompida pelo usuário — continue a partir da próxima mensagem mantendo o contexto anterior.]"
                )
            else:
                body = partial or message["content"]
                if meta.get("plan_markdown"):
                    body += "\n" + meta["plan_markdown"]
            turns.append(f"{role}: {body}" + ("\nAnexos: " + " | ".join(attached) if attached else ""))
        dirs = [self._get_thread_attachments_dir(thread_id)] if attachments else []
        recent = []
        remaining = budget
        for turn in reversed(turns):
            if len(turn) + 2 > remaining:
                break
            recent.append(turn)
            remaining -= len(turn) + 2
        header = "[Histórico da conversa para retomar o contexto]\n"
        if len(recent) < len(turns):
            folder = self._get_thread_attachments_dir(thread_id)
            transcript = folder / "historico-da-conversa.txt"
            with TemporaryDirectory(prefix="history-", dir=folder) as temp:
                pending = Path(temp) / transcript.name
                pending.write_text("\n\n".join(turns), encoding="utf-8")
                pending.replace(transcript)
            if folder not in dirs:
                dirs.append(folder)
            header += f"Histórico integral em `{transcript}`. Consulte o arquivo quando precisar de detalhes anteriores.\n"
            if not recent and budget:
                role, _, body = turns[-1].partition(": ")
                label = f"{role} (trecho final): "
                if budget > len(label):
                    recent.append(label + body[-(budget - len(label)):])
        return header + "\n\n".join(reversed(recent)) + "\n\n", dirs

    def _invoke_chat_turn(
        self,
        thread: dict[str, Any],
        history: list[dict[str, Any]],
        *,
        selection: tuple[str, str, str],
        profile_mode: str,
        stage: str,
        payload: str,
        profile_prefix: str,
        caps_prefix: str,
        work_dir: Path,
        options: dict[str, Any],
        service_tier: str = "",
        voice_emit: Callable[[dict[str, Any]], None] | None = None,
        cancel_event: threading.Event | None = None,
    ) -> AdapterResult:
        preferred, model, effort = selection
        order = list(dict.fromkeys([preferred, *self.engine.get_provider_order()]))
        last = AdapterResult(ok=False, provider=preferred, model=model, effort=effort,
                             error_summary="Nenhuma assinatura disponível para continuar esta conversa.")
        cold_history: tuple[str, list[Path]] | None = None
        spoken = ""
        image_unavailable = False
        failover_reason_kind = ""
        failover_cooldown_until: str | None = None
        for provider in order:
            if cancel_event is not None and cancel_event.is_set():
                return AdapterResult(
                    ok=False,
                    provider=preferred,
                    model=model,
                    effort=effort,
                    exit_code=130,
                    cancelled=True,
                    error_summary="Execução interrompida pelo usuário.",
                )
            if not self.engine._is_provider_usable(provider, dry_run=False):
                if provider == preferred:
                    skip_kind, skip_reason = self.engine.get_provider_unavailability(
                        preferred, dry_run=False
                    )
                    failover_reason_kind = skip_kind
                    last.error_summary = skip_reason
                    if skip_kind in {"cooldown", "transient_rate_limit"}:
                        last.rate_limited = True
                        last.rate_limit_reason = skip_reason
                        failover_cooldown_until = self.engine.cooldown.get_state(preferred).get(
                            "cooldown_until"
                        )
                continue
            fallback = provider != preferred
            adapter = self.engine.adapters[provider]
            if fallback:
                role = "planner" if stage == "plan" else "executor"
                model, effort = self.engine.resolve_run_profile(provider, profile_mode, role)
                model, effort = adapter.resolve_model_choice(model, effort)
            agy = adapter.resolve_agy_binary() if isinstance(adapter, GeminiCLIAdapter) else None
            session_id = (thread.get("cli_session_id") or "") if (
                not fallback and stage == "chat" and provider == thread["provider"] and model == thread["model"]
                and options["permission_mode"] == thread.get("permission_mode", "turbo")
                and (not isinstance(adapter, GeminiCLIAdapter) or agy is not None)
            ) else ""
            tier = "" if fallback else service_tier
            if isinstance(adapter, CodexCLIAdapter):
                effort, tier = adapter.resolve_chat_options(model, effort, tier)
            if fallback:
                self.store.update_chat_thread(
                    thread["id"],
                    provider=provider,
                    model=model,
                    effort=effort,
                    cli_session_id="",
                    service_tier="",
                )
                reason_kind = (
                    "image_fallback"
                    if image_unavailable
                    else (failover_reason_kind or ("rate_limited" if last.rate_limited else "unavailable"))
                )
                self.engine._emit("tide.failover", provider=provider, payload={
                    "thread_id": thread["id"],
                    "stage": "voice" if voice_emit else stage,
                    "from_provider": last.provider,
                    "from_model": last.model,
                    "to_provider": provider,
                    "to_model": model,
                    "to_effort": effort,
                    "reason": last.rate_limit_reason or last.error_summary,
                    "reason_kind": reason_kind,
                    "cooldown_until": failover_cooldown_until,
                    "image_fallback": image_unavailable,
                })
            if not session_id and cold_history is None:
                cold_history = self._history_context(thread["id"], history, min(10000, max(0, 20000 - len(payload))))
            context, history_dirs = ("", []) if session_id else cold_history or ("", [])
            resumed = ""
            if last.rate_limited:
                resumed = "[A assinatura anterior atingiu a cota. Confira o estado atual antes de repetir ações que possam ter sido executadas.]\n"
            if image_unavailable:
                resumed += "[O pedido original requer geração de imagem. Use a ferramenta nativa da assinatura ou retorne AGENT_TIDE_IMAGE_UNAVAILABLE.]\n"
            if spoken:
                resumed += f"[Trecho já falado nesta vez: {spoken[-2400:]}. Continue de onde parou, sem repetir o trecho.]\n"
            prompt = ("" if session_id else profile_prefix) + caps_prefix + context + resumed + payload
            attempt_options = {**options, "extra_dirs": [*(options.get("extra_dirs") or []), *history_dirs]}
            previous_spoken = spoken
            if agy and voice_emit:
                command = adapter.build_command(executable=agy, stage=stage, model=model, effort=effort,
                                                project_dir=work_dir, prompt=prompt, session_id=session_id, **attempt_options)
                for item in stream_agy_voice_turn(command=command, cwd=work_dir, run_id=thread["id"], db_path=self.store.db_path):
                    if item["type"] == "delta":
                        spoken += item["text"]
                        voice_emit(item)
                    else:
                        last = AdapterResult(
                            ok=item["type"] == "done", provider=provider, model=model, effort=effort,
                            output_text=item.get("text", ""), session_id=item.get("session_id", ""),
                            usage=item.get("usage", {}), error_summary=item.get("error", ""),
                            rate_limited=bool(item.get("rate_limited")), rate_limit_reason=item.get("rate_limit_reason", ""),
                        )
            else:
                last_prog_ts = [0.0]
                last_prog_msg = [""]

                def _on_chat_line(
                    line: str,
                    _adapter=adapter,
                    _provider=provider,
                    _model=model,
                    _effort=effort,
                ) -> None:
                    msg = _adapter.extract_progress_event(line)
                    if not msg or msg == last_prog_msg[0]:
                        return
                    now_ts = time.monotonic()
                    if now_ts - last_prog_ts[0] < 1.2:
                        return
                    last_prog_ts[0] = now_ts
                    last_prog_msg[0] = msg
                    self.engine.bus.publish(
                        {
                            "id": 0,
                            "run_id": None,
                            "event_type": "chat.progress",
                            "provider": _provider,
                            "checkpoint_id": "",
                            "payload": {
                                "thread_id": thread["id"],
                                "stage": stage,
                                "message": msg,
                                "model": _model,
                                "effort": _effort,
                            },
                            "created_at": utc_now(),
                        }
                    )

                def invoke_cli(turn_prompt: str, conversation: str) -> AdapterResult:
                    return adapter.invoke(
                        stage=stage, prompt=turn_prompt, model_tier="planner" if stage == "plan" else "executor_eco",
                        project_dir=work_dir, run_id=thread["id"], db_path=self.store.db_path,
                        model_override=model, effort_override=effort, session_id=conversation, service_tier=tier,
                        timeout=None, inactivity_timeout=None, cancel_event=cancel_event,
                        on_stdout_line=_on_chat_line, **attempt_options,
                    )

                last = invoke_cli(prompt, session_id)
                if (agy and stage == "plan" and last.ok and not last.output_text.strip()
                        and "read_file" in last.denied_actions and not (cancel_event and cancel_event.is_set())):
                    guidance = (
                        "[Uma leitura foi bloqueada. Responda agora em texto com as informações disponíveis. "
                        "Conclua esta resposta sem chamar ferramentas. Diferencie sugestões de fatos "
                        "verificados. Se faltar material indispensável, peça o arquivo ou URL específico.]\n"
                    )
                    original = last
                    last = invoke_cli(guidance if original.session_id else guidance + prompt, original.session_id)
                    is_cumulative_retry = bool(
                        original.session_id
                        and last.session_id == original.session_id
                        and original.usage
                        and all(last.usage.get(k, 0) >= count for k, count in original.usage.items())
                    )
                    if not is_cumulative_retry:
                        for key, count in original.usage.items():
                            last.usage[key] = last.usage.get(key, 0) + count
                    if last.ok and not last.output_text.strip():
                        last.ok = False
                        last.error_summary = (
                            "A leitura de arquivo foi bloqueada e a retomada do plano não retornou texto. "
                            "Cole na conversa o trecho que deseja analisar e reenvie o pedido."
                        )
            self.engine.quota.invalidate(provider)
            if (last.cancelled or last.timed_out) and stage == "chat" and last.session_id:
                self.store.update_chat_thread(
                    thread["id"],
                    provider=provider,
                    model=last.model,
                    effort=last.effort,
                    cli_session_id=last.session_id,
                )
            if last.cancelled:
                return last
            if last.rate_limited:
                cd_info = self.engine.record_rate_limit(
                    provider, last.rate_limit_reason, dry_run=False
                )
                failover_reason_kind = (
                    "transient_rate_limit" if cd_info.get("transient") else "rate_limited"
                )
                failover_cooldown_until = cd_info.get("cooldown_until")
                continue
            # Agy can end a successful print turn with only its image subagent's waiting notice.
            pending_image = provider == "gemini" and re.fullmatch(
                r"(?:Invoked `?image-generator`?(?: subagent)?|`?image-generator`? invoked)[.;, ]+"
                r"(?:awaiting result|waiting for (?:the )?generated image)[. …]*",
                last.output_text.strip(), re.IGNORECASE,
            )
            if (last.ok and stage == "chat" and not voice_emit and options["permission_mode"] != "review"
                    and (last.output_text.strip() == "AGENT_TIDE_IMAGE_UNAVAILABLE" or pending_image)):
                image_unavailable = True
                last.error_summary = "Geração de imagem indisponível nesta assinatura."
                continue
            if last.ok:
                if voice_emit and spoken == previous_spoken and last.output_text:
                    voice_emit({"type": "delta", "text": (" " if previous_spoken else "") + last.output_text})
                if previous_spoken:
                    last.output_text = previous_spoken.rstrip() + " " + last.output_text.lstrip()
                persisted_tier = (
                    ""
                    if fallback
                    else ("" if tier == "default" and not thread.get("service_tier") else tier)
                )
                self.store.update_chat_thread(
                    thread["id"], provider=provider, model=last.model, effort=last.effort,
                    cli_session_id=last.session_id if stage == "chat" else "",
                    service_tier=persisted_tier,
                )
            elif voice_emit and spoken:
                last.output_text = spoken
            return last
        if image_unavailable:
            return AdapterResult(False, last.provider, last.model, effort=last.effort,
                                 error_summary="Nenhuma assinatura disponível conseguiu gerar a imagem solicitada.")
        if last.rate_limited:
            self.engine._emit("tide.failover_exhausted", provider=last.provider, payload={"thread_id": thread["id"]})
        if voice_emit and spoken:
            last.output_text = spoken
        return last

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
        if not model and not orchestrator_enabled:
            preferred_model = self.store.get_app_settings()["chat_default_models"].get(provider)
            if preferred_model:
                preferred = adapter.resolve_chat_default_model(preferred_model, effort)
                if preferred:
                    resolved_model, resolved_effort = preferred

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

    def review_plan(self, thread_id: str, message_id: str, action: str, content: str) -> dict[str, Any]:
        messages = self.store.list_chat_messages(thread_id, limit=1)
        if not messages or messages[0]["id"] != message_id or messages[0]["metadata"].get("plan_review") != "pending":
            raise ValueError("Este plano já mudou. Atualize a conversa.")
        msg = messages[0]
        if action == "approve":
            return self.send_message(thread_id, content="Plano aprovado. Execute o plano abaixo.\n\n" + msg["content"],
                                     approved_plan=True)
        if action == "save" and not content.strip():
            raise ValueError("O plano precisa ter conteúdo.")
        meta = dict(msg["metadata"])
        if action == "reject":
            meta["plan_review"] = "rejected"
        self.store.add_chat_message(
            thread_id=thread_id, message_id=message_id, role="assistant",
            content=content.strip() if action == "save" else msg["content"],
            provider=msg["provider"], model=msg["model"], effort=msg["effort"], metadata=meta,
        )
        self.engine._emit("chat.updated", payload={"thread_id": thread_id})
        return self.get_snapshot(thread_id)

    def send_message(
        self,
        thread_id: str,
        *,
        content: str = "",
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
        retry_message_id: str | None = None,
        edit_message_id: str | None = None,
        approved_plan: bool = False,
        started_at: float | None = None,
    ) -> dict[str, Any]:
        start = time.monotonic() if started_at is None else started_at

        def elapsed_ms() -> int:
            return round((time.monotonic() - start) * 1000)

        thread = self.store.get_chat_thread(thread_id)
        if not thread:
            raise ValueError(f"Conversa '{thread_id}' não encontrada.")

        existing_msgs = self.store.list_chat_messages(thread_id, limit=-1 if edit_message_id else 200)
        if edit_message_id:
            index = next((i for i, msg in enumerate(existing_msgs)
                          if msg["id"] == edit_message_id and msg["role"] == "user"), None)
            if index is None:
                raise ValueError("Mensagem enviada não encontrada.")
            original = existing_msgs[index]
            following = existing_msgs[index + 1] if index + 1 < len(existing_msgs) else None
            reply_meta_before_edit = following["metadata"] if following and following["role"] == "assistant" else {}
            orchestrator_enabled = original["metadata"].get(
                "orchestrator_enabled",
                bool(reply_meta_before_edit.get("orchestrated_run_id")) if following else thread["orchestrator_enabled"],
            )
            plan_mode = original["metadata"].get("plan_mode", reply_meta_before_edit.get("plan_mode", thread["plan_mode"]))
            attachment_ids = [a["id"] for a in self.store.list_chat_attachments(thread_id)
                              if a["message_id"] == edit_message_id]
            existing_msgs = existing_msgs[:index]
        retry_reply: dict[str, Any] | None = None
        retry_context = ""
        if retry_message_id is not None:
            if not existing_msgs or existing_msgs[-1]["id"] != retry_message_id:
                raise ValueError("Só é possível tentar novamente o último turno da conversa.")
            latest = existing_msgs.pop()
            if latest["role"] == "assistant":
                meta = latest["metadata"]
                if (
                    meta.get("execution_report") or meta.get("voice_call")
                    or not (meta.get("stopped") or meta.get("rate_limited") or meta.get("error")
                            or (meta.get("orchestrated_run_id") and latest["content"].startswith("Status do planejamento: ")))
                    or not existing_msgs or existing_msgs[-1]["role"] != "user"
                ):
                    raise ValueError("A última mensagem não tem uma tentativa pendente.")
                retry_reply = latest
                orchestrator_enabled = bool(meta.get("orchestrated_run_id"))
                if orchestrator_enabled and meta["orchestrated_run_id"] != thread.get("linked_run_id"):
                    raise ValueError("O planejamento associado à mensagem mudou.")
                latest = existing_msgs.pop()
            if latest["role"] != "user" or latest["metadata"].get("voice_call"):
                raise ValueError("A última mensagem não tem uma tentativa pendente.")
            approved_plan = bool(latest["metadata"].get("approved_plan"))
            content = latest["content"]
            attachment_ids = [
                a["id"] for a in self.store.list_chat_attachments(thread_id)
                if a["message_id"] == latest["id"]
            ]
            retry_context = (
                "[Retomada da última mensagem. Confira o estado atual e continue o trabalho pendente, "
                "preservando o que já foi concluído.]\n"
            )
            partial = (retry_reply or {}).get("metadata", {}).get("partial_text")
            if isinstance(partial, str) and partial:
                retry_context += f"[Resposta parcial da tentativa interrompida]\n{partial[-2400:]}\n\n"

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
        same_model = use_model == thread["model"] and use_provider == thread["provider"]
        service_tier = ""
        if isinstance(adapter, CodexCLIAdapter) and not use_orch:
            saved_tier = thread["service_tier"] if same_model else ""
            use_effort, service_tier = adapter.resolve_chat_options(use_model, use_effort, saved_tier)
        use_dry = thread["dry_run"] if dry_run is None else dry_run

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
        if not same_model and thread.get("service_tier"):
            updates["service_tier"] = ""
        if not existing_msgs and thread["title"].strip() in {"Nova Conversa", ""}:
            derived = _derive_chat_title(clean_content, attachments)
            if derived:
                updates["title"] = derived
        if edit_message_id:
            self.store.rewind_chat(thread_id, edit_message_id, clean_content, restart_plan=use_orch)
            transcript = self._get_thread_attachments_dir(thread_id) / "historico-da-conversa.txt"
            transcript.unlink(missing_ok=True)
            thread = {**thread, "cli_session_id": "", "linked_run_id": ""}
            self.engine._emit("chat.updated", payload={"thread_id": thread_id})
        self.store.update_chat_thread(thread_id, **updates)

        if approved_plan:
            use_plan = use_orch = False
            if use_perm == "review":
                use_perm = "default"
        if retry_message_id is None and edit_message_id is None:
            public_attachments = [_public_attachment(a) for a in attachments]
            user_meta = {"attachments": public_attachments} if public_attachments else {}
            if approved_plan:
                user_meta["approved_plan"] = True
            user_meta.update(orchestrator_enabled=use_orch, plan_mode=use_plan)
            user_msg = self.store.add_chat_message(
                thread_id=thread_id, role="user", content=clean_content, provider=use_provider,
                model=use_model, effort=use_effort, metadata=user_meta,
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

        cancel_ev = self._begin_turn_cancel_event(thread_id)
        try:
            # ---- Branch A: Orchestrator Mode ON -> Plan / Adjust / Continue inline inside this chat ----
            if use_orch:
                proj = effective_project_dir
                mode = thread["orchestrator_mode"] or settings["mode"]
                linked_id = str(thread.get("linked_run_id") or "")
                existing_run = self.store.get_run(linked_id) if linked_id else None
                if retry_message_id is not None and existing_run and existing_run["status"] not in {
                    "awaiting_approval", "paused", "failed",
                }:
                    raise ValueError("O planejamento mudou. Confira o estado atual no cartão do Orquestrador.")
                if retry_message_id is not None and existing_run and any(
                    cp["status"] != "pending" for cp in self.store.list_checkpoints(existing_run["id"])
                ):
                    raise ValueError("Use Retomar no cartão do Orquestrador para continuar os checkpoints.")

                # If a linked run is currently active, pause it cleanly before applying the new message
                if existing_run and existing_run["status"] in {
                    "executing",
                    "failover",
                    "planning",
                    "critique_gate",
                    "cross_review",
                }:
                    self.engine.pause_run(
                        existing_run["id"],
                        reason="Nova mensagem enviada pelo usuário",
                    )
                    existing_run = self.store.get_run(existing_run["id"])

                # Case A1: Linked run paused by premise flaw -> resolve and resume immediately
                if existing_run and existing_run["status"] == "paused_flaw":
                    self.engine.resume_after_flaw(
                        existing_run["id"],
                        resolution_note=user_payload_with_files,
                        background=True,
                    )
                    self.store.add_chat_message(
                        thread_id=thread_id,
                        role="assistant",
                        content="Premissa atualizada com sua diretriz. Retomando a execução de onde parou...",
                        provider=existing_run.get("active_provider") or use_provider,
                        metadata={"orchestrated_run_id": existing_run["id"], "resumed": True, "duration_ms": elapsed_ms()},
                    )
                    self.engine._emit(
                        "chat.message_created",
                        run_id=existing_run["id"],
                        provider=use_provider,
                        payload={"thread_id": thread_id, "orchestrated_run_id": existing_run["id"]},
                    )
                    return self.get_snapshot(thread_id)  # type: ignore[return-value]

                # Case A2: Linked run paused with checkpoints -> record user's guidance and continue from next checkpoint
                if retry_message_id is None and existing_run and existing_run["status"] == "paused":
                    existing_cps = self.store.list_checkpoints(existing_run["id"])
                    if existing_cps:
                        self.store.update_run(
                            existing_run["id"],
                            mode=mode,
                            dry_run=bool(use_dry),
                        )
                        next_cp = next((c for c in existing_cps if c["status"] != "completed"), None)
                        self.engine.resume_run_background(
                            existing_run["id"],
                            user_note=user_payload_with_files,
                        )
                        cp_hint = (
                            f" a partir do checkpoint #{next_cp['seq']} ({next_cp['title']})"
                            if next_cp
                            else ""
                        )
                        self.store.add_chat_message(
                            thread_id=thread_id,
                            role="assistant",
                            content=f"Diretriz registrada. Continuando de onde parou{cp_hint}...",
                            provider=existing_run.get("active_provider") or use_provider,
                            metadata={"orchestrated_run_id": existing_run["id"], "resumed": True, "duration_ms": elapsed_ms()},
                        )
                        self.engine._emit(
                            "chat.message_created",
                            run_id=existing_run["id"],
                            provider=use_provider,
                            payload={"thread_id": thread_id, "orchestrated_run_id": existing_run["id"]},
                        )
                        return self.get_snapshot(thread_id)  # type: ignore[return-value]

                # Case A3: Linked run awaiting approval (or paused before checkpoints) -> adjust SAME plan preserving original goal!
                replanning_existing = bool(
                    existing_run
                    and (existing_run["status"] in {"awaiting_approval", "paused"} or retry_message_id is not None)
                )
                if replanning_existing and existing_run is not None:
                    run = existing_run
                    self.store.update_run(
                        run["id"],
                        mode=mode,
                        dry_run=bool(use_dry),
                        provider_order=settings["provider_order"],
                    )
                    if retry_message_id is None:
                        self.engine.handoff.log_decision(
                            run["id"], "user", "Resposta / ajuste do usuário ao plano", user_payload_with_files,
                        )
                    feedback = "" if retry_message_id is not None and run["goal"] == user_payload_with_files else user_payload_with_files
                    run_snap = self.engine.run_plan(
                        run["id"],
                        feedback=feedback,
                        cancel_event=cancel_ev,
                    )
                else:
                    # Case A4: Brand-new orchestrated run
                    if edit_message_id and existing_msgs:
                        history, _ = self._history_context(thread_id, existing_msgs, 10000)
                        user_payload_with_files = history + user_payload_with_files
                    run = self.store.create_run(
                        goal=user_payload_with_files,
                        project_dir=proj,
                        title=_derive_chat_title(effective_user_text, attachments) or effective_user_text.splitlines()[0][:64],
                        mode=mode,
                        cross_review=bool(settings["cross_review"]),
                        dry_run=bool(use_dry),
                        provider_order=settings["provider_order"],
                        chat_thread_id=thread_id,
                    )
                    self.store.update_chat_thread(thread_id, linked_run_id=run["id"])
                    self.engine._emit(
                        "chat.updated",
                        run_id=run["id"],
                        provider=use_provider,
                        payload={"thread_id": thread_id, "linked_run_id": run["id"]},
                    )
                    run_snap = self.engine.run_plan(run["id"], cancel_event=cancel_ev)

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
                if cancel_ev.is_set():
                    reply_text = (
                        "Planejamento interrompido pelo usuário. O plano anterior foi mantido abaixo — envie outra mensagem ou clique em Aprovar para continuar."
                        if cp_count > 0
                        else "Planejamento interrompido pelo usuário. Envie sua próxima mensagem para continuar de onde parou."
                    )
                    reply_meta: dict[str, Any] = {
                        "orchestrated_run_id": run["id"],
                        "stopped": True,
                    }
                elif run_snap["run"]["status"] == "awaiting_approval":
                    action_verb = "Plano atualizado" if replanning_existing else "Plano gerado"
                    reply_text = (
                        f"{action_verb} com {cp_count} checkpoints no perfil {mode_label} "
                        f"({unverified_count} itens [NÃO VERIFICADO] identificados). "
                        "Revise o card abaixo para aprovar ou ajustar antes de executar."
                    )
                    reply_meta = {
                        "orchestrated_run_id": run["id"],
                        "planner_attempt": planner_details.get("attempt"),
                        "plan_markdown": run_snap["run"]["plan_markdown"],
                    }
                    ready = next((e for e in reversed(run_snap["events"])
                                  if e["event_type"] == "run.awaiting_approval"), None)
                    if ready and ready["payload"].get("usage"):
                        reply_meta["usage"] = ready["payload"]["usage"]
                else:
                    reply_text = f"Status do planejamento: {run_snap['run']['status']} — {run_snap['run'].get('last_error') or run_snap['run'].get('plan_summary')}"
                    reply_meta = {
                        "orchestrated_run_id": run["id"],
                        "planner_attempt": planner_details.get("attempt"),
                        "error": True,
                    }

                self.store.add_chat_message(
                    thread_id=thread_id,
                    role="assistant",
                    content=reply_text,
                    provider=planner_event["provider"] if planner_event else use_provider,
                    model=planner_details.get("model", ""),
                    effort=planner_details.get("effort", ""),
                    metadata={**reply_meta, "duration_ms": elapsed_ms(), "dry_run": bool(use_dry)},
                    message_id=retry_reply["id"] if retry_reply else None,
                )
                self.engine._emit(
                    "chat.message_created",
                    run_id=run["id"],
                    provider=use_provider,
                    payload={"thread_id": thread_id, "orchestrated_run_id": run["id"]},
                )
                return self.get_snapshot(thread_id)  # type: ignore[return-value]

            # ---- Branch B: Direct Conversation Mode (NO /plan mode; reuse CLI session for prompt cache) ----
            reply_id = retry_reply["id"] if retry_reply else f"msg-{uuid.uuid4().hex[:10]}"
            is_normal_chat = thread["kind"] == "normal" and not approved_plan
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
                if profile_bits
                else ""
            )
            caps_prefix = self._format_capabilities_note(
                allow_web_search=use_web_search,
                allow_browser=use_browser,
                has_attachments=bool(attachments),
                permission_mode="review" if use_plan else use_perm,
            )

            if thread["project_dir"]:
                profile_prefix += f"[Projeto: {Path(thread['project_dir']).name} | Branch: {thread['branch_name'] or 'main'}]\n"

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
                    "turbo": "Acesso livre",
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
                folder = output_folder(self.store.db_path, thread_id, reply_id)
                publish = not use_plan and use_perm != "review"
                if publish:
                    caps_prefix += output_instructions(folder, use_browser)
                    caps_prefix += (
                        "Se a ferramenta estiver ausente ou negar acesso pelo plano, responda somente AGENT_TIDE_IMAGE_UNAVAILABLE "
                        "para que o chat tente outra assinatura. Use esse sinal apenas para indisponibilidade da ferramenta, "
                        "preservando recusas de conteúdo. Para diagramas Mermaid prossiga normalmente. "
                    ) + "\n"
                    extra_dirs.append(folder)
                else:
                    caps_prefix += "[Apresente o plano completo em Markdown nesta resposta para revisão e edição no chat.]\n"
                    caps_prefix += "[Para diagramas, responda com um bloco de código mermaid.]\n"
                    if use_browser:
                        caps_prefix += BROWSER_INSTRUCTION
                res = self._invoke_chat_turn(
                    thread, existing_msgs, selection=(use_provider, use_model, use_effort),
                    profile_mode=thread["orchestrator_mode"] or settings["mode"], stage=cli_stage,
                    payload=f"{retry_context}Usuário: {user_payload_with_files}", profile_prefix=profile_prefix,
                    caps_prefix=caps_prefix, work_dir=work_dir, service_tier=service_tier,
                    cancel_event=cancel_ev,
                    options={
                        "lightweight_chat": is_normal_chat and not use_plan,
                        "allow_web_search": use_web_search, "allow_browser": use_browser,
                        "permission_mode": use_perm, "extra_dirs": extra_dirs, "image_paths": image_paths,
                    },
                )
                use_provider, use_model, use_effort = res.provider, res.model, res.effort
                if res.cancelled:
                    partial_out = (res.output_text or "").strip()
                    reply_text = (
                        f"{partial_out}\n\nExecução interrompida pelo usuário."
                        if partial_out
                        else "Execução interrompida pelo usuário."
                    )
                    reply_meta = {"stopped": True, "partial_text": partial_out}
                elif res.rate_limited:
                    reply_text = "⚠️ A cota foi atingida. Nenhuma outra assinatura da fila está disponível no momento."
                    reply_meta = {"rate_limited": True}
                elif not res.ok:
                    reply_text = f"⚠️ Erro ao executar {use_provider} ({use_model} / {use_effort}):\n{res.error_summary}"
                    reply_meta = {"error": True}
                    if res.timed_out and res.output_text.strip():
                        reply_meta["partial_text"] = res.output_text.strip()
                else:
                    reply_meta = {"dry_run": False, "exit_code": res.exit_code}
                    reply_text, outputs = collect_outputs(folder, res.output_text, use_browser, existing_msgs)
                    reply_meta.update(outputs)
                    if ((use_plan or use_perm == "review") and use_provider == "gemini"
                            and re.fullmatch(r"[0-9a-fA-F-]{36}", res.session_id or "")):
                        native_plan = Path.home() / ".gemini" / "antigravity-cli" / "brain" / res.session_id / "implementation_plan.md"
                        if native_plan.as_uri() in reply_text and native_plan.resolve() == native_plan and native_plan.is_file():
                            try:
                                full_plan = native_plan.read_text(encoding="utf-8-sig").strip()
                                if full_plan:
                                    reply_text = full_plan + "\n\n---\n\n" + reply_text.replace(
                                        f"[implementation_plan.md]({native_plan.as_uri()})", "Markdown acima"
                                    )
                            except (OSError, UnicodeError):
                                pass
                    if not reply_text.strip():
                        if outputs.get("artifacts"):
                            reply_text = "Arquivos disponíveis em anexo."
                        elif outputs.get("open_tab"):
                            reply_text = "Link disponível para abrir."
                        else:
                            reply_text = f"⚠️ {use_provider} encerrou a execução sem enviar uma resposta."
                            if res.denied_actions:
                                reply_text += " Ações bloqueadas: " + ", ".join(res.denied_actions) + "."
                            reply_meta["error"] = True
                if res.usage:
                    turn_usage = dict(res.usage)
                    if use_provider == "gemini" and res.session_id:
                        reply_meta["session_id"] = res.session_id
                        reply_meta["session_usage"] = dict(res.usage)
                        # `agy --conversation` reports cumulative session totals; subtract prior snapshot on same session.
                        prev_snap: dict[str, Any] | None = None
                        for prev in reversed(existing_msgs):
                            if prev.get("role") != "assistant" or prev.get("provider") != "gemini":
                                continue
                            pm = prev.get("metadata") or {}
                            if pm.get("session_id") == res.session_id and isinstance(pm.get("session_usage"), dict):
                                prev_snap = pm["session_usage"]
                                break
                            if (
                                not pm.get("session_id")
                                and thread.get("cli_session_id") == res.session_id
                                and isinstance(pm.get("usage"), dict)
                            ):
                                prev_snap = pm["usage"]
                                break
                        if prev_snap:
                            # Normalize historical agy snapshot where cache_read_tokens was excluded from input_tokens
                            p_in = int(prev_snap.get("input_tokens") or 0)
                            p_out = int(prev_snap.get("output_tokens") or 0)
                            p_cache = int(prev_snap.get("cache_read_tokens") or 0)
                            p_tot = int(prev_snap.get("total_tokens") or 0)
                            if p_cache > p_in:
                                p_in += p_cache
                                p_tot = max(p_tot, p_in + p_out)
                            prev_norm = {
                                "input_tokens": p_in,
                                "output_tokens": p_out,
                                "cache_read_tokens": p_cache,
                                "total_tokens": p_tot,
                            }
                            if all(int(turn_usage.get(k, 0)) >= prev_norm[k] for k in prev_norm) and any(
                                int(turn_usage.get(k, 0)) > prev_norm[k] for k in prev_norm
                            ):
                                turn_usage = {k: int(turn_usage.get(k, 0)) - prev_norm[k] for k in prev_norm}
                    reply_meta["usage"] = turn_usage
                if res.service_tier and res.service_tier != "default":
                    reply_meta["service_tier"] = res.service_tier

            if ((use_plan or use_perm == "review") and
                    not any(reply_meta.get(k) for k in ("error", "stopped", "rate_limited"))):
                reply_meta["plan_review"] = "pending"
            assistant_msg = self.store.add_chat_message(
                thread_id=thread_id,
                role="assistant",
                content=reply_text,
                provider=use_provider,
                model=use_model,
                effort=use_effort,
                metadata={**reply_meta, "duration_ms": elapsed_ms()},
                message_id=reply_id,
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
        finally:
            self._end_turn_cancel_event(thread_id, cancel_ev)

    def send_voice_turn(self, thread_id: str, content: str, emit: Callable[[dict[str, Any]], None]) -> None:
        started_at = time.monotonic()
        thread = self.store.get_chat_thread(thread_id)
        if not thread:
            raise ValueError("Conversa não encontrada.")
        if not content.strip():
            raise ValueError("A mensagem de voz está vazia.")
        history = self.store.list_chat_messages(thread_id)
        if not history and thread["title"].strip() in {"Nova Conversa", ""}:
            derived = _derive_chat_title(content.strip(), [])
            if derived:
                self.store.update_chat_thread(thread_id, title=derived)
        mode = thread["orchestrator_mode"] or self.engine.get_orchestrator_settings()["mode"]
        provider = thread["provider"]
        model, effort = thread["model"], thread["effort"]
        if not model:
            model, effort = self.engine.resolve_run_profile(provider, mode, "executor")
        voice_meta = {"voice_call": True}
        self.store.add_chat_message(thread_id=thread_id, role="user", content=content, provider=provider, model=model, effort=effort, metadata=voice_meta)
        project_dir = thread.get("worktree_path") or thread["project_dir"]
        work_dir = Path(project_dir) if project_dir and Path(project_dir).is_dir() else self._get_lightweight_chat_cwd()
        app = self.store.get_app_settings()
        options = {
            "allow_web_search": thread["web_search_enabled"], "allow_browser": thread["browser_enabled"],
            "permission_mode": thread["permission_mode"], "lightweight_chat": not project_dir,
        }
        voice_options = {key: options[key] for key in ("allow_web_search", "allow_browser")}
        result = self._invoke_chat_turn(
            thread, history, selection=(provider, model, effort), profile_mode=mode, stage="chat",
            payload=f"Usuário: {content}", work_dir=work_dir, options=options,
            service_tier=thread.get("service_tier", ""), voice_emit=emit,
            profile_prefix=build_jarvis_voice_prompt(
                "", is_first_turn=True, project_name=Path(project_dir).name if project_dir else "",
                branch_name=thread["branch_name"], user_name=app.get("user_name", ""),
                user_role=app.get("user_role", ""), user_context=app.get("user_context", ""), **voice_options,
            ),
            caps_prefix=build_jarvis_voice_prompt("", is_first_turn=False, **voice_options),
        )
        text = result.output_text if result.ok else (
            "Nenhuma outra assinatura está disponível após o limite de cota."
            if result.rate_limited else result.error_summary
        )
        partial = result.output_text.strip() if not result.ok else ""
        self.store.add_chat_message(
            thread_id=thread_id, role="assistant", content=text, provider=result.provider, model=result.model, effort=result.effort,
            metadata={
                **voice_meta, "usage": result.usage, "error": not result.ok, "partial_voice_text": partial,
                "duration_ms": round((time.monotonic() - started_at) * 1000),
            },
        )
        self.engine._emit("chat.message_created", provider=result.provider, payload={"thread_id": thread_id, **voice_meta})
        if result.ok:
            emit({"type": "done", "text": text, "session_id": result.session_id, "usage": result.usage})
        else:
            emit({"type": "error", "error": text})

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
        project_dir = thread["project_dir"] or str(get_repo_root())
        fallback_label = (
            f"{Path(project_dir).name} ({thread['branch_name']})"
            if thread["project_dir"] and thread.get("branch_name")
            else (Path(project_dir).name if thread["project_dir"] else "Nova tarefa")
        )
        goal = "\n".join(user_prompts[-3:]).strip() or thread["title"] or fallback_label
        run = self.store.create_run(
            goal=goal,
            project_dir=project_dir,
            title=thread["title"] or goal[:64],
            mode=mode or thread["orchestrator_mode"] or self.engine.get_orchestrator_settings()["mode"],
            cross_review=cross_review,
            dry_run=dry_run,
            provider_order=self.engine.get_provider_order(),
            chat_thread_id=thread_id,
        )
        self.store.update_chat_thread(
            thread_id, linked_run_id=run["id"], orchestrator_enabled=True
        )
        return self.engine.run_plan(run["id"])
