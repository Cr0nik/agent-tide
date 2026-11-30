"""Codex official CLI adapter (ChatGPT subscription OAuth only, -m + model_reasoning_effort, stdin prompt)."""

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
        effort: str = "",
        prompt: str = "",
        session_id: str = "",
        lightweight_chat: bool = False,
        allow_web_search: bool = False,
        allow_browser: bool = False,
        permission_mode: str = "",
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
                sandbox = "workspace-write"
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
                "--ephemeral",
            ]
        )
        if stage == "chat":
            cmd.append("--skip-git-repo-check")
        for d in (extra_dirs or []):
            if d:
                cmd.extend(["--add-dir", str(d)])
        for img in (image_paths or []):
            if img:
                cmd.extend(["-i", str(img)])
        if model:
            cmd.extend(["-m", model])
        if effort in {"low", "medium", "high", "xhigh", "max", "ultra"}:
            cmd.extend(["-c", f'model_reasoning_effort="{effort}"'])
        cmd.append("-")
        return cmd

    def parse_output(self, stdout: str, stderr: str) -> str:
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
        model_override: str = "",
        effort_override: str = "",
        session_id: str = "",
        lightweight_chat: bool = False,
        allow_web_search: bool = False,
        allow_browser: bool = False,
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
            model_override=model_override,
            effort_override=effort_override,
            session_id=session_id,
            lightweight_chat=lightweight_chat,
            allow_web_search=allow_web_search,
            allow_browser=allow_browser,
            extra_dirs=extra_dirs,
            image_paths=image_paths,
        )
        exe = self.resolve_binary()
        if not check_codex_hooks_support(exe):
            res.output_text = compress_stdout(res.output_text, max_chars=6000)
        return res
