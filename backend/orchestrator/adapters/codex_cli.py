"""Codex official CLI adapter (ChatGPT subscription OAuth only, -m + model_reasoning_effort, stdin prompt)."""

from __future__ import annotations

import json
import re
import subprocess
import time
from pathlib import Path
from typing import Any

from backend.orchestrator.adapters.base import (
    AdapterResult,
    BaseCLIAdapter,
    PreflightResult,
    build_sanitized_env,
    compress_stdout,
)
from backend.orchestrator.adapters.codex_rpc import codex_rpc
from backend.paths import get_user_home
from backend.scripts.register_stack import (
    check_codex_hooks_support,
    resolve_codex_executable,
)


class CodexCLIAdapter(BaseCLIAdapter):
    provider_name = "codex"

    def __init__(self, config: dict[str, Any], home_dir: Path | None = None) -> None:
        super().__init__(config, home_dir)
        self._model_catalog: dict[str, dict[str, Any]] = {}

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

    def preflight(self) -> PreflightResult:
        result = super().preflight()
        catalog = {}
        if result.executable and result.authenticated:
            catalog = self._discover_models(result.executable)
        self._model_catalog = catalog
        if catalog:
            result.available_models = list(catalog.values())
        return result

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

    def resolve_chat_options(self, model: str, effort: str, service_tier: str) -> tuple[str, str]:
        option = self._model_catalog.get(model)
        if option is None:
            return effort, ""
        if effort not in option["supported_efforts"]:
            effort = option["default_effort"]
        tiers = {tier["id"] for tier in option["service_tiers"]}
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
        if re.fullmatch(r"[a-zA-Z0-9_-]+", effort):
            cmd.extend(["-c", f'model_reasoning_effort="{effort}"'])
        if re.fullmatch(r"[a-zA-Z0-9_-]+", service_tier):
            cmd.extend(["-c", f'service_tier="{service_tier}"'])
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
