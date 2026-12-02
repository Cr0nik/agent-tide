"""Claude Code official CLI adapter (subscription OAuth only, --model + --effort, stdin prompt, shell=False)."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any

from backend.orchestrator.adapters.base import BaseCLIAdapter, build_sanitized_env
from backend.scripts.register_stack import resolve_executable


class ClaudeCLIAdapter(BaseCLIAdapter):
    provider_name = "claude"

    def resolve_binary(self) -> str | None:
        return resolve_executable("claude")

    def check_auth(self, executable: str) -> tuple[bool, str]:
        try:
            proc = subprocess.run(
                [executable, "auth", "status"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=10,
                env=build_sanitized_env(),
                shell=False,
            )
            raw = (proc.stdout or "").strip()
            if raw.startswith("{"):
                data = json.loads(raw)
                logged_in = bool(data.get("loggedIn"))
                method = data.get("authMethod", "none")
                if logged_in:
                    return True, f"Autenticado via assinatura ({method})."
                return False, "Aguardando login OAuth: execute `claude auth login`."
            if proc.returncode == 0:
                return True, "Autenticado."
            return False, (proc.stderr or raw or "Não autenticado.").strip()
        except Exception as exc:
            return False, f"Falha ao verificar auth do Claude: {exc}"

    def _discover_models(self, executable: str) -> dict[str, dict[str, Any]]:
        request = {
            "type": "control_request", "request_id": "agent-tide-models",
            "request": {"subtype": "initialize"},
        }
        try:
            proc = subprocess.run(
                [executable, "-p", "--verbose", "--input-format", "stream-json", "--output-format",
                 "stream-json", "--no-session-persistence", "--permission-mode", "plan", "--tools", "",
                 "--strict-mcp-config", "--mcp-config", '{"mcpServers":{}}',
                 "--settings", '{"disableAllHooks":true}'],
                input=json.dumps(request) + "\n", capture_output=True, text=True, encoding="utf-8",
                errors="replace", timeout=8, env=build_sanitized_env(), check=True,
            )
        except (OSError, subprocess.SubprocessError):
            return {}
        for line in proc.stdout.splitlines():
            try:
                message = json.loads(line)
            except ValueError:
                continue
            response = message.get("response") if isinstance(message, dict) else None
            if not isinstance(response, dict) or response.get("request_id") != request["request_id"]:
                continue
            result = response.get("response")
            if response.get("subtype") == "success" and isinstance(result, dict):
                models = result.get("models")
                return self._model_options(models) if isinstance(models, list) else {}
        return {}

    def _model_options(self, models: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
        configured = self._configured_models(None)
        catalog = {}
        for model in models:
            if not isinstance(model, dict) or not isinstance(model.get("value"), str):
                continue
            model_id = model["value"]
            option = {"id": model_id, "label": model.get("displayName") or model_id}
            known = configured.get(model_id, {})
            levels = model.get("supportedEffortLevels", known.get("supported_efforts"))
            if levels is not None or model.get("supportsEffort") is False:
                option["supported_efforts"] = levels or []
            if levels:
                default = known.get("default_effort", "medium")
                option["default_effort"] = default if default in levels else levels[0]
            catalog[model_id] = option
        return catalog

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
        # Verified via `claude --help`:
        # - `--permission-mode` choices: acceptEdits, auto, bypassPermissions, manual, dontAsk, plan.
        # - Map local permission modes cleanly in headless `-p` chat:
        #   review  -> `--permission-mode plan` (read-only; propose commands for user approval)
        #   default -> `--permission-mode acceptEdits`
        #   auto    -> `--permission-mode auto` (+ `--chrome` if allow_browser)
        #   turbo   -> `--permission-mode bypassPermissions` (+ `--chrome` if allow_browser)
        # - Only disable tools (`--tools ""`) for strict lightweight chats with no web/browser/files/mode.
        dirs = [str(d) for d in (extra_dirs or []) if d]
        perm = (permission_mode or "").strip().lower()
        cmd = [
            executable,
            "-p",
            "--output-format",
            "json",
        ]
        if stage in {"plan", "cross_review"}:
            cmd.extend(["--permission-mode", "plan", "--no-session-persistence"])
        elif stage == "execute":
            if perm == "turbo" or allow_browser:
                cmd.extend(["--permission-mode", "bypassPermissions", "--no-session-persistence"])
            else:
                cmd.extend(["--permission-mode", "acceptEdits", "--no-session-persistence"])
            if not allow_browser:
                cmd.extend(["--disallowedTools", "mcp__playwright__*"])
        else:
            if perm == "review":
                cmd.extend(["--permission-mode", "plan"])
            elif perm == "default":
                cmd.extend(["--permission-mode", "acceptEdits"])
                if allow_browser:
                    cmd.extend(["--allowedTools", "mcp__playwright__*"])
                else:
                    cmd.extend(["--disallowedTools", "mcp__playwright__*"])
            elif perm == "auto":
                if allow_browser:
                    cmd.extend(["--allowedTools", "mcp__playwright__*"])
                else:
                    cmd.extend(["--disallowedTools", "mcp__playwright__*"])
                cmd.extend(["--permission-mode", "auto"])
            elif perm == "turbo":
                cmd.extend(["--permission-mode", "bypassPermissions"])
                if not allow_browser:
                    cmd.extend(["--disallowedTools", "mcp__playwright__*"])
            elif allow_browser:
                cmd.extend(["--permission-mode", "bypassPermissions"])
            elif allow_web_search:
                cmd.extend(
                    [
                        "--permission-mode",
                        "dontAsk",
                        "--allowedTools",
                        "WebSearch",
                        "WebFetch",
                        "Read",
                        "--disallowedTools",
                        "mcp__playwright__*",
                    ]
                )
            elif dirs:
                cmd.extend(["--permission-mode", "dontAsk", "--allowedTools", "Read"])
            elif lightweight_chat:
                cmd.extend(["--tools", ""])
            if session_id:
                cmd.extend(["--resume", session_id])
        for d in dirs:
            cmd.extend(["--add-dir", d])
        if model:
            cmd.extend(["--model", model])
        if effort in {"low", "medium", "high", "xhigh", "max"}:
            cmd.extend(["--effort", effort])
        return cmd

    def parse_output(self, stdout: str, stderr: str) -> str:
        raw = stdout.strip()
        if not raw:
            return stderr.strip()
        try:
            data = json.loads(raw)
            if isinstance(data, dict) and ("result" in data or "content" in data):
                return str(data.get("result") or data.get("content") or "")
        except Exception:
            pass
        return raw
