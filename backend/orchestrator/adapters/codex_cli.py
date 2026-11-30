"""Codex official CLI adapter (ChatGPT subscription OAuth only, stdin prompt, fallback stdout truncation)."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

from backend.orchestrator.adapters.base import (
    AdapterResult,
    BaseCLIAdapter,
    build_sanitized_env,
    compress_stdout,
)
from backend.scripts.register_stack import (
    check_codex_hooks_support,
    resolve_codex_executable,
)


class CodexCLIAdapter(BaseCLIAdapter):
    provider_name = "codex"

    def resolve_binary(self) -> str | None:
        return resolve_codex_executable(self.home_dir)

    def check_auth(self, executable: str) -> tuple[bool, str]:
        try:
            proc = subprocess.run(
                [executable, "login", "status"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=10,
                env=build_sanitized_env(),
                shell=False,
            )
            combined = f"{proc.stdout}\n{proc.stderr}".strip()
            if proc.returncode == 0 and "not logged in" not in combined.lower():
                return True, f"Autenticado via assinatura ChatGPT ({combined[:80]})."
            return False, "Aguardando login OAuth: execute `codex login` (ou `codex login --device-auth`)."
        except Exception as exc:
            return False, f"Falha ao verificar auth do Codex: {exc}"

    def build_command(
        self,
        *,
        executable: str,
        stage: str,
        model: str,
        project_dir: Path,
    ) -> list[str]:
        # Verified via `codex exec --help`:
        # `codex exec -m <MODEL> --json -C <DIR> -s <SANDBOX> --ephemeral -` reads full prompt from stdin.
        sandbox = "read-only" if stage in {"plan", "cross_review"} else "workspace-write"
        cmd = [
            executable,
            "exec",
            "--json",
            "-C",
            str(project_dir),
            "-s",
            sandbox,
            "--ephemeral",
        ]
        if model:
            cmd.extend(["-m", model])
        cmd.append("-")
        return cmd

    def parse_output(self, stdout: str, stderr: str) -> str:
        # Codex `--json` emits JSONL events; extract final assistant message if present.
        last_msg = ""
        for line in stdout.splitlines():
            line = line.strip()
            if not line.startswith("{"):
                continue
            try:
                evt = json.loads(line)
                if isinstance(evt, dict):
                    item = evt.get("item") if isinstance(evt.get("item"), dict) else {}
                    text = (
                        evt.get("message")
                        or evt.get("text")
                        or item.get("text")
                        or ""
                    )
                    if text:
                        last_msg = str(text)
            except Exception:
                continue
        return last_msg or stdout.strip() or stderr.strip()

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
        timeout: int = 300,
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
        )
        # Apply intelligent stdout compression when native RTK hook is unavailable
        exe = self.resolve_binary()
        if not check_codex_hooks_support(exe):
            res.output_text = compress_stdout(res.output_text, max_chars=6000)
        return res
