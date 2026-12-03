"""Deterministic multi-agent orchestration engine with Critique Gate, Cross-Review,
Escalation after 2 identical failures, Premise-Flaw Pause, and 5h Cooldown Failover."""

from __future__ import annotations

import json
import queue
import tempfile
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable

from backend.db.store import StateStore, utc_now
from backend.mcp_handoff.tools import HandoffToolbox
from backend.orchestrator.adapters.base import BaseCLIAdapter, compress_stdout
from backend.orchestrator.adapters.claude_cli import ClaudeCLIAdapter
from backend.orchestrator.adapters.codex_cli import CodexCLIAdapter
from backend.orchestrator.adapters.gemini_cli import GeminiCLIAdapter
from backend.orchestrator.adapters.mock_cli import MockCLIAdapter
from backend.orchestrator.artifacts import collect_outputs, output_folder, output_instructions
from backend.orchestrator.cooldown import (
    COOLDOWN_RECONCILE_GRACE_SECONDS,
    COOLDOWN_RESET_BUFFER_SECONDS,
    QUOTA_EXHAUSTED_THRESHOLD_PCT,
    QUOTA_NEAR_EXHAUSTED_THRESHOLD_PCT,
    TRANSIENT_RATE_LIMIT_COOLDOWN_SECONDS,
    CooldownManager,
    is_manual_cooldown,
    is_transient_rate_limit_reason,
    parse_iso_utc,
    parse_rate_limit_reset_at,
)
from backend.orchestrator.critique_gate import CritiqueGateResult, validate_and_parse_plan
from backend.orchestrator.git_guard import GitGuard
from backend.orchestrator.models import _deep_merge, load_providers_config
from backend.orchestrator.quota_service import QuotaService
from backend.paths import get_data_dir, get_master_rules_path, get_user_home
from backend.scripts.bootstrap_economy import bootstrap_economy
from backend.scripts.register_stack import register_all_stacks
from backend.scripts.sync_rules import sync_all_rules
from backend.scripts.sync_skills import sync_all_skills


class EventBus:
    """Thread-safe publish/subscribe hub feeding FastAPI SSE streams."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._subscribers: list[queue.Queue[dict[str, Any]]] = []

    def subscribe(self) -> queue.Queue[dict[str, Any]]:
        q: queue.Queue[dict[str, Any]] = queue.Queue(maxsize=256)
        with self._lock:
            self._subscribers.append(q)
        return q

    def unsubscribe(self, q: queue.Queue[dict[str, Any]]) -> None:
        with self._lock:
            if q in self._subscribers:
                self._subscribers.remove(q)

    def publish(self, event: dict[str, Any]) -> None:
        with self._lock:
            subs = list(self._subscribers)
        for q in subs:
            try:
                q.put_nowait(event)
            except queue.Full:
                try:
                    q.get_nowait()
                    q.put_nowait(event)
                except Exception:
                    pass


class OrchestratorEngine:
    def __init__(
        self,
        store: StateStore | None = None,
        *,
        home_dir: Path | None = None,
        providers_config: dict[str, Any] | None = None,
        mock_adapter: MockCLIAdapter | None = None,
        quota_service: QuotaService | None = None,
        dry_run_step_delay_s: float = 0.0,
    ) -> None:
        self.store = store or StateStore()
        self.home_dir = Path(home_dir) if home_dir else get_user_home()
        self.config = providers_config or load_providers_config()
        self.cooldown = CooldownManager(
            self.store, cooldown_hours=int(self.config.get("cooldown_hours", 5))
        )
        self.git_guard = GitGuard()
        self.handoff = HandoffToolbox(self.store)
        self.bus = EventBus()
        self.mock_adapter = mock_adapter or MockCLIAdapter()
        self.dry_run_step_delay_s = dry_run_step_delay_s
        self.quota = quota_service or QuotaService(
            home_dir=self.home_dir,
            cache_path=self.store.db_path.parent / "quota_cache.json",
        )

        pconfigs = self.config.get("providers") or {}
        self.adapters: dict[str, BaseCLIAdapter] = {
            "gemini": GeminiCLIAdapter(pconfigs.get("gemini", {}), home_dir=self.home_dir),
            "claude": ClaudeCLIAdapter(pconfigs.get("claude", {}), home_dir=self.home_dir),
            "codex": CodexCLIAdapter(pconfigs.get("codex", {}), home_dir=self.home_dir),
        }

        self._order_file = self.store.db_path.parent / "rail_order.json"
        self._settings_file = self.store.db_path.parent / "orchestrator_settings.json"
        self._settings_lock = threading.Lock()
        self._pause_flags: dict[str, threading.Event] = {}
        self._worker_lock = threading.Lock()
        self._active_workers: dict[str, threading.Thread] = {}
        self._preflight_cache: dict[str, dict[str, Any]] = {}
        self._preflight_expires_at: dict[str, float] = {}

    # ---- Provider Order & Preflight ----
    def get_provider_order(self) -> list[str]:
        default = list(self.config.get("default_order") or ["gemini", "claude", "codex"])
        if self._order_file.exists():
            try:
                saved = json.loads(self._order_file.read_text(encoding="utf-8"))
                valid = [p for p in saved if p in self.adapters]
                for p in default:
                    if p not in valid and p in self.adapters:
                        valid.append(p)
                if valid:
                    return valid
            except Exception:
                pass
        return default

    def set_provider_order(self, order: list[str]) -> list[str]:
        valid = [p for p in order if p in self.adapters]
        for p in self.get_provider_order():
            if p not in valid:
                valid.append(p)
        self._order_file.parent.mkdir(parents=True, exist_ok=True)
        self._order_file.write_text(json.dumps(valid, indent=2), encoding="utf-8")
        self._emit("providers.reordered", payload={"order": valid})
        return valid

    def get_orchestrator_settings(self) -> dict[str, Any]:
        from backend.paths import get_repo_root

        defaults = {
            "mode": "power",
            "cross_review": True,
            "dry_run": False,
            "default_project_dir": str(get_repo_root()),
            "model_profiles": {},
        }
        if self._settings_file.exists():
            try:
                saved = json.loads(self._settings_file.read_text(encoding="utf-8"))
                if isinstance(saved, dict):
                    defaults.update({k: v for k, v in saved.items() if k in defaults and v is not None})
            except Exception:
                pass
        defaults["provider_order"] = self.get_provider_order()
        return defaults

    def update_orchestrator_settings(self, **fields: Any) -> dict[str, Any]:
        with self._settings_lock:
            current = self.get_orchestrator_settings()
            order = current.pop("provider_order")
            updates = {key: fields[key] for key in current if fields.get(key) is not None}
            saved = _deep_merge(current, updates)
            self._settings_file.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile(dir=self._settings_file.parent, delete=False) as temp:
                path = Path(temp.name)
            try:
                path.write_text(json.dumps(saved, indent=2), encoding="utf-8")
                path.replace(self._settings_file)
            finally:
                path.unlink(missing_ok=True)
        self._emit("settings.updated", payload=saved)
        return {**saved, "provider_order": order}

    def resolve_run_profile(self, provider: str, mode: str, role: str) -> tuple[str, str]:
        adapter = self.adapters[provider]
        profiles = self.get_orchestrator_settings()["model_profiles"]
        choice = profiles.get(provider, {}).get(mode, {}).get(role)
        model, effort = (choice["model"], choice["effort"]) if choice else adapter.resolve_profile(mode, role)
        return adapter.resolve_model_choice(model, effort)

    def list_providers_status(
        self,
        *,
        refresh: bool = False,
        include_quota: bool = True,
        refresh_quota: bool | None = None,
    ) -> list[dict[str, Any]]:
        order = self.get_provider_order()
        runs = self.store.list_runs(limit=5)
        active_providers = {
            r["active_provider"]
            for r in runs
            if r["status"] in {"planning", "critique_gate", "cross_review", "executing", "failover"}
            and r.get("active_provider")
        }

        quotas: dict[str, dict[str, Any]] = {}
        explicit_quota_refresh = False
        if include_quota:
            force_q = refresh if refresh_quota is None else refresh_quota
            explicit_quota_refresh = bool(force_q)
            quotas = self.quota.get_all_quotas(order, force_refresh=force_q)

        items: list[dict[str, Any]] = []
        for pname in order:
            pf = dict(self._provider_preflight(pname, refresh=refresh))

            if include_quota and pname in quotas:
                cd = self._reconcile_cooldown_with_quota(
                    pname, quotas[pname], explicit_refresh=explicit_quota_refresh
                )
            else:
                cd = self.cooldown.get_state(pname)
            # Combine preflight & cooldown truthfully
            if not pf["installed"]:
                effective_status = "not_installed"
            elif cd["status"] == "disabled":
                effective_status = "disabled"
            elif cd["status"] == "cooldown" and cd["remaining_seconds"] > 0:
                effective_status = "cooldown"
            elif not pf["authenticated"]:
                effective_status = "needs_login"
            elif pname in active_providers:
                effective_status = "active"
            else:
                effective_status = "ready"

            pf["status"] = effective_status
            pf["cooldown_until"] = cd["cooldown_until"]
            pf["remaining_seconds"] = cd["remaining_seconds"]
            pf["cooldown_reason"] = cd["reason"]
            if include_quota and pname in quotas:
                qsnap = quotas[pname]
                pf["usage"] = {
                    "official_quota_verified": bool(
                        qsnap.get("status") == "fresh" and qsnap.get("windows")
                    ),
                    "quota": qsnap,
                }
            else:
                pf["usage"] = {"official_quota_verified": False}
            items.append(pf)
        return items

    def _provider_preflight(self, provider: str, *, refresh: bool = False) -> dict[str, Any]:
        if refresh or time.monotonic() >= self._preflight_expires_at.get(provider, 0):
            self._preflight_cache[provider] = self.adapters[provider].preflight().to_dict()
            self._preflight_expires_at[provider] = time.monotonic() + 60
        return self._preflight_cache[provider]

    def refresh_quotas(self, provider: str | None = None) -> list[dict[str, Any]]:
        if provider:
            snap = self.quota.get_quota(provider, force_refresh=True)
            self._reconcile_cooldown_with_quota(provider, snap, explicit_refresh=True)
            return self.list_providers_status(refresh=False, include_quota=True, refresh_quota=False)
        return self.list_providers_status(refresh=False, include_quota=True, refresh_quota=True)

    def revalidate_and_propagate(
        self,
        *,
        provider: str | None = None,
        workspace_dir: str | None = None,
        fix_gemini_oauth: bool = False,
        install_missing: bool = False,
    ) -> dict[str, Any]:
        if install_missing:
            boot = bootstrap_economy(
                home_dir=None if self.home_dir == get_user_home() else self.home_dir,
                workspace_dir=Path(workspace_dir) if workspace_dir else None,
                install_missing=True,
                fix_gemini_oauth=fix_gemini_oauth,
                index_workspace=True,
            )
            rules_report = boot["rules"]
            skills_report = boot["skills"]
            stack_report = boot["stack"]
            tools_report = boot["tools"]
        else:
            rules_report = sync_all_rules(
                home_dir=self.home_dir,
                workspace_dir=Path(workspace_dir) if workspace_dir else None,
            )
            skills_report = sync_all_skills(home_dir=self.home_dir)
            stack_report = register_all_stacks(
                home_dir=self.home_dir,
                fix_gemini_oauth=fix_gemini_oauth,
            )
            tools_report = None

        providers = self.list_providers_status(refresh=True)
        self._emit(
            "providers.revalidated",
            provider=provider or "",
            payload={
                "rules_hash": rules_report["hash"],
                "skills_count": skills_report.get("bundled_count", 0),
                "providers": [p["provider"] for p in providers],
            },
        )
        return {
            "rules": rules_report,
            "skills": skills_report,
            "stack": stack_report,
            "tools": tools_report,
            "providers": providers,
        }

    def unlock_provider(self, provider: str) -> dict[str, Any]:
        cd = self.cooldown.unlock(provider)
        self._emit("provider.unlocked", provider=provider, payload=cd)
        return cd

    # ---- Helper: Event emission ----
    def _emit(
        self,
        event_type: str,
        *,
        run_id: str | None = None,
        provider: str = "",
        checkpoint_id: str = "",
        payload: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        evt = self.store.append_event(
            event_type,
            run_id=run_id,
            provider=provider,
            checkpoint_id=checkpoint_id,
            payload=payload or {},
        )
        self.bus.publish(evt)
        return evt

    def _sleep_if_paced(self) -> None:
        if self.dry_run_step_delay_s > 0:
            time.sleep(self.dry_run_step_delay_s)

    def _select_provider(
        self,
        order: list[str],
        *,
        dry_run: bool,
        exclude: set[str] | None = None,
    ) -> str | None:
        excluded = exclude or set()
        return next((provider for provider in order if provider not in excluded and self._is_provider_usable(provider, dry_run=dry_run)), None)

    def _build_plan_prompt(
        self, run: dict[str, Any], feedback: str = "", gate_error: str = "", *, context_only: bool = False
    ) -> str:
        rules_text = get_master_rules_path().read_text(encoding="utf-8")
        handoff_state = self.handoff.read_state(run["id"])
        handoff_state.pop("goal", None)  # Already included as the task below.
        retry_instruction = (
            "Nesta revisão, use exclusivamente o contexto desta mensagem. Não chame ferramentas, "
            "MCPs ou habilidades. Entregue o plano em texto e registre as lacunas como [NÃO VERIFICADO].\n"
            if context_only else ""
        )
        extra = ""
        if feedback:
            extra += f"\n\n## Ajuste solicitado pelo usuário\n{feedback}\n"
        if gate_error:
            extra += (
                "\n\n## REPROVAÇÃO NO CRITIQUE GATE (CORRIJA OBRIGATORIAMENTE)\n"
                f"{gate_error}\n"
                "Inclua explicitamente `## Crítica & Premissas` com `### Riscos`, `### Trade-offs` e `### Itens [NÃO VERIFICADO]`.\n"
            )
        return (
            f"{rules_text}\n\n"
            f"---\n"
            f"run_id: {run['id']}\n"
            f"project_dir: {run['project_dir']}\n"
            f"mode: {run['mode']}\n\n"
            "Para esta etapa, o Agent Tide já executou `read_state(run_id)`. Use o estado fornecido "
            "abaixo e respeite as decisões ativas, sem repetir a chamada ao MCP Handoff.\n"
            f"{retry_instruction}"
            "Se uma ferramenta ou leitura for bloqueada, prossiga com o contexto disponível, sem repetir a operação negada. "
            "Marque o que depender dessa operação como [NÃO VERIFICADO] e entregue o plano em texto.\n"
            "Responda em Markdown estruturado contendo obrigatoriamente:\n"
            "1. `## Resumo`\n"
            "2. `## Crítica & Premissas` (com `### Riscos`, `### Trade-offs` e `### Itens [NÃO VERIFICADO]`)\n"
            "3. `## Checkpoints` (lista numerada `1. **Título** — descrição | Critério: ...`)\n\n"
            f"## Estado de Handoff\n```json\n{json.dumps(handoff_state, ensure_ascii=False)}\n```\n\n"
            f"{extra}\n"
            f"## Tarefa\n{run['goal']}\n"
        )

    def _make_progress_callback(
        self,
        *,
        run_id: str,
        provider: str,
        adapter: BaseCLIAdapter,
        stage: str,
        checkpoint_id: str = "",
        thread_id: str = "",
    ) -> Callable[[str], None]:
        last_sent = [0.0]
        last_msg = [""]

        def _on_line(line: str) -> None:
            msg = adapter.extract_progress_event(line)
            if not msg or msg == last_msg[0]:
                return
            now = time.monotonic()
            if now - last_sent[0] < 1.5:
                return
            last_sent[0] = now
            last_msg[0] = msg
            if stage == "execute" and checkpoint_id:
                self._emit(
                    "checkpoint.log",
                    run_id=run_id,
                    provider=provider,
                    checkpoint_id=checkpoint_id,
                    payload={"level": "info", "message": msg},
                )
            else:
                self.bus.publish(
                    {
                        "id": 0,
                        "run_id": run_id,
                        "event_type": "run.progress",
                        "provider": provider,
                        "checkpoint_id": checkpoint_id,
                        "payload": {
                            "stage": stage,
                            "message": msg,
                            "thread_id": thread_id,
                        },
                        "created_at": utc_now(),
                    }
                )

        return _on_line

    def _build_cross_review_prompt(
        self,
        run: dict[str, Any],
        plan_markdown: str,
        planner_provider: str,
        *,
        context_only: bool = False,
    ) -> str:
        tool_guidance = (
            "Nesta revisão, use exclusivamente o texto do plano abaixo. Não chame ferramentas, MCPs ou habilidades. "
            "Entregue seu parecer diretamente em Markdown.\n"
            if context_only
            else (
                "Audite o plano abaixo usando o contexto fornecido (e leitura direta apenas se disponível). "
                "NÃO dependa de chamadas MCP; se qualquer ferramenta for bloqueada, prossiga imediatamente "
                "com o texto do plano e entregue seu parecer em Markdown.\n"
            )
        )
        return (
            f"Você é o Revisor Adversarial do Agent Tide (run_id={run['id']}).\n"
            "Economia always-on: Ponytail para mudanças mínimas e completas, Headroom para resultados extensos, direto ao ponto.\n"
            f"{tool_guidance}"
            f"O provedor `{planner_provider}` propôs o plano abaixo. Sua função é:\n"
            "1. Contestar premissas frágeis, riscos ocultos e pontos cegos.\n"
            "2. Apontar lacunas ou itens `[NÃO VERIFICADO]` que merecem atenção.\n"
            "3. Responder com bullets começando com `- Objeção:` ou `- [NÃO VERIFICADO]` (ou `- Sem objeções bloqueantes.` se o plano estiver sólido).\n\n"
            f"## Plano a auditar\n{plan_markdown}\n"
        )

    def _build_checkpoint_prompt(
        self,
        run: dict[str, Any],
        checkpoint: dict[str, Any],
        handoff_state: dict[str, Any],
    ) -> str:
        return (
            f"Agent Tide Executor — run_id={run['id']} | checkpoint_id={checkpoint['id']} (#{checkpoint['seq']})\n"
            "Economia always-on: Ponytail para mudanças mínimas e completas, Headroom para resultados extensos, busca direcionada antes de ler arquivos inteiros, outputs compactos, diffs cirúrgicos.\n"
            "1. O Agent Tide já executou `read_state(run_id)` e forneceu o estado de handoff abaixo — não precisa repetir `read_state` se o MCP estiver lento ou bloqueado.\n"
            "2. Respeite todas as `active_decisions` abaixo (incluindo diretrizes do usuário); NÃO desfaça escolhas anteriores.\n"
            "3. Se encontrar contradição real no código ou premissa quebrada do plano, NÃO improvise gambiarra: "
            "chame `flag_premise_flaw(run_id, checkpoint_id, finding, unverified_items)` (ou reporte explicitamente o bloqueio no relato) e pare.\n"
            "4. Ao concluir e validar, chame `save_checkpoint(checkpoint_id, summary, files_changed)` se disponível, "
            "e SEMPRE devolva um relato textual objetivo com os arquivos, verificações e resultados reais. Se o MCP `handoff` não estiver disponível, conclua normalmente pelo relato textual.\n\n"
            "Só execute commit ou push quando o usuário pedir explicitamente essa ação neste repositório. "
            "Se precisar de autorização, solicite-a no relato.\n\n"
            "Ao retomar após uma falha, verifique as alterações já existentes antes de continuar o checkpoint.\n\n"
            f"## Checkpoint Atual\n- Título: {checkpoint['title']}\n- Descrição: {checkpoint['description']}\n"
            f"- Critério de aceitação: {checkpoint['acceptance_criteria']}\n"
            f"- Tentativa anterior / erro: {checkpoint.get('last_error') or 'nenhum'}\n\n"
            f"## Estado Mínimo de Handoff\n```json\n{json.dumps(handoff_state, ensure_ascii=False, indent=2)}\n```\n"
        )

    # ---- Stage 1: Planning -> Critique Gate -> Optional Cross-Review -> Awaiting Approval ----
    def run_plan(
        self,
        run_id: str,
        *,
        feedback: str = "",
        cancel_event: threading.Event | None = None,
    ) -> dict[str, Any]:
        run = self.store.get_run(run_id)
        if not run:
            raise ValueError(f"Run '{run_id}' não encontrada.")

        stop_ev = cancel_event if cancel_event is not None else threading.Event()
        self._pause_flags[run_id] = stop_ev
        had_checkpoints = bool(self.store.list_checkpoints(run_id))
        thread_id = str(run.get("chat_thread_id") or "")

        def _handle_plan_cancelled() -> dict[str, Any]:
            restored_status = "awaiting_approval" if had_checkpoints else "paused"
            self.store.update_run(
                run_id,
                status=restored_status,
                last_error="" if had_checkpoints else "Planejamento interrompido pelo usuário.",
            )
            self._emit(
                "run.paused",
                run_id=run_id,
                payload={
                    "reason": "Planejamento interrompido pelo usuário.",
                    "stage": "plan",
                    "thread_id": thread_id,
                },
            )
            return self.store.get_run_snapshot(run_id)  # type: ignore[return-value]

        order = run["provider_order"]
        dry_run = bool(run["dry_run"])
        planner = self._select_provider(order, dry_run=dry_run)
        if not planner:
            msg = "Nenhum provedor autenticado/disponível na esteira. Conecte uma assinatura ou ative o Modo Simulação (Dry-Run)."
            self.store.update_run(run_id, status="failed", last_error=msg)
            self._emit("run.failed", run_id=run_id, payload={"error": msg})
            return self.store.get_run_snapshot(run_id)  # type: ignore[return-value]

        self.store.update_run(run_id, status="planning", active_provider=planner, last_error="")
        adapter = self.adapters[planner]
        model, planner_effort = self.resolve_run_profile(planner, run["mode"], "planner")
        gate_error = ""
        context_only = False
        gate_result: CritiqueGateResult | None = None
        plan_output = ""
        plan_decisions: list[dict[str, str]] = []

        # Provider quota failures do not consume the budget for one Critique Gate revision.
        rejected = 0
        exhausted: set[str] = set()
        for attempt in range(1, len(order) + 2):
            if stop_ev.is_set():
                return _handle_plan_cancelled()
            self._emit(
                "run.planning_started",
                run_id=run_id,
                provider=planner,
                payload={
                    "dry_run": dry_run, "feedback": feedback, "attempt": attempt,
                    "model": model, "effort": planner_effort, "context_only": context_only,
                    "thread_id": thread_id,
                },
            )
            self._sleep_if_paced()
            if stop_ev.is_set():
                return _handle_plan_cancelled()
            if dry_run:
                res = self.mock_adapter.simulate_plan(
                    run_id=run_id,
                    provider=planner,
                    model=f"{model} ({planner_effort})" if planner_effort else model,
                    goal=run["goal"],
                    feedback=feedback if not gate_error else f"{feedback} | Revisão Critique Gate",
                )
            else:
                prompt = self._build_plan_prompt(
                    run, feedback=feedback, gate_error=gate_error, context_only=context_only
                )
                on_line = self._make_progress_callback(
                    run_id=run_id,
                    provider=planner,
                    adapter=adapter,
                    stage="plan",
                    thread_id=thread_id,
                )
                res = adapter.invoke(
                    stage="plan",
                    prompt=prompt,
                    model_tier="planner",
                    project_dir=Path(run["project_dir"]),
                    run_id=run_id,
                    db_path=self.store.db_path,
                    timeout=None,
                    inactivity_timeout=None,
                    cancel_event=stop_ev,
                    on_stdout_line=on_line,
                    model_override=model,
                    effort_override=planner_effort,
                )

            if res.cancelled or stop_ev.is_set():
                return _handle_plan_cancelled()

            if res.rate_limited:
                cd_info = self.record_rate_limit(planner, res.rate_limit_reason, dry_run=dry_run)
                exhausted.add(planner)
                fallback = self._select_provider(order, dry_run=dry_run, exclude=exhausted)
                self._emit(
                    "tide.failover",
                    run_id=run_id,
                    provider=planner,
                    payload={
                        "reason": res.rate_limit_reason,
                        "reason_kind": "transient_rate_limit" if cd_info.get("transient") else "rate_limited",
                        "stage": "plan",
                        "from_provider": planner,
                        "to_provider": fallback,
                        "cooldown_until": cd_info.get("cooldown_until"),
                    },
                )
                if not fallback:
                    self.store.update_run(run_id, status="failed", last_error=res.error_summary)
                    return self.store.get_run_snapshot(run_id)  # type: ignore[return-value]
                planner = fallback
                adapter = self.adapters[planner]
                model, planner_effort = self.resolve_run_profile(planner, run["mode"], "planner")
                self.store.update_run(run_id, active_provider=planner)
                continue

            if not res.ok:
                self.store.update_run(run_id, status="failed", last_error=res.error_summary)
                self._emit(
                    "run.failed",
                    run_id=run_id,
                    provider=planner,
                    payload={"error": res.error_summary, "stage": "plan"},
                )
                return self.store.get_run_snapshot(run_id)  # type: ignore[return-value]

            plan_output = res.output_text
            plan_decisions = res.decisions
            if not dry_run:
                self.quota.invalidate(planner)

            # Deterministic Critique Gate
            self.store.update_run(run_id, status="critique_gate")
            gate_result = validate_and_parse_plan(plan_output)
            if not plan_output.strip() and res.denied_actions:
                blocked = ", ".join(res.denied_actions)
                gate_result.reasons.append(f"Ações bloqueadas pelo CLI: {blocked}.")
            if gate_result.passed:
                self._emit(
                    "critique_gate.passed",
                    run_id=run_id,
                    provider=planner,
                    payload={
                        "attempt": attempt,
                        "risks": len(gate_result.risks),
                        "tradeoffs": len(gate_result.tradeoffs),
                        "unverified": len(gate_result.unverified),
                        "checkpoints": len(gate_result.checkpoints),
                    },
                )
                break

            gate_error = " ".join(gate_result.reasons)
            context_only = not plan_output.strip()
            self._emit(
                "critique_gate.rejected",
                run_id=run_id,
                provider=planner,
                payload={"attempt": attempt, "reasons": gate_result.reasons},
            )
            rejected += 1
            if rejected >= 2:
                break

        if not gate_result or not gate_result.passed:
            err = f"Critique Gate bloqueou aprovação: {gate_error}"
            self.store.update_run(run_id, status="failed", last_error=err, plan_markdown=plan_output)
            self._emit("run.failed", run_id=run_id, provider=planner, payload={"error": err})
            return self.store.get_run_snapshot(run_id)  # type: ignore[return-value]

        # Replace prior plan critiques & persist parsed critiques, decisions, and checkpoints
        self.store.clear_plan_critiques(run_id)
        for r in gate_result.risks:
            self.store.add_critique(
                run_id=run_id, source_stage="planner", provider=planner, kind="risk", content=r
            )
        for t in gate_result.tradeoffs:
            self.store.add_critique(
                run_id=run_id, source_stage="planner", provider=planner, kind="tradeoff", content=t
            )
        for u in gate_result.unverified:
            self.store.add_critique(
                run_id=run_id, source_stage="planner", provider=planner, kind="unverified", content=u
            )
        for o in gate_result.objections:
            self.store.add_critique(
                run_id=run_id, source_stage="planner", provider=planner, kind="objection", content=o
            )
        for d in plan_decisions:
            self.handoff.log_decision(run_id, planner, d["topic"], d["rationale"])

        default_tier = (
            "executor_eco"
            if run["mode"] == "eco"
            else ("executor_power" if run["mode"] == "power" else "executor_standard")
        )
        cps = [
            {**cp, "model_tier": default_tier}
            for cp in gate_result.checkpoints
        ]
        self.store.create_checkpoints(run_id, cps)

        plan_summary = f"Plano aprovado no Critique Gate com {len(cps)} checkpoints ({planner}/{model} · {planner_effort or 'default'})."
        self.store.update_run(
            run_id,
            plan_markdown=plan_output,
            plan_summary=plan_summary,
        )

        # Optional Adversarial Cross-Review by next provider in rail
        if run["cross_review"] and not stop_ev.is_set():
            reviewed = {planner}
            reviewer = self._select_provider(order, dry_run=dry_run, exclude=reviewed)
            while reviewer:
                if stop_ev.is_set():
                    break
                self.store.update_run(run_id, status="cross_review", active_provider=reviewer)
                self._emit(
                    "cross_review.started",
                    run_id=run_id,
                    provider=reviewer,
                    payload={"planner": planner, "thread_id": thread_id},
                )
                self._sleep_if_paced()
                if stop_ev.is_set():
                    break
                rev_adapter = self.adapters[reviewer]
                rev_model, rev_effort = self.resolve_run_profile(reviewer, run["mode"], "planner")
                if dry_run:
                    rev_res = self.mock_adapter.simulate_cross_review(
                        run_id=run_id,
                        reviewer_provider=reviewer,
                        planner_provider=planner,
                        model=rev_model,
                    )
                else:
                    rev_prompt = self._build_cross_review_prompt(run, plan_output, planner)
                    rev_res = rev_adapter.invoke(
                        stage="cross_review",
                        prompt=rev_prompt,
                        model_tier="planner",
                        project_dir=Path(run["project_dir"]),
                        run_id=run_id,
                        db_path=self.store.db_path,
                        timeout=None,
                        inactivity_timeout=None,
                        cancel_event=stop_ev,
                        model_override=rev_model,
                        effort_override=rev_effort,
                    )
                    # If the reviewer returned an empty envelope (e.g. MCP blocked in plan mode),
                    # retry once strictly in context-only mode without tool calls.
                    if (
                        not rev_res.cancelled
                        and not stop_ev.is_set()
                        and rev_res.ok
                        and not rev_res.output_text.strip()
                        and not rev_res.critiques
                    ):
                        retry_prompt = self._build_cross_review_prompt(
                            run, plan_output, planner, context_only=True
                        )
                        rev_res = rev_adapter.invoke(
                            stage="cross_review",
                            prompt=retry_prompt,
                            model_tier="planner",
                            project_dir=Path(run["project_dir"]),
                            run_id=run_id,
                            db_path=self.store.db_path,
                            timeout=None,
                            inactivity_timeout=None,
                            cancel_event=stop_ev,
                            model_override=rev_model,
                            effort_override=rev_effort,
                        )

                if rev_res.cancelled or stop_ev.is_set():
                    break

                if rev_res.rate_limited:
                    cd_info = self.record_rate_limit(reviewer, rev_res.rate_limit_reason, dry_run=dry_run)
                    reviewed.add(reviewer)
                    next_reviewer = self._select_provider(order, dry_run=dry_run, exclude=reviewed)
                    self._emit("tide.failover", run_id=run_id, provider=next_reviewer or "", payload={
                        "stage": "cross_review",
                        "from_provider": reviewer,
                        "to_provider": next_reviewer,
                        "reason": rev_res.rate_limit_reason,
                        "reason_kind": "transient_rate_limit" if cd_info.get("transient") else "rate_limited",
                        "cooldown_until": cd_info.get("cooldown_until"),
                    })
                    reviewer = next_reviewer
                    continue

                if rev_res.ok and (rev_res.output_text.strip() or rev_res.critiques):
                    if rev_res.critiques:
                        for c in rev_res.critiques:
                            self.store.add_critique(
                                run_id=run_id,
                                source_stage="cross_review",
                                provider=reviewer,
                                kind=c["kind"],
                                content=c["content"],
                            )
                    else:
                        for line in rev_res.output_text.splitlines():
                            s = line.strip().lstrip("-* ").strip()
                            if not s:
                                continue
                            if "[não verificado]" in s.lower() or "[nao verificado]" in s.lower():
                                self.store.add_critique(
                                    run_id=run_id,
                                    source_stage="cross_review",
                                    provider=reviewer,
                                    kind="unverified",
                                    content=s,
                                )
                            elif s.lower().startswith("objeção") or s.lower().startswith("objecao"):
                                self.store.add_critique(
                                    run_id=run_id,
                                    source_stage="cross_review",
                                    provider=reviewer,
                                    kind="objection",
                                    content=s,
                                )
                    self._emit(
                        "cross_review.completed",
                        run_id=run_id,
                        provider=reviewer,
                        payload={"log": compress_stdout(rev_res.output_text, 1200)},
                    )
                else:
                    reason = rev_res.error_summary or "O Revisor terminou sem registrar parecer."
                    if rev_res.denied_actions:
                        reason += " Ações bloqueadas: " + ", ".join(rev_res.denied_actions) + "."
                    self._emit(
                        "cross_review.skipped",
                        run_id=run_id,
                        provider=reviewer,
                        payload={"reason": reason},
                    )
                break
            else:
                self._emit(
                    "cross_review.skipped",
                    run_id=run_id,
                    payload={"reason": "Apenas 1 provedor disponível no momento (assinaturas parciais)."},
                )

        if stop_ev.is_set():
            self.store.update_run(run_id, status="awaiting_approval", active_provider=planner)
            self._emit(
                "run.paused",
                run_id=run_id,
                provider=planner,
                payload={"reason": "Revisão cruzada interrompida pelo usuário; plano pronto para revisão.", "thread_id": thread_id},
            )
            return self.store.get_run_snapshot(run_id)  # type: ignore[return-value]

        # User Approval Gate
        self.store.update_run(run_id, status="awaiting_approval", active_provider=planner)
        self._emit(
            "run.awaiting_approval",
            run_id=run_id,
            provider=planner,
            payload={"checkpoints": len(cps), "thread_id": thread_id, "usage": res.usage},
        )
        return self.store.get_run_snapshot(run_id)  # type: ignore[return-value]

    # ---- Stage 2: Execute Checkpoints (Sync or Background Thread) ----
    def approve_and_start_background(self, run_id: str, adjustment_note: str = "") -> dict[str, Any]:
        run = self.store.get_run(run_id)
        if not run:
            raise ValueError(f"Run '{run_id}' não encontrada.")
        with self._worker_lock:
            existing = self._active_workers.get(run_id)
            if existing and existing.is_alive():
                return self.store.get_run_snapshot(run_id)  # type: ignore[return-value]
            if adjustment_note.strip():
                self.handoff.log_decision(run_id, "user", "Diretriz de aprovação", adjustment_note.strip())
            self._pause_flags[run_id] = threading.Event()
            self.store.update_run(run_id, status="executing", last_error="")
            self._emit("run.approved", run_id=run_id, payload={"adjustment_note": adjustment_note})
            t = threading.Thread(target=self.execute_run_sync, args=(run_id,), daemon=True)
            self._active_workers[run_id] = t
            t.start()
        return self.store.get_run_snapshot(run_id)  # type: ignore[return-value]

    def pause_run(self, run_id: str, reason: str = "Pausado pelo usuário") -> dict[str, Any]:
        run = self.store.get_run(run_id)
        if not run:
            raise ValueError(f"Run '{run_id}' não encontrada.")
        ev = self._pause_flags.setdefault(run_id, threading.Event())
        ev.set()
        with self._worker_lock:
            worker = self._active_workers.get(run_id)
        if worker and worker.is_alive() and worker is not threading.current_thread():
            worker.join(timeout=2.0)
        for cp in self.store.list_checkpoints(run_id):
            if cp["status"] == "running":
                self.store.update_checkpoint(cp["id"], status="pending")
        if run["status"] != "completed":
            self.store.update_run(run_id, status="paused")
        self._emit(
            "run.paused",
            run_id=run_id,
            payload={"reason": reason, "thread_id": run.get("chat_thread_id") or ""},
        )
        return self.store.get_run_snapshot(run_id)  # type: ignore[return-value]

    def resume_run_background(self, run_id: str, user_note: str = "") -> dict[str, Any]:
        run = self.store.get_run(run_id)
        if not run:
            raise ValueError(f"Run '{run_id}' não encontrada.")
        with self._worker_lock:
            existing = self._active_workers.get(run_id)
            if existing and existing.is_alive():
                existing.join(timeout=2.0)
                if existing.is_alive():
                    return self.store.get_run_snapshot(run_id)  # type: ignore[return-value]
            if user_note.strip():
                self.handoff.log_decision(
                    run_id,
                    "user",
                    "Diretriz do usuário ao continuar",
                    user_note.strip(),
                )
            for cp in self.store.list_checkpoints(run_id):
                if cp["status"] in {"running", "paused_flaw"}:
                    self.store.update_checkpoint(cp["id"], status="pending")
                elif cp["status"] == "failed":
                    self.store.update_checkpoint(cp["id"], status="pending", same_error_count=0)
            self._pause_flags[run_id] = threading.Event()
            self.store.update_run(run_id, status="executing", last_error="")
            self._emit(
                "run.resumed",
                run_id=run_id,
                payload={"user_note": user_note.strip(), "thread_id": run.get("chat_thread_id") or ""},
            )
            t = threading.Thread(target=self.execute_run_sync, args=(run_id,), daemon=True)
            self._active_workers[run_id] = t
            t.start()
        return self.store.get_run_snapshot(run_id)  # type: ignore[return-value]

    def resume_after_flaw(
        self,
        run_id: str,
        resolution_note: str,
        *,
        critique_id: str | None = None,
        background: bool = True,
    ) -> dict[str, Any]:
        run = self.store.get_run(run_id)
        if not run:
            raise ValueError(f"Run '{run_id}' não encontrada.")

        if critique_id:
            self.store.update_critique_status(critique_id, "resolved")
        else:
            for c in self.store.list_critiques(run_id, kind="premise_flaw", status="open"):
                self.store.update_critique_status(c["id"], "resolved")

        self.handoff.log_decision(
            run_id,
            "user",
            "Resolução de premissa / objeção",
            resolution_note.strip(),
        )
        for cp in self.store.list_checkpoints(run_id):
            if cp["status"] == "paused_flaw":
                self.store.update_checkpoint(cp["id"], status="pending")

        self._pause_flags[run_id] = threading.Event()
        self.store.update_run(run_id, status="executing", last_error="")
        self._emit(
            "run.flaw_resolved",
            run_id=run_id,
            payload={"resolution_note": resolution_note.strip()},
        )

        if background:
            t = threading.Thread(target=self.execute_run_sync, args=(run_id,), daemon=True)
            with self._worker_lock:
                self._active_workers[run_id] = t
            t.start()
            return self.store.get_run_snapshot(run_id)  # type: ignore[return-value]
        return self.execute_run_sync(run_id)

    def force_failover(self, run_id: str, reason: str = "Failover manual acionado pelo usuário") -> dict[str, Any]:
        run = self.store.get_run(run_id)
        if not run:
            raise ValueError(f"Run '{run_id}' não encontrada.")

        current = run.get("active_provider") or ""
        order = run["provider_order"]
        dry_run = bool(run["dry_run"])

        # Stash partial work if dirty
        cp_list = self.store.list_checkpoints(run_id)
        active_cp = next((c for c in cp_list if c["status"] in {"running", "pending", "failed", "escalated"}), None)
        stash_info = self.git_guard.stash_partial_work(
            run["project_dir"],
            run_id,
            active_cp["id"] if active_cp else "manual",
            current or "unknown",
        )

        if current:
            self.cooldown.trigger_cooldown(current, reason)

        next_provider = self._select_provider(order, dry_run=dry_run, exclude={current} if current else None)
        if not next_provider:
            msg = "Sem outro provedor disponível para failover manual."
            self.store.update_run(run_id, status="paused", last_error=msg)
            self._emit("tide.failover_exhausted", run_id=run_id, provider=current, payload={"error": msg})
            return self.store.get_run_snapshot(run_id)  # type: ignore[return-value]

        if active_cp and stash_info.get("stashed"):
            self.store.update_checkpoint(active_cp["id"], stash_ref=stash_info["stash_ref"], status="stashed")

        self.store.update_run(run_id, active_provider=next_provider)
        self._emit(
            "tide.failover",
            run_id=run_id,
            provider=next_provider,
            checkpoint_id=active_cp["id"] if active_cp else "",
            payload={
                "from_provider": current,
                "to_provider": next_provider,
                "reason": reason,
                "stashed": stash_info.get("stashed", False),
                "stash_ref": stash_info.get("stash_ref", ""),
            },
        )
        return self.store.get_run_snapshot(run_id)  # type: ignore[return-value]

    def execute_run_sync(self, run_id: str) -> dict[str, Any]:
        run = self.store.get_run(run_id)
        if not run:
            raise ValueError(f"Run '{run_id}' não encontrada.")
        try:
            snapshot = self._execute_checkpoints(run)
        except Exception as exc:
            error = f"A execução foi interrompida: {exc}"
            self.store.update_run(run_id, status="failed", last_error=error)
            self._emit("run.failed", run_id=run_id, payload={"error": error})
            snapshot = self.store.get_run_snapshot(run_id)
        thread_id = run.get("chat_thread_id")
        thread = self.store.get_chat_thread(thread_id) if thread_id else None
        if thread and snapshot and thread["linked_run_id"] == run_id:
            report = self.execution_report(snapshot)
            if report:
                folder = output_folder(self.store.db_path, thread_id, f"result-{run_id}")
                report, outputs = collect_outputs(folder, report, thread["browser_enabled"])
                workspace_changes = self.git_guard.changed_files(run["project_dir"]) if not run["dry_run"] else []
                if workspace_changes:
                    report += "\n\nAlterações locais no workspace ao finalizar · " + ", ".join(workspace_changes)
                message = self.store.add_chat_message(
                    thread_id=thread_id, role="assistant", content=report,
                    provider=snapshot["run"].get("active_provider") or "",
                    metadata={"orchestrated_run_id": run_id, "execution_report": True, **outputs},
                    message_id=f"result-{run_id}",
                )
                self._emit("chat.message_created", run_id=run_id, payload={"thread_id": thread_id, "message_id": message["id"]})
        return snapshot  # type: ignore[return-value]

    @staticmethod
    def execution_report(snapshot: dict[str, Any]) -> str:
        run, checkpoints = snapshot["run"], snapshot["checkpoints"]
        status = {"completed": "Concluída", "failed": "Falhou", "paused": "Pausada", "paused_flaw": "Pausada por premissa"}.get(run["status"])
        if not status or not checkpoints:
            return ""
        completed = [checkpoint for checkpoint in checkpoints if checkpoint["status"] == "completed"]
        lines = [f"Execução {status.lower()} · {len(completed)}/{len(checkpoints)} checkpoints registrados."]
        if run.get("last_error"):
            lines.append(run["last_error"])
        elif run["status"] == "paused":
            lines.append("Envie uma nova mensagem ou clique em Retomar para continuar de onde parou.")
        missing = 0
        for checkpoint in completed:
            summary = checkpoint.get("summary") or ""
            model = (checkpoint.get("model_name") or "").split(" · ")[0]
            if not summary or summary == f"Checkpoint #{checkpoint['seq']} concluído por {checkpoint['provider']}/{model}.":
                missing += 1
                summary = "O CLI não registrou um relato do trabalho ou da validação."
            lines.append(f"{checkpoint['seq']}. {checkpoint['title']}\n{summary}")
            files = checkpoint.get("files_changed") or []
            if files:
                lines.append(f"Arquivos registrados · {', '.join(files)}")
            if checkpoint.get("commit_sha"):
                lines.append(f"Commit `{checkpoint['commit_sha']}`")
        if missing:
            lines.insert(1, f"Validação sem evidência registrada em {missing} checkpoint(s) deste histórico.")
        return "\n\n".join(lines)

    def _execute_checkpoints(self, run: dict[str, Any]) -> dict[str, Any]:
        run_id = run["id"]
        pause_ev = self._pause_flags.setdefault(run_id, threading.Event())
        dry_run = bool(run["dry_run"])
        project_dir = Path(run["project_dir"])
        is_git = self.git_guard.is_git_repo(project_dir)
        base_tier = (
            "executor_eco"
            if run["mode"] == "eco"
            else ("executor_power" if run["mode"] == "power" else "executor_standard")
        )

        self.store.update_run(run_id, status="executing", last_error="")

        timed_out_providers: set[str] = set()
        while True:
            if pause_ev.is_set():
                self.store.update_run(run_id, status="paused")
                return self.store.get_run_snapshot(run_id)  # type: ignore[return-value]

            run = self.store.get_run(run_id)  # refresh latest active_provider & order
            assert run is not None
            checkpoints = self.store.list_checkpoints(run_id)
            next_cp = next((c for c in checkpoints if c["status"] != "completed"), None)
            if not next_cp:
                self.store.update_run(run_id, status="completed", last_error="")
                self._emit("run.completed", run_id=run_id, provider=run.get("active_provider") or "")
                return self.store.get_run_snapshot(run_id)  # type: ignore[return-value]

            if next_cp["status"] == "paused_flaw":
                self.store.update_run(run_id, status="paused_flaw")
                return self.store.get_run_snapshot(run_id)  # type: ignore[return-value]

            # Choose active provider
            order = run["provider_order"]
            active = run.get("active_provider")
            if not active or active in timed_out_providers or not self._is_provider_usable(active, dry_run=dry_run):
                active = self._select_provider(order, dry_run=dry_run, exclude=timed_out_providers)
                if not active:
                    err = "Todos os provedores da esteira estão em cooldown ou aguardando login."
                    self.store.update_run(run_id, status="paused", last_error=err)
                    self._emit("tide.failover_exhausted", run_id=run_id, payload={"error": err})
                    return self.store.get_run_snapshot(run_id)  # type: ignore[return-value]
                self.store.update_run(run_id, active_provider=active)

            if next_cp["status"] == "stashed" and next_cp.get("stash_ref"):
                restore_error = self.git_guard.restore_stash(project_dir, next_cp["stash_ref"])
                if restore_error:
                    error = f"Falha ao restaurar o checkpoint #{next_cp['seq']}: {restore_error}"
                    self.store.update_checkpoint(next_cp["id"], status="paused_flaw", last_error=error)
                    self.store.update_run(run_id, status="paused", last_error=error)
                    self._emit("run.paused", run_id=run_id, payload={"reason": error})
                    return self.store.get_run_snapshot(run_id)  # type: ignore[return-value]

            # Determine model tier & effort (auto-escalate if checkpoint marked escalated)
            is_escalated = next_cp["model_tier"] == "escalation" or next_cp["status"] == "escalated"
            if (next_cp.get("last_error") or "").startswith(("Sem atividade por ", "Timeout após ")):
                is_escalated = False  # Also handles runs stored before timeouts had their own path.
            tier = "escalation" if is_escalated else base_tier
            adapter = self.adapters[active]
            model, exec_effort = self.resolve_run_profile(
                active, run["mode"], "escalation" if is_escalated else "executor"
            )
            display_model = f"{model} · {exec_effort}" if exec_effort else model

            self.store.update_checkpoint(
                next_cp["id"],
                status="running",
                provider=active,
                model_tier=tier,
                model_name=display_model,
                started_at=next_cp.get("started_at") or utc_now(),
            )
            self._emit(
                "checkpoint.started",
                run_id=run_id,
                provider=active,
                checkpoint_id=next_cp["id"],
                payload={
                    "seq": next_cp["seq"],
                    "title": next_cp["title"],
                    "model_tier": tier,
                    "model": model,
                    "effort": exec_effort,
                    "attempt": int(next_cp["attempts"]) + 1,
                },
            )
            self._sleep_if_paced()

            # Read minimal state from Handoff MCP toolbox before executing
            handoff_state = self.handoff.read_state(run_id)
            linked_thread = (
                self.store.get_chat_thread(run["chat_thread_id"])
                if run.get("chat_thread_id")
                else None
            )
            exec_perm = str((linked_thread or {}).get("permission_mode") or "")
            exec_web = bool((linked_thread or {}).get("web_search_enabled", False))
            exec_browser = (
                bool(linked_thread.get("browser_enabled", True))
                if linked_thread is not None
                else False
            )

            if dry_run:
                res = self.mock_adapter.simulate_checkpoint(
                    run_id=run_id,
                    checkpoint=next_cp,
                    provider=active,
                    model_tier=tier,
                    model=display_model,
                    project_dir=project_dir,
                    active_decisions=handoff_state.get("active_decisions", []),
                    open_unverified=handoff_state.get("open_unverified", []),
                    is_git_repo=is_git,
                )
            else:
                prompt = self._build_checkpoint_prompt(run, next_cp, handoff_state)
                if exec_browser and exec_perm != "review":
                    prompt += (
                        "\n[QA em Navegador ativo: ao validar interface/site web, abra em uma aba real via MCP `playwright` "
                        "(`browser_navigate`, `browser_snapshot`, `browser_click`, `browser_fill_form`, "
                        "`browser_console_messages`, `browser_network_requests`, `browser_take_screenshot`) "
                        "e valide os fluxos reais antes de concluir o checkpoint.]\n"
                    )
                delivery_dirs = []
                if linked_thread and exec_perm != "review":
                    folder = output_folder(self.store.db_path, linked_thread["id"], f"result-{run_id}")
                    prompt += "\n" + output_instructions(folder, exec_browser)
                    delivery_dirs.append(folder)
                on_line = self._make_progress_callback(
                    run_id=run_id,
                    provider=active,
                    adapter=adapter,
                    stage="execute",
                    checkpoint_id=next_cp["id"],
                    thread_id=str(run.get("chat_thread_id") or ""),
                )
                res = adapter.invoke(
                    stage="execute",
                    prompt=prompt,
                    model_tier=tier,
                    project_dir=project_dir,
                    run_id=run_id,
                    checkpoint_id=next_cp["id"],
                    db_path=self.store.db_path,
                    timeout=None,
                    inactivity_timeout=None,
                    cancel_event=pause_ev,
                    on_stdout_line=on_line,
                    model_override=model,
                    effort_override=exec_effort,
                    permission_mode=exec_perm,
                    allow_web_search=exec_web,
                    allow_browser=exec_browser,
                    extra_dirs=delivery_dirs,
                )

            if res.cancelled or pause_ev.is_set():
                stopped_checkpoint = self.store.get_checkpoint(next_cp["id"])
                if stopped_checkpoint and stopped_checkpoint["status"] == "running":
                    self.store.update_checkpoint(next_cp["id"], status="pending")
                self.store.update_run(run_id, status="paused")
                return self.store.get_run_snapshot(run_id)  # type: ignore[return-value]

            # Case A: Premise flaw flagged -> interrupt and pause for human decision
            if res.premise_flaw:
                self.handoff.flag_premise_flaw(
                    run_id=run_id,
                    checkpoint_id=next_cp["id"],
                    finding=res.premise_flaw["finding"],
                    unverified_items=res.premise_flaw.get("unverified_items", []),
                    provider=active,
                )
                self._emit(
                    "run.paused_flaw",
                    run_id=run_id,
                    provider=active,
                    checkpoint_id=next_cp["id"],
                    payload=res.premise_flaw,
                )
                return self.store.get_run_snapshot(run_id)  # type: ignore[return-value]

            # Case B: Rate limit / 429 -> git stash + real-quota-aware cooldown + failover to next provider
            if res.rate_limited:
                self.store.update_run(run_id, status="failover")
                stash_info = self.git_guard.stash_partial_work(
                    project_dir, run_id, next_cp["id"], active
                )
                cd_info = self.record_rate_limit(active, res.rate_limit_reason, dry_run=dry_run)
                if not stash_info["stashed"] and stash_info["reason"] not in {"clean_tree", "not_a_git_repo"}:
                    error = f"Falha ao preservar o checkpoint #{next_cp['seq']}: {stash_info['reason']}"
                    self.store.update_checkpoint(next_cp["id"], status="paused_flaw", last_error=error)
                    self.store.update_run(run_id, status="paused", last_error=error)
                    self._emit("run.paused", run_id=run_id, payload={"reason": error})
                    return self.store.get_run_snapshot(run_id)  # type: ignore[return-value]
                self.store.update_checkpoint(
                    next_cp["id"],
                    status="stashed",
                    stash_ref=stash_info.get("stash_ref", ""),
                    last_error=res.rate_limit_reason,
                )
                next_provider = self._select_provider(order, dry_run=dry_run, exclude={active} | timed_out_providers)
                self._emit(
                    "tide.failover",
                    run_id=run_id,
                    provider=next_provider or "",
                    checkpoint_id=next_cp["id"],
                    payload={
                        "from_provider": active,
                        "to_provider": next_provider,
                        "reason": res.rate_limit_reason,
                        "reason_kind": "transient_rate_limit" if cd_info.get("transient") else "rate_limited",
                        "cooldown_until": cd_info["cooldown_until"],
                        "stashed": stash_info.get("stashed", False),
                        "stash_ref": stash_info.get("stash_ref", ""),
                        "preserved_decisions": len(handoff_state.get("active_decisions", [])),
                        "preserved_unverified": len(handoff_state.get("open_unverified", [])),
                    },
                )
                self._sleep_if_paced()
                if not next_provider:
                    err = (
                        "Não há outro provedor disponível para retomar este checkpoint."
                        if timed_out_providers
                        else "Cota esgotada em todos os provedores disponíveis. Aguardando cooldown ou desbloqueio manual."
                    )
                    self.store.update_run(run_id, status="paused", last_error=err)
                    return self.store.get_run_snapshot(run_id)  # type: ignore[return-value]
                self.store.update_run(run_id, status="executing", active_provider=next_provider)
                continue

            # Preserve conclusions saved by the CLI through Handoff and reject empty success envelopes.
            refreshed_run = self.store.get_run(run_id)
            if refreshed_run and refreshed_run["status"] == "paused_flaw":
                return self.store.get_run_snapshot(run_id)  # type: ignore[return-value]
            saved_checkpoint = self.store.get_checkpoint(next_cp["id"])
            recorded = saved_checkpoint if saved_checkpoint and saved_checkpoint["status"] == "completed" else None
            if res.timed_out and not recorded:
                timed_out_providers.add(active)
                attempts = int(next_cp["attempts"]) + 1
                self.store.update_checkpoint(
                    next_cp["id"], status="pending", attempts=attempts,
                    last_error=res.error_summary, last_error_hash="", same_error_count=0,
                )
                self._emit(
                    "checkpoint.log", run_id=run_id, provider=active, checkpoint_id=next_cp["id"],
                    payload={"level": "warn", "message": f"Tentativa #{attempts}: {res.error_summary}"},
                )
                next_provider = self._select_provider(order, dry_run=dry_run, exclude=timed_out_providers)
                if next_provider:
                    self.store.update_run(run_id, active_provider=next_provider)
                    self._emit(
                        "tide.failover", run_id=run_id, provider=next_provider, checkpoint_id=next_cp["id"],
                        payload={"from_provider": active, "to_provider": next_provider, "reason": res.error_summary},
                    )
                    continue

                err = (
                    f"Checkpoint #{next_cp['seq']}: {res.error_summary} "
                    "Sem outro provedor disponível. Use Retomar para continuar deste checkpoint."
                )
                self.store.update_run(run_id, status="paused", last_error=err)
                self._emit(
                    "run.paused", run_id=run_id, provider=active, checkpoint_id=next_cp["id"], payload={"reason": err}
                )
                return self.store.get_run_snapshot(run_id)  # type: ignore[return-value]

            report = (recorded or {}).get("summary") or res.output_text.strip()
            if res.ok and len(report) < 8:
                res.ok = False
                res.error_summary = "O CLI terminou sem registrar o trabalho e a validação do checkpoint."
                if res.denied_actions:
                    res.error_summary += " Ações bloqueadas: " + ", ".join(res.denied_actions) + "."

            # Case C: Execution failure -> record_failure + auto-escalation after 2 identical errors
            if not res.ok and not (res.timed_out and recorded):
                fail_info = self.handoff.record_failure(next_cp["id"], res.error_summary)
                self._emit(
                    "checkpoint.log",
                    run_id=run_id,
                    provider=active,
                    checkpoint_id=next_cp["id"],
                    payload={
                        "level": "warn",
                        "message": f"Tentativa #{fail_info['attempts']} falhou ({tier}/{model}): {res.error_summary}",
                        "escalated": fail_info["should_escalate"],
                    },
                )
                # Prevent infinite loops if already escalated and failing repeatedly (>= 4 attempts)
                if tier == "escalation" and fail_info["attempts"] >= 4:
                    err = f"Checkpoint #{next_cp['seq']} falhou mesmo após escalonamento para {model}: {res.error_summary}"
                    self.store.update_run(run_id, status="failed", last_error=err)
                    self._emit("run.failed", run_id=run_id, provider=active, checkpoint_id=next_cp["id"], payload={"error": err})
                    return self.store.get_run_snapshot(run_id)  # type: ignore[return-value]
                continue

            # Case D: Persist the checkpoint with its local edits intact.
            if not dry_run:
                self.quota.invalidate(active)
            for dec in res.decisions:
                self.handoff.log_decision(run_id, active, dec["topic"], dec["rationale"])

            changed = list(dict.fromkeys([*(recorded or {}).get("files_changed", []), *res.files_changed]))

            summary_text = (recorded or {}).get("summary") or compress_stdout(report, 2600)
            if not recorded or changed != recorded["files_changed"]:
                self.handoff.save_checkpoint(next_cp["id"], summary_text, changed)
            self._emit(
                "checkpoint.completed",
                run_id=run_id,
                provider=active,
                checkpoint_id=next_cp["id"],
                payload={
                    "seq": next_cp["seq"],
                    "title": next_cp["title"],
                    "model_tier": tier,
                    "model": model,
                    "files_changed": changed,
                    "log": compress_stdout(res.raw_stdout or summary_text, 800),
                },
            )
            timed_out_providers.clear()

    # ---- Quota-aware Cooldown & Reconciliation ----
    @staticmethod
    def _quota_is_fresh(snap: dict[str, Any] | None) -> bool:
        return bool(
            isinstance(snap, dict)
            and snap.get("status") == "fresh"
            and not snap.get("stale")
            and snap.get("windows")
        )

    @staticmethod
    def _extract_primary_quota_windows(provider: str, snap: dict[str, Any]) -> list[dict[str, Any]]:
        windows = [w for w in (snap.get("windows") or []) if isinstance(w, dict)]
        if not windows:
            return []
        effective = [ea for ea in (snap.get("effective_availability") or []) if isinstance(ea, dict)]
        primary_scope = "gemini" if provider == "gemini" else "all_models"
        primary_avail = next(
            (ea for ea in effective if ea.get("scope") == primary_scope),
            effective[0] if effective else None,
        )
        bounded_ids = set(primary_avail.get("bounded_by") or []) if primary_avail else set()
        if bounded_ids:
            selected = [w for w in windows if w.get("id") in bounded_ids]
            if selected:
                return selected
        return [w for w in windows if w.get("group") in {"primary", "credits"}] or windows

    @classmethod
    def _find_exhausted_reset_at(
        cls,
        provider: str,
        snap: dict[str, Any],
        *,
        now: datetime,
        threshold_pct: float,
    ) -> datetime | None:
        primary_wins = cls._extract_primary_quota_windows(provider, snap)
        future_resets: list[datetime] = []
        for w in primary_wins:
            rem = w.get("percent_remaining")
            if rem is None:
                continue
            try:
                rem_val = float(rem)
            except (TypeError, ValueError):
                continue
            if rem_val <= threshold_pct:
                r_dt = parse_iso_utc(w.get("resets_at"))
                if r_dt is not None and r_dt > now:
                    future_resets.append(r_dt)
        return max(future_resets) if future_resets else None

    @classmethod
    def _has_passed_exhausted_reset(
        cls, provider: str, snap: dict[str, Any], *, now: datetime
    ) -> bool:
        for w in cls._extract_primary_quota_windows(provider, snap):
            rem = w.get("percent_remaining")
            if rem is None:
                continue
            try:
                if float(rem) > QUOTA_EXHAUSTED_THRESHOLD_PCT:
                    continue
            except (TypeError, ValueError):
                continue
            r_dt = parse_iso_utc(w.get("resets_at"))
            if r_dt is not None and r_dt <= now:
                return True
        return False

    def record_rate_limit(
        self,
        provider: str,
        reason: str,
        *,
        dry_run: bool = False,
    ) -> dict[str, Any]:
        """Record a CLI rate-limit signal using official quota reset times instead of blind 5h locks."""
        if dry_run:
            state = self.cooldown.trigger_cooldown(provider, reason)
            return {**state, "transient": False, "source": "dry_run"}

        self.quota.invalidate(provider)
        snap: dict[str, Any] | None = None
        try:
            snap = self.quota.get_quota(provider, force_refresh=True)
        except Exception:
            snap = None

        now = datetime.now(timezone.utc)
        parsed_reset = parse_rate_limit_reset_at(reason, now=now)
        transient_hint = is_transient_rate_limit_reason(reason)

        if self._quota_is_fresh(snap):
            assert snap is not None
            raw_rem = snap.get("primary_percent_remaining")
            primary_rem = float(raw_rem) if raw_rem is not None else None

            if primary_rem is not None and primary_rem <= QUOTA_EXHAUSTED_THRESHOLD_PCT:
                reset_dt = self._find_exhausted_reset_at(
                    provider, snap, now=now, threshold_pct=QUOTA_EXHAUSTED_THRESHOLD_PCT
                )
                if reset_dt is not None:
                    state = self.cooldown.trigger_cooldown(
                        provider,
                        reason,
                        until=reset_dt + timedelta(seconds=COOLDOWN_RESET_BUFFER_SECONDS),
                    )
                    return {**state, "transient": False, "source": "quota_reset"}
                if parsed_reset is not None:
                    state = self.cooldown.trigger_cooldown(
                        provider,
                        reason,
                        until=parsed_reset + timedelta(seconds=COOLDOWN_RESET_BUFFER_SECONDS),
                    )
                    return {**state, "transient": False, "source": "error_hint"}
                state = self.cooldown.trigger_cooldown(
                    provider, reason, seconds=TRANSIENT_RATE_LIMIT_COOLDOWN_SECONDS
                )
                return {**state, "transient": True, "source": "quota_reset_imminent"}

            if (
                primary_rem is not None
                and primary_rem <= QUOTA_NEAR_EXHAUSTED_THRESHOLD_PCT
                and not transient_hint
            ):
                max_window = timedelta(hours=self.cooldown.cooldown_hours)
                reset_dt = self._find_exhausted_reset_at(
                    provider, snap, now=now, threshold_pct=QUOTA_NEAR_EXHAUSTED_THRESHOLD_PCT
                )
                if reset_dt is not None and (reset_dt - now) <= max_window:
                    state = self.cooldown.trigger_cooldown(
                        provider,
                        reason,
                        until=reset_dt + timedelta(seconds=COOLDOWN_RESET_BUFFER_SECONDS),
                    )
                    return {**state, "transient": False, "source": "quota_reset"}
                if parsed_reset is not None and (parsed_reset - now) <= max_window:
                    state = self.cooldown.trigger_cooldown(
                        provider,
                        reason,
                        until=parsed_reset + timedelta(seconds=COOLDOWN_RESET_BUFFER_SECONDS),
                    )
                    return {**state, "transient": False, "source": "error_hint"}
                state = self.cooldown.trigger_cooldown(
                    provider, reason, seconds=TRANSIENT_RATE_LIMIT_COOLDOWN_SECONDS
                )
                return {**state, "transient": True, "source": "transient"}

            # Official quota is fresh and still shows > 5% remaining across primary windows:
            # treat as transient burst/overload/model-limit and NEVER lock for 5 hours.
            short_seconds = TRANSIENT_RATE_LIMIT_COOLDOWN_SECONDS
            if parsed_reset is not None:
                delta_s = int((parsed_reset - now).total_seconds()) + COOLDOWN_RESET_BUFFER_SECONDS
                if 1 <= delta_s <= 300:
                    short_seconds = delta_s
            state = self.cooldown.trigger_cooldown(provider, reason, seconds=short_seconds)
            return {**state, "transient": True, "source": "transient"}

        # Official quota was unreachable/not fresh -> honor transient or explicit error reset hints.
        if transient_hint:
            short_seconds = TRANSIENT_RATE_LIMIT_COOLDOWN_SECONDS
            if parsed_reset is not None:
                delta_s = int((parsed_reset - now).total_seconds()) + COOLDOWN_RESET_BUFFER_SECONDS
                if 1 <= delta_s <= 300:
                    short_seconds = delta_s
            state = self.cooldown.trigger_cooldown(provider, reason, seconds=short_seconds)
            return {**state, "transient": True, "source": "transient"}

        if parsed_reset is not None:
            state = self.cooldown.trigger_cooldown(
                provider,
                reason,
                until=parsed_reset + timedelta(seconds=COOLDOWN_RESET_BUFFER_SECONDS),
            )
            return {**state, "transient": False, "source": "error_hint"}

        state = self.cooldown.trigger_cooldown(provider, reason)
        return {**state, "transient": False, "source": "fallback"}

    def _reconcile_cooldown_with_quota(
        self,
        provider: str,
        quota_snapshot: dict[str, Any] | None,
        *,
        explicit_refresh: bool = False,
    ) -> dict[str, Any]:
        """Auto-unlock stale cooldowns or tighten overlong ones using fresh official quota."""
        cd = self.cooldown.get_state(provider)
        if cd["status"] != "cooldown" or cd["remaining_seconds"] <= 0:
            return cd
        if is_manual_cooldown(cd.get("reason", "")):
            return cd
        if not self._quota_is_fresh(quota_snapshot):
            return cd
        assert quota_snapshot is not None

        now = datetime.now(timezone.utc)
        raw_rem = quota_snapshot.get("primary_percent_remaining")
        if raw_rem is None:
            return cd
        primary_rem = float(raw_rem)

        # If quota is genuinely exhausted, still tighten an overlong blind cooldown down to real resets_at.
        if primary_rem <= QUOTA_EXHAUSTED_THRESHOLD_PCT:
            reset_dt = self._find_exhausted_reset_at(
                provider, quota_snapshot, now=now, threshold_pct=QUOTA_EXHAUSTED_THRESHOLD_PCT
            )
            if reset_dt is not None:
                return self.cooldown.tighten_cooldown(
                    provider, reset_dt + timedelta(seconds=COOLDOWN_RESET_BUFFER_SECONDS)
                )
            return cd

        refreshed_dt = parse_iso_utc(quota_snapshot.get("refreshed_at"))
        updated_dt = parse_iso_utc(cd.get("updated_at"))
        if updated_dt is not None and refreshed_dt is not None:
            delta_after_cd = (refreshed_dt - updated_dt).total_seconds()
        else:
            delta_after_cd = float(COOLDOWN_RECONCILE_GRACE_SECONDS)

        primary_wins = self._extract_primary_quota_windows(provider, quota_snapshot)
        session_win = next((w for w in primary_wins if w.get("kind") == "session"), None)
        session_rem = (
            float(session_win["percent_remaining"])
            if session_win and session_win.get("percent_remaining") is not None
            else None
        )
        has_clear_quota = (
            primary_rem >= QUOTA_NEAR_EXHAUSTED_THRESHOLD_PCT
            or (
                primary_rem > QUOTA_EXHAUSTED_THRESHOLD_PCT
                and session_rem is not None
                and session_rem >= 50.0
            )
        )

        should_unlock = (
            (explicit_refresh and delta_after_cd > 0 and has_clear_quota)
            or (delta_after_cd >= COOLDOWN_RECONCILE_GRACE_SECONDS and has_clear_quota)
            or (
                delta_after_cd > 2
                and session_rem is not None
                and session_rem >= 95.0
                and primary_rem > QUOTA_EXHAUSTED_THRESHOLD_PCT
            )
        )
        if should_unlock:
            unlocked = self.cooldown.unlock(provider)
            self._emit(
                "provider.unlocked",
                provider=provider,
                payload={
                    **unlocked,
                    "auto_reconciled": True,
                    "primary_percent_remaining": primary_rem,
                },
            )
            return unlocked
        return cd

    def _reconcile_provider_cooldown_before_use(
        self, provider: str, cd: dict[str, Any]
    ) -> dict[str, Any]:
        if cd["status"] != "cooldown" or cd["remaining_seconds"] <= 0:
            return cd
        if is_manual_cooldown(cd.get("reason", "")):
            return cd

        now = datetime.now(timezone.utc)
        updated_dt = parse_iso_utc(cd.get("updated_at"))
        age_s = (
            (now - updated_dt).total_seconds()
            if updated_dt is not None
            else float(COOLDOWN_RECONCILE_GRACE_SECONDS)
        )

        try:
            snap = self.quota.get_quota(provider, force_refresh=False)
        except Exception:
            return cd

        reconciled = self._reconcile_cooldown_with_quota(provider, snap, explicit_refresh=False)
        if reconciled["status"] != "cooldown" or reconciled["remaining_seconds"] <= 0:
            return reconciled

        snap_fresh = self._quota_is_fresh(snap)
        refreshed_dt = parse_iso_utc(snap.get("refreshed_at")) if snap_fresh else None
        needs_live_probe = (
            (snap_fresh and self._has_passed_exhausted_reset(provider, snap, now=now))
            or (
                age_s >= COOLDOWN_RECONCILE_GRACE_SECONDS
                and (
                    not snap_fresh
                    or refreshed_dt is None
                    or (
                        updated_dt is not None
                        and (refreshed_dt - updated_dt).total_seconds()
                        < COOLDOWN_RECONCILE_GRACE_SECONDS
                    )
                )
            )
        )
        if needs_live_probe:
            try:
                live_snap = self.quota.get_quota(provider, force_refresh=True)
            except Exception:
                return reconciled
            return self._reconcile_cooldown_with_quota(provider, live_snap, explicit_refresh=False)
        return reconciled

    def get_provider_unavailability(
        self, provider: str, *, dry_run: bool = False
    ) -> tuple[str, str]:
        """Return `(reason_kind, message)` explaining why a provider is currently unusable."""
        if provider not in self.adapters:
            return "unavailable", f"Provedor '{provider}' desconhecido."
        cd = self.cooldown.get_state(provider)
        if cd["status"] == "disabled":
            return "disabled", cd.get("reason") or "Assinatura desativada."
        if cd["status"] == "cooldown" and cd["remaining_seconds"] > 0:
            reason = cd.get("reason") or "Cota da assinatura em cooldown."
            kind = "transient_rate_limit" if is_transient_rate_limit_reason(reason) else "cooldown"
            return kind, reason
        if not dry_run:
            info = self._provider_preflight(provider)
            if not info.get("installed"):
                return "not_installed", info.get("reason") or "CLI não instalado."
            if not info.get("authenticated"):
                return "auth_required", info.get("reason") or "Assinatura requer login OAuth."
        return "unavailable", "Assinatura indisponível no momento."

    def _is_provider_usable(self, provider: str, *, dry_run: bool) -> bool:
        if provider not in self.adapters:
            return False
        cd = self.cooldown.get_state(provider)
        if cd["status"] == "disabled":
            return False
        if cd["status"] == "cooldown" and cd["remaining_seconds"] > 0:
            if dry_run:
                return False
            cd = self._reconcile_provider_cooldown_before_use(provider, cd)
            if cd["status"] == "cooldown" and cd["remaining_seconds"] > 0:
                return False
        if dry_run:
            return True
        info = self._provider_preflight(provider)
        return bool(info["installed"] and info["authenticated"])
