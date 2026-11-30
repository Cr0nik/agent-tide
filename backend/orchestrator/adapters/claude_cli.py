"""Claude Code official CLI adapter (subscription OAuth only, --model + --effort, stdin prompt, shell=False)."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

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
        extra_dirs: list[Path] | None = None,
        image_paths: list[Path] | None = None,
    ) -> list[str]:
        # Verified via `claude --help`:
        # - ONLY use `--permission-mode plan` for Orchestrator `plan`/`cross_review`!
        # - When `allow_browser` is enabled in chat, pass `--chrome --permission-mode bypassPermissions`
        #   so Claude can open/control Chrome, perform web research, and run tools non-interactively.
        # - When only `allow_web_search` is enabled, enable `WebSearch WebFetch Read` with `dontAsk`.
        # - Only disable tools (`--tools ""`) for strict lightweight chats with no web/browser/files.
        dirs = [str(d) for d in (extra_dirs or []) if d]
        cmd = [
            executable,
            "-p",
            "--output-format",
            "json",
        ]
        if stage in {"plan", "cross_review"}:
            cmd.extend(["--permission-mode", "plan", "--no-session-persistence"])
        elif stage == "execute":
            cmd.extend(["--permission-mode", "acceptEdits", "--no-session-persistence"])
        else:
            if allow_browser:
                cmd.extend(["--chrome", "--permission-mode", "bypassPermissions"])
            elif allow_web_search:
                cmd.extend(
                    [
                        "--permission-mode",
                        "dontAsk",
                        "--allowedTools",
                        "WebSearch",
                        "WebFetch",
                        "Read",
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
            if isinstance(data, dict):
                return str(data.get("result") or data.get("content") or raw)
        except Exception:
            pass
        return raw
