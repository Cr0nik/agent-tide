"""Codex official CLI adapter (ChatGPT subscription OAuth only, -m + model_reasoning_effort, stdin prompt)."""

from __future__ import annotations

import json
import re
import subprocess
import threading
import time
from pathlib import Path
from typing import Any, Callable

from backend.orchestrator.adapters.base import (
    AdapterResult,
    BaseCLIAdapter,
    build_sanitized_env,
    compress_stdout,
    sanitize_assistant_output,
)
from backend.orchestrator.adapters.codex_rpc import codex_rpc
from backend.paths import get_user_home
from backend.scripts.register_stack import (
    check_codex_hooks_support,
    resolve_codex_executable,
)


class CodexCLIAdapter(BaseCLIAdapter):
    provider_name = "codex"

    def resolve_binary(self) -> str | None:
        return resolve_codex_executable(self.home_dir)

    def _codex_env(self) -> dict[str, str]:
        env = build_sanitized_env()
        if self.home_dir != get_user_home():
            env["CODEX_HOME"] = str(self.home_dir / ".codex")
        return env

    def check_auth(self, executable: str) -> tuple[bool, str]:
        try:
            proc = subprocess.run(
                [executable, "login", "status"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=10,
                env=self._codex_env(),
                shell=False,
            )
            combined = f"{proc.stdout}\n{proc.stderr}".strip()
            if proc.returncode == 0 and "using chatgpt" in combined.lower():
                return True, f"Autenticado via assinatura ChatGPT ({combined[:80]})."
            return False, "Aguardando login OAuth: execute `codex login` (ou `codex login --device-auth`)."
        except Exception as exc:
            return False, f"Falha ao verificar auth do Codex: {exc}"

    def _discover_models(self, executable: str) -> dict[str, dict[str, Any]]:
        models: dict[str, dict[str, Any]] = {}
        try:
            with codex_rpc(executable, self._codex_env()) as rpc:
                params: dict[str, Any] = {"limit": 100, "includeHidden": False}
                deadline = time.monotonic() + 10
                request_id = 2
                while time.monotonic() < deadline:
                    rpc.send("model/list", params, id=request_id)
                    page = rpc.receive(request_id, deadline - time.monotonic()).get("result")
                    if not isinstance(page, dict) or not isinstance(page.get("data"), list):
                        return {}
                    for item in page["data"]:
                        if not item.get("hidden"):
                            option = _model_option(item)
                            models[option["id"]] = option
                    cursor = page.get("nextCursor")
                    if cursor is None:
                        return models
                    if cursor == params.get("cursor"):
                        break
                    params["cursor"] = cursor
                    request_id += 1
        except (OSError, KeyError, TypeError, AttributeError):
            pass
        return {}

    def _has_playwright_mcp(self) -> bool:
        toml_path = self.home_dir / ".codex" / "config.toml"
        if not toml_path.exists():
            return False
        try:
            text = toml_path.read_text(encoding="utf-8", errors="replace")
            return "[mcp_servers.playwright]" in text
        except OSError:
            return False

    def resolve_chat_options(self, model: str, effort: str, service_tier: str) -> tuple[str, str]:
        option = self._model_catalog.get(model)
        if option is None:
            return effort, "default" if service_tier == "default" else ""
        _, effort = self.resolve_model_choice(model, effort)
        tiers = {tier["id"] for tier in option.get("service_tiers", [])}
        if not tiers:
            return effort, ""
        if service_tier not in tiers and service_tier != "default":
            default_tier = option["default_service_tier"]
            service_tier = default_tier if default_tier in tiers else "default"
        return effort, service_tier

    def build_command(
        self,
        *,
        executable: str,
        stage: str,
        model: str,
        project_dir: Path,
        effort: str = "",
        prompt: str = "",
        session_id: str = "",
        lightweight_chat: bool = False,
        allow_web_search: bool = False,
        allow_browser: bool = False,
        permission_mode: str = "",
        service_tier: str = "",
        extra_dirs: list[Path] | None = None,
        image_paths: list[Path] | None = None,
    ) -> list[str]:
        # Verified via `codex --help`, `codex exec --help`, and `codex --search exec --help`:
        # - Top-level `--search` enables native Responses `web_search` (no per-call approval).
        # - `-s` (`read-only`, `workspace-write`, `danger-full-access`) enforces local permission modes:
        #   review  -> `read-only`
        #   default -> `workspace-write`
        #   auto    -> `danger-full-access` if allow_browser else `workspace-write`
        #   turbo   -> `danger-full-access`
        # - `--add-dir <DIR>` grants access to uploaded session attachments.
        # - `-i <FILE>` attaches uploaded images natively for multimodal vision.
        perm = (permission_mode or "").strip().lower()
        if stage in {"plan", "cross_review"}:
            sandbox = "read-only"
        elif stage == "chat":
            if perm == "review":
                sandbox = "read-only"
            elif perm == "default":
                sandbox = "danger-full-access" if allow_browser else "workspace-write"
            elif perm == "auto":
                sandbox = "danger-full-access" if allow_browser else "workspace-write"
            elif perm == "turbo":
                sandbox = "danger-full-access"
            else:
                sandbox = "danger-full-access" if allow_browser else "read-only"
        else:
            sandbox = "danger-full-access" if (allow_browser or perm == "turbo") else "workspace-write"

        cmd = [executable]
        if allow_web_search:
            cmd.append("--search")
        cmd.extend(
            [
                "exec",
                "--json",
                "-C",
                str(project_dir),
                "-s",
                sandbox,
                "-c",
                'approval_policy="never"',
            ]
        )
        if stage == "chat":
            cmd.append("--skip-git-repo-check")
        else:
            cmd.append("--ephemeral")
        for d in (extra_dirs or []):
            if d:
                cmd.extend(["--add-dir", str(d)])
        if model:
            cmd.extend(["-m", model])
        if re.fullmatch(r"[a-zA-Z0-9_-]+", effort):
            cmd.extend(["-c", f'model_reasoning_effort="{effort}"'])
        if re.fullmatch(r"[a-zA-Z0-9_-]+", service_tier):
            cmd.extend(["-c", f'service_tier="{service_tier}"'])
        if not allow_browser and stage in {"chat", "execute"} and self._has_playwright_mcp():
            cmd.extend(["-c", "mcp_servers.playwright.enabled=false"])
        if stage == "chat" and session_id:
            cmd.append("resume")
        for img in (image_paths or []):
            if img:
                cmd.extend(["-i", str(img)])
        if stage == "chat" and session_id:
            cmd.append(session_id)
        cmd.append("-")
        return cmd

    def extract_session_id(self, stdout: str) -> str:
        for line in stdout.splitlines():
            try:
                event = json.loads(line)
            except ValueError:
                continue
            if isinstance(event, dict) and event.get("type") == "thread.started":
                return str(event.get("thread_id") or "")
        return super().extract_session_id(stdout)

    def parse_output(self, stdout: str, stderr: str) -> str:
        last_msg = ""
        recognized_stream = False
        for line in stdout.splitlines():
            line = line.strip()
            if not line.startswith("{"):
                continue
            try:
                evt = json.loads(line)
                if isinstance(evt, dict):
                    event_type = str(evt.get("type") or "")
                    if event_type.startswith(("thread.", "turn.", "item.")) or event_type == "error":
                        recognized_stream = True
                        item = evt.get("item") or {}
                        text = item.get("text") if event_type == "item.completed" and isinstance(item, dict) and item.get("type") == "agent_message" else ""
                    else:
                        text = evt.get("message") or evt.get("text") or ""
                    if text:
                        last_msg = str(text)
            except Exception:
                continue
        raw = last_msg if recognized_stream else last_msg or stdout.strip() or stderr.strip()
        return sanitize_assistant_output(raw)

    def extract_progress_event(self, line: str) -> str:
        s = line.strip()
        if not s.startswith("{"):
            return ""
        try:
            evt = json.loads(s)
        except Exception:
            return ""
        if not isinstance(evt, dict):
            return ""
        etype = str(evt.get("type") or "")
        item = evt.get("item") if isinstance(evt.get("item"), dict) else {}
        itype = str(item.get("type") or "")
        if etype in {"item.started", "item.completed"} and itype:
            if itype == "command_execution":
                cmd_txt = str(item.get("command") or "").strip().splitlines()[0][:90]
                return f"Comando: {cmd_txt}" if cmd_txt else "Executando comando no workspace..."
            if itype == "file_change":
                changes = item.get("changes") or []
                if isinstance(changes, list) and changes:
                    paths = [str(c.get("path") or "") for c in changes if isinstance(c, dict) and c.get("path")]
                    if paths:
                        return f"Alterando arquivo: {', '.join(paths[:3])}"
                return "Editando arquivos..."
            if itype == "mcp_tool_call":
                tool = str(item.get("tool") or item.get("server") or "MCP")
                browser_labels = {
                    "browser_navigate": "Navegador: abrindo página...",
                    "browser_snapshot": "Navegador: inspecionando elementos...",
                    "browser_click": "Navegador: clicando na interface...",
                    "browser_fill_form": "Navegador: preenchendo formulário...",
                    "browser_type": "Navegador: digitando no campo...",
                    "browser_select_option": "Navegador: selecionando opção...",
                    "browser_take_screenshot": "Navegador: capturando tela...",
                    "browser_console_messages": "Navegador: verificando erros no console...",
                    "browser_network_requests": "Navegador: verificando requisições de rede...",
                    "browser_resize": "Navegador: testando responsividade...",
                    "browser_tabs": "Navegador: gerenciando abas...",
                }
                for key, label in browser_labels.items():
                    if tool.endswith(key):
                        return label
                return f"Consultando ferramenta {tool}..."
            if itype == "web_search":
                return "Pesquisando na web..."
            if itype == "reasoning" and etype == "item.completed":
                txt = " ".join(str(item.get("text") or "").split())[:95]
                if txt:
                    return f"Raciocinando: {txt}"
        return ""

    def invoke(
        self,
        *,
        stage: str,
        prompt: str,
        model_tier: str,
        project_dir: Path,
        run_id: str,
        checkpoint_id: str = "",
        db_path: Path | None = None,
        timeout: int | None = None,
        inactivity_timeout: int | None = None,
        cancel_event: threading.Event | None = None,
        on_stdout_line: Callable[[str], None] | None = None,
        model_override: str = "",
        effort_override: str | None = None,
        session_id: str = "",
        lightweight_chat: bool = False,
        allow_web_search: bool = False,
        allow_browser: bool = False,
        permission_mode: str = "",
        service_tier: str = "",
        extra_dirs: list[Path] | None = None,
        image_paths: list[Path] | None = None,
    ) -> AdapterResult:
        res = super().invoke(
            stage=stage,
            prompt=prompt,
            model_tier=model_tier,
            project_dir=project_dir,
            run_id=run_id,
            checkpoint_id=checkpoint_id,
            db_path=db_path,
            timeout=timeout,
            inactivity_timeout=inactivity_timeout,
            cancel_event=cancel_event,
            on_stdout_line=on_stdout_line,
            model_override=model_override,
            effort_override=effort_override,
            session_id=session_id,
            lightweight_chat=lightweight_chat,
            allow_web_search=allow_web_search,
            allow_browser=allow_browser,
            permission_mode=permission_mode,
            service_tier=service_tier,
            extra_dirs=extra_dirs,
            image_paths=image_paths,
        )
        exe = self.resolve_binary()
        if not check_codex_hooks_support(exe):
            res.output_text = compress_stdout(res.output_text, max_chars=6000)
        return res


def _model_option(item: dict[str, Any]) -> dict[str, Any]:
    service_tiers = [
        {"id": tier["id"], "label": tier["name"], "description": tier.get("description", "")}
        for tier in item.get("serviceTiers", [])
    ]
    if not service_tiers:
        service_tiers = [
            {"id": tier, "label": tier.capitalize()}
            for tier in item.get("additionalSpeedTiers", [])
        ]
    return {
        "id": item["model"],
        "label": item["displayName"],
        "supported_efforts": [choice["reasoningEffort"] for choice in item["supportedReasoningEfforts"]],
        "default_effort": item["defaultReasoningEffort"],
        "service_tiers": service_tiers,
        "default_service_tier": item.get("defaultServiceTier"),
    }
