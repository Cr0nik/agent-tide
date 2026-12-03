"""Base CLI adapter: strict env sanitization (zero paid API keys), Windows resolution,
profile/effort support, rate-limit detection, stdout compression, and economy preflight."""

from __future__ import annotations

import json
import os
import re
import subprocess
import threading
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from backend.paths import get_db_path, get_user_home
from backend.scripts.register_stack import inspect_provider_economy

_ORIG_SUBPROCESS_RUN = subprocess.run


def _terminate_process_tree(proc: subprocess.Popen[str]) -> None:
    """Force-terminate a CLI subprocess and all child processes (Windows & POSIX)."""
    if proc.poll() is not None:
        return
    if os.name == "nt":
        try:
            _ORIG_SUBPROCESS_RUN(
                ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                capture_output=True,
                timeout=5,
                check=False,
            )
        except Exception:
            pass
    else:
        try:
            proc.terminate()
            proc.wait(timeout=1.5)
        except Exception:
            pass
    if proc.poll() is None:
        try:
            proc.kill()
        except Exception:
            pass

EXPLICIT_FORBIDDEN_ENV_KEYS = {
    "ANTHROPIC_API_KEY",
    "OPENAI_API_KEY",
    "GEMINI_API_KEY",
    "GOOGLE_API_KEY",
    "CODEX_API_KEY",
    "CLAUDE_API_KEY",
    "ANTHROPIC_AUTH_TOKEN",
    "OPENAI_API_BASE",
}

RATE_LIMIT_PATTERNS = [
    re.compile(
        r"(?:http[/\s]*[\d.]*\s*429\b|\b(?:status|error)(?:\s*code)?\s*[:=]?\s*429\b"
        r"|\bcode\s*[:=]?\s*429\b|\"(?:status|code|statusCode|httpStatus)\"\s*:\s*429\b"
        r"|\b429\s+(?:too\s+many|rate|quota|resource|error))",
        re.IGNORECASE,
    ),
    re.compile(r"rate[\s_-]*limit", re.IGNORECASE),
    re.compile(r"usage[\s_-]*limit", re.IGNORECASE),
    re.compile(r"quota[\s_-]*exceeded", re.IGNORECASE),
    re.compile(r"too many requests", re.IGNORECASE),
    re.compile(r"resource[\s_-]*exhausted", re.IGNORECASE),
    re.compile(r"(?:weekly|session|5[\s-]*hour|five[\s-]*hour)[\s_-]*(?:usage[\s_-]*)?(?:limit|quota|cap)", re.IGNORECASE),
    re.compile(r"limit reached.*try again", re.IGNORECASE),
    re.compile(r"overloaded_error", re.IGNORECASE),
    re.compile(r"you(?:['’]ve| have) (?:hit|reached) your (?:rate |usage )?limit", re.IGNORECASE),
]


def build_sanitized_env(
    base_env: dict[str, str] | None = None,
    *,
    run_id: str = "",
    db_path: Path | str | None = None,
) -> dict[str, str]:
    """Return a subprocess environment with EVERY `*_API_KEY` and paid-API env var stripped."""
    source = dict(os.environ if base_env is None else base_env)
    sanitized: dict[str, str] = {}
    for k, v in source.items():
        upper = k.upper()
        if upper in EXPLICIT_FORBIDDEN_ENV_KEYS or upper.endswith("_API_KEY"):
            continue
        sanitized[k] = v

    sanitized["PYTHONIOENCODING"] = "utf-8"
    if run_id:
        sanitized["AGENT_TIDE_RUN_ID"] = run_id
    if db_path is not None:
        sanitized["AGENT_TIDE_DB"] = str(db_path)
    else:
        sanitized["AGENT_TIDE_DB"] = str(get_db_path())
    return sanitized


def _extract_json_error_text(event: dict[str, Any], record: dict[str, Any], raw_line: str) -> str:
    """Extract a readable error message from a CLI JSON event without truncating reset hints."""
    candidates: list[Any] = [
        record.get("error"),
        event.get("error"),
        record.get("message"),
        event.get("message"),
    ]
    if record.get("is_error") or event.get("is_error"):
        candidates.append(record.get("result"))
        candidates.append(event.get("result"))
    for cand in candidates:
        if isinstance(cand, str) and cand.strip():
            return " ".join(cand.split())
        if isinstance(cand, dict):
            msg = cand.get("message") or cand.get("detail") or cand.get("error")
            if isinstance(msg, str) and msg.strip():
                return " ".join(msg.split())
    return raw_line


def detect_rate_limit(stdout: str, stderr: str, exit_code: int) -> tuple[bool, str]:
    """Detect subscription quota/rate-limit signals from CLI output."""
    json_errors: list[str] = []
    found_json = False
    has_terminal_error = False
    has_terminal_success = False
    codex_turn_completed = False
    codex_has_message = False

    for line in stdout.splitlines():
        if not line.lstrip().startswith("{"):
            continue
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if not isinstance(event, dict):
            continue
        found_json = True
        etype = str(event.get("type") or "")
        eevt = str(event.get("event") or "")
        result = event.get("result")
        record = result if isinstance(result, dict) else event
        status = str(record.get("status") or "")

        is_terminal_err = bool(
            record.get("error")
            or record.get("is_error")
            or status in ("ERROR", "FAILED", "RATE_LIMITED")
            or etype == "turn.failed"
            or eevt == "error"
        )
        if is_terminal_err:
            has_terminal_error = True
            json_errors.append(_extract_json_error_text(event, record, line))
            continue
        if etype == "error":
            # Codex emits `type: error` both for recoverable reconnects and fatal errors.
            json_errors.append(_extract_json_error_text(event, record, line))
            continue

        if status == "SUCCESS":
            has_terminal_success = True
        elif etype == "result" and not event.get("is_error") and isinstance(result, str) and result.strip():
            has_terminal_success = True
        elif etype == "turn.completed":
            codex_turn_completed = True
        elif etype == "item.completed":
            item = event.get("item")
            if isinstance(item, dict) and item.get("type") == "agent_message" and str(item.get("text") or "").strip():
                codex_has_message = True

    if codex_turn_completed and codex_has_message:
        has_terminal_success = True

    # If the CLI exited 0 with a verified successful JSON turn and no terminal JSON error,
    # ignore recoverable mid-turn retry warnings or noisy tool stderr.
    if exit_code == 0 and has_terminal_success and not has_terminal_error:
        return False, ""

    candidates = list(json_errors)
    if stderr and stderr.strip():
        candidates.append(stderr)
    if exit_code and not found_json and stdout and stdout.strip():
        candidates.append(stdout)

    for entry in candidates:
        for pattern in RATE_LIMIT_PATTERNS:
            m = pattern.search(entry)
            if m:
                if "\n" not in entry and len(entry) <= 360:
                    return True, " ".join(entry.split())
                snippet = entry[max(0, m.start() - 60) : min(len(entry), m.end() + 260)]
                return True, " ".join(snippet.split())
    if exit_code == 429:
        return True, "Exit code 429"
    return False, ""


ANSI_ESCAPE_RE = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]")
OPENAI_PUA_BLOCK_RE = re.compile(r"([ \t]*)\ue200([^\ue201]*)\ue201([ \t]*)")
OPENAI_BRACKET_CITE_RE = re.compile(r"([ \t]*)【\d+(?::\d+)?†[^】]+】([ \t]*)")
OPENAI_PUA_STRAY_RE = re.compile(r"[\ue200-\ue20f]+")


def sanitize_assistant_output(text: str) -> str:
    """Strip CLI ANSI escapes and OpenAI/Codex internal PUA citation/entity markers."""
    if not text:
        return text

    cleaned = ANSI_ESCAPE_RE.sub("", text)
    had_marker = bool(OPENAI_PUA_BLOCK_RE.search(cleaned) or OPENAI_BRACKET_CITE_RE.search(cleaned) or OPENAI_PUA_STRAY_RE.search(cleaned))
    if not had_marker:
        return cleaned

    def _replace_pua(match: re.Match[str]) -> str:
        lead, body, trail = match.group(1), match.group(2), match.group(3)
        if body.startswith("entity\ue202"):
            payload = body[len("entity\ue202") :]
            display = ""
            if payload.startswith("["):
                try:
                    parsed = json.loads(payload)
                    if isinstance(parsed, list) and len(parsed) >= 2 and isinstance(parsed[1], str):
                        display = parsed[1]
                except Exception:
                    display = ""
            if not display:
                parts = [p.strip() for p in payload.split("\ue202") if p.strip()]
                display = parts[1] if len(parts) >= 2 else (parts[0] if parts else "")
            return f"{lead}{display}{trail}"
        # Metadata/citation blocks (cite, filecite, navlist, weather, image_group, etc.)
        return " " if (lead and trail) else ""

    def _replace_bracket_cite(match: re.Match[str]) -> str:
        lead, trail = match.group(1), match.group(2)
        return " " if (lead and trail) else ""

    cleaned = OPENAI_PUA_BLOCK_RE.sub(_replace_pua, cleaned)
    cleaned = OPENAI_BRACKET_CITE_RE.sub(_replace_bracket_cite, cleaned)
    cleaned = OPENAI_PUA_STRAY_RE.sub("", cleaned)
    cleaned = re.sub(r"[ \t]+(?=[.,;:!?](?:\s|$))", "", cleaned)
    cleaned = re.sub(r"[ \t]+(?=\r?\n|$)", "", cleaned)
    return cleaned


def compress_stdout(text: str, max_chars: int = 8000) -> str:
    """Smart head+tail stdout compression when native RTK hook is absent or output is large."""
    if not text or len(text) <= max_chars:
        return text
    head_len = int(max_chars * 0.55)
    tail_len = int(max_chars * 0.40)
    omitted = len(text) - head_len - tail_len
    return (
        f"{text[:head_len]}\n\n"
        f"... [{omitted} caracteres comprimidos pelo filtro de economia do Agent Tide] ...\n\n"
        f"{text[-tail_len:]}"
    )


@dataclass
class PreflightResult:
    provider: str
    display_name: str
    subscription_label: str
    installed: bool
    authenticated: bool
    status: str  # ready | needs_login | not_installed
    reason: str
    executable: str | None
    install_command: str
    login_command: str
    login_notes: str
    economy: dict[str, str] = field(default_factory=dict)
    models: dict[str, str] = field(default_factory=dict)
    efforts: dict[str, str] = field(default_factory=dict)
    profiles: dict[str, Any] = field(default_factory=dict)
    available_models: list[dict[str, Any]] = field(default_factory=list)
    supported_efforts: list[str] = field(default_factory=list)
    extra: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "provider": self.provider,
            "display_name": self.display_name,
            "subscription_label": self.subscription_label,
            "installed": self.installed,
            "authenticated": self.authenticated,
            "status": self.status,
            "reason": self.reason,
            "executable": self.executable,
            "install_command": self.install_command,
            "login_command": self.login_command,
            "login_notes": self.login_notes,
            "economy": self.economy,
            "models": self.models,
            "efforts": self.efforts,
            "profiles": self.profiles,
            "available_models": self.available_models,
            "supported_efforts": self.supported_efforts,
            "extra": self.extra,
        }


@dataclass
class AdapterResult:
    ok: bool
    provider: str
    model: str
    effort: str = ""
    output_text: str = ""
    raw_stdout: str = ""
    raw_stderr: str = ""
    exit_code: int = 0
    rate_limited: bool = False
    rate_limit_reason: str = ""
    error_summary: str = ""
    premise_flaw: dict[str, Any] | None = None
    decisions: list[dict[str, str]] = field(default_factory=list)
    critiques: list[dict[str, str]] = field(default_factory=list)
    files_changed: list[str] = field(default_factory=list)
    dirty_partial_file: str | None = None
    usage: dict[str, int] = field(default_factory=dict)
    session_id: str = ""
    denied_actions: list[str] = field(default_factory=list)
    service_tier: str = ""
    cancelled: bool = False
    timed_out: bool = False


class BaseCLIAdapter(ABC):
    provider_name: str = ""

    def __init__(self, config: dict[str, Any], home_dir: Path | None = None) -> None:
        self.config = config
        self.home_dir = Path(home_dir) if home_dir else get_user_home()
        self._model_catalog: dict[str, dict[str, Any]] = {}

    def _discover_models(self, executable: str) -> dict[str, dict[str, Any]]:
        return {}

    def _configured_models(self, executable: str | None) -> dict[str, dict[str, Any]]:
        return {option["id"]: option for option in self.config.get("available_models", [])}

    def resolve_model_choice(self, model: str, effort: str) -> tuple[str, str]:
        option = self._model_catalog.get(model)
        if option is None or "supported_efforts" not in option:
            return model, effort
        levels = option["supported_efforts"]
        variants = option.get("effort_models", {})
        if effort not in levels:
            default = option.get("default_effort")
            fallback = default if default in levels else next(iter(levels), "")
            effort = next((level for level, variant in variants.items() if variant == model), fallback)
        return variants.get(effort, model), effort

    def resolve_chat_default_model(self, model: str, effort: str) -> tuple[str, str] | None:
        catalog = self._model_catalog or self._configured_models(None)
        option = catalog.get(model)
        if option is None:
            return None
        return self.resolve_model_choice(model, effort or option.get("default_effort", ""))

    def get_model(self, tier: str) -> str:
        models = self.config.get("models") or {}
        return str(models.get(tier) or models.get("executor_standard") or "")

    def get_effort(self, tier: str) -> str:
        efforts = self.config.get("efforts") or {}
        return str(efforts.get(tier) or "")

    def resolve_profile(self, mode: str, role: str) -> tuple[str, str]:
        """Resolve `(model, effort)` for a given execution mode (`eco`|`standard`|`power`)
        and role (`planner`|`executor`|`escalation`), validating against live discovered models."""
        profiles = self.config.get("profiles") or {}
        profile = profiles.get(mode) or profiles.get("standard") or {}
        spec = profile.get(role)
        if isinstance(spec, dict) and spec.get("model"):
            model, effort = str(spec["model"]), str(spec.get("effort") or "")
        else:
            tier_map = {
                ("eco", "planner"): "planner",
                ("eco", "executor"): "executor_eco",
                ("standard", "planner"): "planner",
                ("standard", "executor"): "executor_standard",
                ("power", "planner"): "planner",
                ("power", "executor"): "executor_power",
            }
            tier = "escalation" if role == "escalation" else tier_map.get((mode, role), "executor_standard")
            model, effort = self.get_model(tier), self.get_effort(tier)

        if self._model_catalog and model not in self._model_catalog:
            fallback_opt = next(iter(self._model_catalog.values()))
            return self.resolve_model_choice(str(fallback_opt["id"]), effort)
        return self.resolve_model_choice(model, effort)

    @abstractmethod
    def resolve_binary(self) -> str | None:
        """Resolve the CLI executable safely without shell=True."""

    @abstractmethod
    def check_auth(self, executable: str) -> tuple[bool, str]:
        """Verify subscription OAuth authentication (never API keys)."""

    @abstractmethod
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
        """Build argument list for subprocess.run(..., shell=False)."""

    def uses_stdin_prompt(self, executable: str) -> bool:
        return True

    def parse_output(self, stdout: str, stderr: str) -> str:
        return stdout.strip() or stderr.strip()

    def extract_denied_actions(self, stdout: str) -> list[str]:
        return []

    def extract_progress_event(self, line: str) -> str:
        """Optional hook turning a streaming stdout line into a short live progress update."""
        return ""

    def extract_session_id(self, stdout: str) -> str:
        import json as _json

        raw = (stdout or "").strip()
        for line in (raw, *reversed(raw.splitlines())):
            s = line.strip()
            if not s.startswith("{"):
                continue
            try:
                data = _json.loads(s)
            except Exception:
                continue
            if isinstance(data, dict):
                sid = data.get("conversation_id") or data.get("session_id") or ""
                if sid:
                    return str(sid)
        return ""

    def extract_usage(self, stdout: str) -> dict[str, int]:
        """Read token counts from the CLI's JSON output."""
        raw = (stdout or "").strip()
        if not raw:
            return {}
        for line in (raw, *reversed(raw.splitlines())):
            s = line.strip()
            if not s.startswith("{"):
                continue
            try:
                data = json.loads(s)
            except ValueError:
                continue
            if not isinstance(data, dict):
                continue
            tokens = data.get("usage")
            if isinstance(tokens, dict):
                counts = {key: value for key, value in tokens.items() if type(value) is int and value >= 0}
                inp = counts.get("input_tokens", counts.get("prompt_tokens", 0))
                out = counts.get("output_tokens", counts.get("completion_tokens", 0))
                cache = counts.get("cache_read_tokens", counts.get("cached_input_tokens", 0))
                if self.provider_name == "claude":
                    cache = counts.get("cache_read_input_tokens", cache)
                    # Claude reports uncached input, cache reads, and cache writes separately.
                    inp += cache + counts.get("cache_creation_input_tokens", 0)
                elif (
                    self.provider_name == "gemini"
                    and "cache_read_tokens" in counts
                    and "total_tokens" not in counts
                ):
                    # Antigravity CLI (`agy`) reports uncached input and cache reads separately.
                    inp += cache + counts.get("cache_write_tokens", counts.get("cache_creation_tokens", 0))
                total = counts.get("total_tokens", inp + out)
                if total > 0:
                    return {
                        "input_tokens": inp,
                        "output_tokens": out,
                        "cache_read_tokens": cache,
                        "total_tokens": total,
                    }
        return {}

    def economy_checklist(self) -> dict[str, str]:
        return inspect_provider_economy(self.provider_name, home_dir=self.home_dir)

    def preflight(self) -> PreflightResult:
        exe = self.resolve_binary()
        economy = self.economy_checklist()
        authed, reason = self.check_auth(exe) if exe else (False, "CLI não instalado no PATH.")
        catalog = self._discover_models(exe) if exe and authed else {}
        catalog = catalog or self._configured_models(exe)
        self._model_catalog = {
            model: option
            for option in catalog.values()
            for model in (option["id"], *option.get("effort_models", {}).values())
        }
        base_kwargs = dict(
            provider=self.provider_name,
            display_name=self.config.get("display_name", self.provider_name),
            subscription_label=self.config.get("subscription_label", ""),
            executable=exe,
            install_command=self.config.get("install_command", ""),
            login_command=self.config.get("login_command", ""),
            login_notes=self.config.get("login_notes", ""),
            economy=economy,
            models=self.config.get("models", {}),
            efforts=self.config.get("efforts", {}),
            profiles=self.config.get("profiles", {}),
            available_models=list(catalog.values()),
            supported_efforts=self.config.get("supported_efforts", ["low", "medium", "high", "xhigh"]),
        )
        if not exe:
            return PreflightResult(
                installed=False,
                authenticated=False,
                status="not_installed",
                reason=reason,
                **base_kwargs,
            )

        return PreflightResult(
            installed=True,
            authenticated=authed,
            status="ready" if authed else "needs_login",
            reason=reason,
            **base_kwargs,
        )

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
        exe = self.resolve_binary()
        model = model_override or self.get_model(model_tier)
        effort = self.get_effort(model_tier) if effort_override is None else effort_override
        model, effort = self.resolve_model_choice(model, effort)
        if not exe:
            return AdapterResult(
                ok=False,
                provider=self.provider_name,
                model=model,
                effort=effort,
                exit_code=127,
                error_summary=f"CLI '{self.provider_name}' não instalado.",
            )

        if cancel_event is not None and cancel_event.is_set():
            return AdapterResult(
                ok=False,
                provider=self.provider_name,
                model=model,
                effort=effort,
                exit_code=130,
                cancelled=True,
                error_summary="Execução interrompida pelo usuário.",
            )

        cmd = self.build_command(
            executable=exe,
            stage=stage,
            model=model,
            project_dir=project_dir,
            effort=effort,
            prompt=prompt,
            session_id=session_id,
            lightweight_chat=lightweight_chat,
            allow_web_search=allow_web_search,
            allow_browser=allow_browser,
            permission_mode=permission_mode,
            service_tier=service_tier,
            extra_dirs=extra_dirs,
            image_paths=image_paths,
        )
        env = build_sanitized_env(run_id=run_id, db_path=db_path)
        stdin_payload = prompt if self.uses_stdin_prompt(exe) else None
        eff_timeout = timeout if (timeout is not None and timeout > 0) else None
        eff_inactivity = inactivity_timeout if (inactivity_timeout is not None and inactivity_timeout > 0) else None

        if subprocess.run is not _ORIG_SUBPROCESS_RUN:
            try:
                proc_res = subprocess.run(
                    cmd,
                    input=stdin_payload,
                    cwd=str(project_dir),
                    env=env,
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=eff_timeout,
                    shell=False,
                )
            except subprocess.TimeoutExpired as exc:
                return AdapterResult(
                    ok=False,
                    provider=self.provider_name,
                    model=model,
                    effort=effort,
                    exit_code=124,
                    service_tier=service_tier,
                    timed_out=True,
                    error_summary=f"Timeout após {eff_timeout}s executando {self.provider_name}.",
                    raw_stderr=str(exc),
                )
            except OSError as exc:
                return AdapterResult(
                    ok=False,
                    provider=self.provider_name,
                    model=model,
                    effort=effort,
                    exit_code=1,
                    error_summary=f"Erro ao iniciar subprocesso {self.provider_name}: {exc}",
                )
            raw_out = proc_res.stdout or ""
            raw_err = proc_res.stderr or ""
            returncode = proc_res.returncode
        else:
            try:
                proc = subprocess.Popen(
                    cmd,
                    stdin=subprocess.PIPE if stdin_payload is not None else subprocess.DEVNULL,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    cwd=str(project_dir),
                    env=env,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    shell=False,
                )
            except OSError as exc:
                return AdapterResult(
                    ok=False,
                    provider=self.provider_name,
                    model=model,
                    effort=effort,
                    exit_code=1,
                    error_summary=f"Erro ao iniciar subprocesso {self.provider_name}: {exc}",
                )

            stdout_chunks: list[str] = []
            stderr_chunks: list[str] = []
            started_at = time.monotonic()
            last_activity = [started_at]

            def _write_stdin() -> None:
                if proc.stdin is None:
                    return
                try:
                    if stdin_payload is not None:
                        proc.stdin.write(stdin_payload)
                        proc.stdin.flush()
                except Exception:
                    pass
                finally:
                    try:
                        proc.stdin.close()
                    except Exception:
                        pass

            def _drain(stream: Any, target: list[str], notify: bool) -> None:
                if stream is None:
                    return
                try:
                    for line in iter(stream.readline, ""):
                        target.append(line)
                        last_activity[0] = time.monotonic()
                        if notify and on_stdout_line is not None:
                            try:
                                on_stdout_line(line)
                            except Exception:
                                pass
                except Exception:
                    pass
                finally:
                    try:
                        stream.close()
                    except Exception:
                        pass

            writers: list[threading.Thread] = []
            if stdin_payload is not None:
                wt = threading.Thread(target=_write_stdin, daemon=True)
                wt.start()
                writers.append(wt)
            out_t = threading.Thread(target=_drain, args=(proc.stdout, stdout_chunks, True), daemon=True)
            err_t = threading.Thread(target=_drain, args=(proc.stderr, stderr_chunks, False), daemon=True)
            out_t.start()
            err_t.start()

            was_cancelled = False
            timeout_reason = ""

            while True:
                if proc.poll() is not None:
                    break
                if cancel_event is not None and cancel_event.is_set():
                    was_cancelled = True
                    _terminate_process_tree(proc)
                    break
                now = time.monotonic()
                if eff_timeout is not None and (now - started_at) >= eff_timeout:
                    timeout_reason = f"Timeout após {eff_timeout}s executando {self.provider_name}."
                    _terminate_process_tree(proc)
                    break
                if eff_inactivity is not None and (now - last_activity[0]) >= eff_inactivity:
                    timeout_reason = f"Sem atividade por {eff_inactivity}s executando {self.provider_name}."
                    _terminate_process_tree(proc)
                    break
                time.sleep(0.15)

            for t in (*writers, out_t, err_t):
                t.join(timeout=2.0)

            raw_out = "".join(stdout_chunks)
            raw_err = "".join(stderr_chunks)
            returncode = proc.returncode if proc.returncode is not None else -1

            if was_cancelled:
                partial_parsed = sanitize_assistant_output(self.parse_output(raw_out, raw_err))
                return AdapterResult(
                    ok=False,
                    provider=self.provider_name,
                    model=model,
                    effort=effort,
                    output_text=compress_stdout(partial_parsed),
                    raw_stdout=compress_stdout(raw_out),
                    raw_stderr=compress_stdout(raw_err),
                    exit_code=130,
                    service_tier=service_tier,
                    cancelled=True,
                    error_summary="Execução interrompida pelo usuário.",
                    usage=self.extract_usage(raw_out),
                    session_id=self.extract_session_id(raw_out),
                )

            if timeout_reason:
                partial_parsed = sanitize_assistant_output(self.parse_output(raw_out, raw_err))
                return AdapterResult(
                    ok=False,
                    provider=self.provider_name,
                    model=model,
                    effort=effort,
                    output_text=compress_stdout(partial_parsed),
                    raw_stdout=compress_stdout(raw_out),
                    raw_stderr=compress_stdout(raw_err),
                    exit_code=124,
                    service_tier=service_tier,
                    timed_out=True,
                    error_summary=timeout_reason,
                    usage=self.extract_usage(raw_out),
                    session_id=self.extract_session_id(raw_out),
                )

        rate_limited, rl_reason = detect_rate_limit(raw_out, raw_err, returncode)
        parsed = sanitize_assistant_output(self.parse_output(raw_out, raw_err))

        if rate_limited:
            return AdapterResult(
                ok=False,
                provider=self.provider_name,
                model=model,
                effort=effort,
                output_text=compress_stdout(parsed),
                raw_stdout=compress_stdout(raw_out),
                raw_stderr=compress_stdout(raw_err),
                exit_code=returncode,
                service_tier=service_tier,
                rate_limited=True,
                rate_limit_reason=rl_reason,
                error_summary=f"Rate limit / cota atingida: {rl_reason}",
                usage=self.extract_usage(raw_out),
            )

        ok = returncode == 0
        return AdapterResult(
            ok=ok,
            provider=self.provider_name,
            model=model,
            effort=effort,
            output_text=parsed,
            raw_stdout=compress_stdout(raw_out),
            raw_stderr=compress_stdout(raw_err),
            exit_code=returncode,
            service_tier=service_tier,
            error_summary="" if ok else (raw_err.strip() or parsed[:400] or f"Exit code {returncode}"),
            usage=self.extract_usage(raw_out),
            session_id=self.extract_session_id(raw_out),
            denied_actions=self.extract_denied_actions(raw_out) if not parsed.strip() else [],
        )
