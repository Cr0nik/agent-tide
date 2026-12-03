"""Gemini / Antigravity official CLI adapter (Google OAuth only, Neon XHigh + Hydrogen High, shell=False).

Prefers Antigravity CLI (`agy.exe`, which natively supports Gemini 4 Neon / Hydrogen + `--effort`)
and cleanly falls back to `@google/gemini-cli` (`gemini.cmd`) when `agy` is absent.
"""

from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path
from typing import Any

from backend.orchestrator.adapters.base import BaseCLIAdapter, build_sanitized_env
from backend.scripts.register_stack import (
    resolve_agy_executable,
    resolve_executable,
    resolve_npm_tool_executable,
)

AGY_EFFORTS = ("low", "medium", "high", "xhigh", "max")


def _group_models(entries: list[tuple[str, str]]) -> dict[str, dict[str, Any]]:
    families: dict[str, dict[str, Any]] = {}
    for model, label in entries:
        family, _, effort = model.rpartition("-")
        is_variant = effort in AGY_EFFORTS
        name = re.sub(r"\s*\((?:Low|Medium|High|XHigh|Max)\)$", "", label, flags=re.I) if is_variant else label
        option = families.setdefault(
            family if is_variant else model,
            {"id": model, "label": name, "effort_models": {}},
        )
        if is_variant:
            option["effort_models"][effort] = model

    catalog = {}
    for option in families.values():
        variants = option["effort_models"]
        levels = [effort for effort in AGY_EFFORTS if effort in variants]
        option["supported_efforts"] = levels
        if levels:
            default = "medium" if "medium" in variants else levels[0]
            option.update(id=variants[default], default_effort=default)
        catalog[option["id"]] = option
    return catalog


class GeminiCLIAdapter(BaseCLIAdapter):
    provider_name = "gemini"

    def resolve_agy_binary(self) -> str | None:
        return resolve_agy_executable(self.home_dir)

    def resolve_binary(self) -> str | None:
        return (
            self.resolve_agy_binary()
            or resolve_executable("gemini")
            or resolve_npm_tool_executable("gemini", home_dir=self.home_dir)
        )

    @staticmethod
    def _is_agy_binary(executable: str) -> bool:
        return Path(executable).stem.lower() == "agy"

    def _discover_models(self, executable: str) -> dict[str, dict[str, Any]]:
        if not self._is_agy_binary(executable):
            return {}
        try:
            proc = subprocess.run(
                [executable, "models"], capture_output=True, text=True, encoding="utf-8",
                errors="replace", timeout=8, env=build_sanitized_env(), check=True,
            )
        except (OSError, subprocess.SubprocessError):
            return {}
        entries = []
        for line in proc.stdout.splitlines():
            model, _, label = line.partition("\t")
            if model.strip() and label.strip():
                entries.append((model.strip(), label.strip()))
        return _group_models(entries)

    def _configured_models(self, executable: str | None) -> dict[str, dict[str, Any]]:
        entries = super()._configured_models(executable)
        if executable and not self._is_agy_binary(executable):
            fallback = set(self.config.get("fallback_models", {}).values())
            entries = {model: option for model, option in entries.items() if model in fallback}
        return _group_models([(model, option["label"]) for model, option in entries.items()])

    def uses_stdin_prompt(self, executable: str) -> bool:
        # `agy.exe` is a native Go binary where `--print=<prompt>` carries the prompt directly
        # (no 8191-char cmd.exe limit), whereas `gemini.cmd` is a Windows batch shim using stdin.
        return not self._is_agy_binary(executable)

    def check_auth(self, executable: str) -> tuple[bool, str]:
        gemini_dir = self.home_dir / ".gemini"
        settings_path = gemini_dir / "settings.json"
        oauth_creds = gemini_dir / "oauth_creds.json"
        accounts = gemini_dir / "google_accounts.json"

        is_agy = self._is_agy_binary(executable)
        if is_agy:
            ag_state = gemini_dir / "antigravity" / "antigravity_state.pbtxt"
            if ag_state.exists() or oauth_creds.exists() or accounts.exists():
                return (
                    True,
                    "Autenticado via Google OAuth (Antigravity CLI · Neon XHigh / Hydrogen High).",
                )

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

    def _map_model_for_binary(self, executable: str, model: str) -> str:
        if self._is_agy_binary(executable):
            return model
        # Fallback cleanly if running `@google/gemini-cli` without `agy.exe`
        if any(tag in model.lower() for tag in ("neon", "hydrogen", "3.8-flash", "carbon", "argon")):
            fb = self.config.get("fallback_models") or {}
            if "flash" in model.lower():
                return str(fb.get("executor_eco") or "gemini-3.5-flash")
            return str(fb.get("planner") or "gemini-3.1-pro-preview")
        return model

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
        mapped_model = self._map_model_for_binary(executable, model)
        dirs = [str(d) for d in (extra_dirs or []) if d]
        perm = (permission_mode or "").strip().lower()

        if self._is_agy_binary(executable):
            # Verified via `agy.exe --help` & live tests:
            # - ONLY pass `--mode plan` during Orchestrator `plan`/`cross_review` OR `review` permission mode!
            # - NEVER pass `--disable-slash-commands`: in `agy`, it disables skill expansion,
            #   which would deactivate bundled token-economy skills during chat sessions.
            # - Permission modes (`review` | `default` | `auto` | `turbo`) map directly to verified flags:
            #   review  -> `--mode plan` (read-only; propose commands for approval)
            #   default -> `--mode accept-edits --sandbox`
            #   auto    -> `--mode auto`
            #   turbo   -> `--mode auto --dangerously-skip-permissions`
            # - Reuse `--conversation` across turns for ~70-85% prompt cache reuse.
            cmd = [
                executable,
                "--output-format",
                "stream-json" if stage in {"execute", "chat", "plan"} else "json",
            ]
            if stage in {"plan", "cross_review"}:
                cmd.extend(["--mode", "plan"])
            elif stage == "execute":
                cmd.extend(["--mode", "accept-edits"])
                if allow_browser or perm == "turbo":
                    cmd.append("--dangerously-skip-permissions")
            else:
                if perm == "review":
                    cmd.extend(["--mode", "plan"])
                elif perm == "default":
                    cmd.extend(["--mode", "accept-edits"])
                    if not allow_browser:
                        cmd.append("--sandbox")
                elif perm == "auto":
                    cmd.extend(["--mode", "auto"])
                    if allow_browser:
                        cmd.append("--dangerously-skip-permissions")
                elif perm == "turbo":
                    cmd.extend(["--mode", "auto", "--dangerously-skip-permissions"])
                elif allow_browser or allow_web_search:
                    cmd.extend(["--mode", "auto", "--dangerously-skip-permissions"])
            if session_id and stage in {"chat", "plan"}:
                cmd.extend(["--conversation", session_id])
            for d in dirs:
                cmd.extend(["--add-dir", d])
            if mapped_model:
                cmd.extend(["--model", mapped_model])
            if effort in AGY_EFFORTS:
                cmd.extend(["--effort", effort])
            safe_prompt = prompt if len(prompt) <= 24000 else prompt[:24000]
            cmd.append(f"--print={safe_prompt}")
            return cmd

        # Fallback: `@google/gemini-cli` (`gemini.cmd`) using stdin prompt
        use_sandbox = False
        if stage in {"plan", "cross_review"}:
            approval = "plan"
        elif stage == "execute":
            approval = "yolo" if (allow_browser or perm == "turbo") else "auto_edit"
        elif perm == "review":
            approval = "plan"
        elif perm == "default":
            approval = "auto_edit"
            use_sandbox = not allow_browser
        elif perm == "auto":
            approval = "yolo" if allow_browser else "auto_edit"
        elif perm == "turbo":
            approval = "yolo"
        else:
            approval = "yolo" if (allow_browser or allow_web_search) else "default"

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
        if use_sandbox:
            cmd.append("--sandbox")
        for d in dirs:
            cmd.extend(["--include-directories", d])
        if mapped_model:
            cmd.extend(["-m", mapped_model])
        return cmd

    @staticmethod
    def _print_result(stdout: str) -> dict[str, Any] | None:
        raw = stdout.strip()
        streaming = False
        for candidate in (raw, *reversed(raw.splitlines())):
            candidate = candidate.strip()
            if not candidate.startswith("{"):
                continue
            try:
                data = json.loads(candidate)
            except ValueError:
                continue
            if not isinstance(data, dict):
                continue
            event = data.get("event")
            if event == "result" and isinstance(data.get("result"), dict):
                return data["result"]
            if event in ("init", "step_update"):
                streaming = True
            elif not event and any(key in data for key in ("response", "text", "result")):
                return data
        # Progress events alone are never a checkpoint report.
        return {} if streaming else None

    def parse_output(self, stdout: str, stderr: str) -> str:
        result = self._print_result(stdout)
        if result is None:
            return stdout.strip() or stderr.strip()
        answer = str(result.get("response") or result.get("text") or result.get("result") or "")
        if answer.strip() or result.get("status") not in (None, "SUCCESS") or result.get("error"):
            return answer
        chunks = []
        for line in stdout.splitlines():
            try:
                event = json.loads(line)
            except ValueError:
                continue
            if not isinstance(event, dict):
                continue
            if event.get("event") == "result" and isinstance(event.get("result"), dict):
                return "".join(chunks)
            if event.get("event") != "step_update":
                continue
            step = event.get("step_update")
            if isinstance(step, dict) and step.get("step_type") == "agent_response":
                delta = step.get("text_delta")
                if isinstance(delta, str):
                    chunks.append(delta)
        return ""

    def extract_usage(self, stdout: str) -> dict[str, int]:
        result = self._print_result(stdout)
        usage = super().extract_usage(json.dumps(result) if result is not None else stdout)
        if result is None or usage:
            return usage

        # The Gemini CLI fallback reports usage per model under stats.models.
        stats = result.get("stats")
        models = stats.get("models") if isinstance(stats, dict) else None
        if not isinstance(models, dict):
            return {}
        fields = {"input_tokens": "prompt", "output_tokens": "candidates", "cache_read_tokens": "cached", "total_tokens": "total"}
        counts = dict.fromkeys(fields, 0)
        for model in models.values():
            tokens = model.get("tokens") if isinstance(model, dict) else None
            if not isinstance(tokens, dict):
                continue
            for name, key in fields.items():
                value = tokens.get(key)
                if type(value) is int and value >= 0:
                    counts[name] += value
        return counts if counts["total_tokens"] else {}

    def extract_progress_event(self, line: str) -> str:
        try:
            data = json.loads(line)
        except ValueError:
            return ""
        step = data.get("step_update") if isinstance(data, dict) else None
        if not isinstance(step, dict) or step.get("state") != "ACTIVE":
            return ""
        if step.get("step_type") == "tool" and step.get("tool_name"):
            tool_name = str(step["tool_name"])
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
                if tool_name.endswith(key):
                    return label
            return f"Executando ferramenta: {tool_name}"
        if step.get("step_type") == "agent_response":
            return "Gemini está processando a solicitação."
        return ""

    def extract_denied_actions(self, stdout: str) -> list[str]:
        result = self._print_result(stdout)
        actions = result.get("denied_actions") if result is not None else None
        if not isinstance(actions, list):
            return []
        return list(dict.fromkeys(
            item["action"] for item in actions
            if isinstance(item, dict) and isinstance(item.get("action"), str) and item["action"]
        ))
