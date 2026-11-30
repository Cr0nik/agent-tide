"""Claude Code official CLI adapter (subscription OAuth only, stdin prompt, shell=False)."""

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
    ) -> list[str]:
        # Verified flags via `claude --help`: -p, --model, --output-format json, --permission-mode, --no-session-persistence
        # Prompt is passed via stdin to avoid Windows 8191-char .cmd command line limit.
        perm_mode = "plan" if stage in {"plan", "cross_review"} else "acceptEdits"
        cmd = [
            executable,
            "-p",
            "--output-format",
            "json",
            "--permission-mode",
            perm_mode,
            "--no-session-persistence",
        ]
        if model:
            cmd.extend(["--model", model])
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
