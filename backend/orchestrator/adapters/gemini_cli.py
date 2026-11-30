"""Gemini official CLI adapter (Google OAuth only, stdin prompt, --skip-trust, shell=False)."""

from __future__ import annotations

import json
from pathlib import Path

from backend.orchestrator.adapters.base import BaseCLIAdapter
from backend.scripts.register_stack import resolve_executable


class GeminiCLIAdapter(BaseCLIAdapter):
    provider_name = "gemini"

    def resolve_binary(self) -> str | None:
        return resolve_executable("gemini")

    def check_auth(self, executable: str) -> tuple[bool, str]:
        gemini_dir = self.home_dir / ".gemini"
        settings_path = gemini_dir / "settings.json"
        oauth_creds = gemini_dir / "oauth_creds.json"
        accounts = gemini_dir / "google_accounts.json"

        selected_type = ""
        if settings_path.exists():
            try:
                settings = json.loads(settings_path.read_text(encoding="utf-8-sig"))
                selected_type = (
                    (settings.get("security") or {})
                    .get("auth", {})
                    .get("selectedType", "")
                )
            except Exception:
                selected_type = ""

        if selected_type == "gemini-api-key":
            return (
                False,
                "settings.json está fixado em 'gemini-api-key'. Troque para 'oauth-personal' via 'Revalidar & Propagar' para usar sua assinatura sem custo de API.",
            )

        has_oauth = oauth_creds.exists() and oauth_creds.stat().st_size > 20
        has_active_account = False
        if accounts.exists():
            try:
                acc_data = json.loads(accounts.read_text(encoding="utf-8-sig"))
                has_active_account = bool(acc_data.get("active"))
            except Exception:
                has_active_account = False

        if has_oauth or has_active_account:
            return True, "Autenticado via Google OAuth (assinatura consumer)."
        return False, "Aguardando login Google OAuth: execute `gemini` e selecione 'Login with Google'."

    def build_command(
        self,
        *,
        executable: str,
        stage: str,
        model: str,
        project_dir: Path,
    ) -> list[str]:
        # Verified via `gemini --help`:
        # -p appends to stdin input; --skip-trust enables MCP servers in non-interactive runs.
        approval = "plan" if stage in {"plan", "cross_review"} else "auto_edit"
        cmd = [
            executable,
            "-p",
            "Siga rigorosamente as instruções recebidas via stdin.",
            "-o",
            "json",
            "--approval-mode",
            approval,
            "--skip-trust",
        ]
        if model:
            cmd.extend(["-m", model])
        return cmd

    def parse_output(self, stdout: str, stderr: str) -> str:
        raw = stdout.strip()
        if not raw:
            return stderr.strip()
        try:
            data = json.loads(raw)
            if isinstance(data, dict):
                return str(data.get("response") or data.get("text") or data.get("result") or raw)
        except Exception:
            pass
        return raw
