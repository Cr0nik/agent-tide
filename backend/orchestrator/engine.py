"""Deterministic multi-agent orchestration engine with Critique Gate, Cross-Review,
Escalation after 2 identical failures, Premise-Flaw Pause, and 5h Cooldown Failover."""

from __future__ import annotations

import json
import queue
import tempfile
import threading
import time
from pathlib import Path
from typing import Any

from backend.db.store import StateStore, utc_now
from backend.mcp_handoff.tools import HandoffToolbox
from backend.orchestrator.adapters.base import BaseCLIAdapter, compress_stdout
from backend.orchestrator.adapters.claude_cli import ClaudeCLIAdapter
from backend.orchestrator.adapters.codex_cli import CodexCLIAdapter
from backend.orchestrator.adapters.gemini_cli import GeminiCLIAdapter
from backend.orchestrator.adapters.mock_cli import MockCLIAdapter
from backend.orchestrator.cooldown import CooldownManager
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
            "dry_run": True,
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
        if include_quota:
            force_q = refresh if refresh_quota is None else refresh_quota
            quotas = self.quota.get_all_quotas(order, force_refresh=force_q)

        items: list[dict[str, Any]] = []
        for pname in order:
            adapter = self.adapters[pname]
            if refresh or time.monotonic() >= self._preflight_expires_at.get(pname, 0):
                pf = adapter.preflight().to_dict()
                self._preflight_cache[pname] = pf
                self._preflight_expires_at[pname] = time.monotonic() + 60
            else:
                pf = dict(self._preflight_cache[pname])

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

    def refresh_quotas(self, provider: str | None = None) -> list[dict[str, Any]]:
        if provider:
            self.quota.get_quota(provider, force_refresh=True)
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
        if dry_run:
            for p in order:
                if p in excluded:
                    continue
                cd = self.cooldown.get_state(p)
                if cd["status"] == "cooldown" and cd["remaining_seconds"] > 0:
                    continue
                if cd["status"] == "disabled":
                    continue
                return p
            return None

        statuses = {p["provider"]: p for p in self.list_providers_status(refresh=False, include_quota=False)}
        for p in order:
            if p in excluded:
                continue
            info = statuses.get(p)
            if info and info["status"] in {"ready", "active"}:
                return p
        return None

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

    def _build_cross_review_prompt(self, run: dict[str, Any], plan_markdown: str, planner_provider: str) -> str:
        return (
            f"Você é o Revisor Adversarial do Agent Tide (run_id={run['id']}).\n"
            "Economia always-on: estilo Caveman, `codegraph_explore` antes de ler arquivos, Context Mode/RTK para logs.\n"
            f"O provedor `{planner_provider}` propôs o plano abaixo. Sua função é:\n"
            "1. Contestar premissas frágeis e pontos cegos.\n"
            "2. Checar itens `[NÃO VERIFICADO]` nos arquivos reais do projeto (use CodeGraph / busca direcionada).\n"
            "3. Listar objeções concretas em bullets começando com `- Objeção:` ou `- [NÃO VERIFICADO]`.\n\n"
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
            "Economia always-on: estilo Caveman, `codegraph_explore` antes de ler arquivos inteiros, Context Mode/RTK para outputs longos, diffs cirúrgicos.\n"
            "1. Chame `read_state(run_id)` do MCP `handoff` para confirmar o estado atual.\n"
            "2. Respeite todas as `active_decisions` abaixo; NÃO desfaça escolhas anteriores.\n"
            "3. Se encontrar contradição real no código ou premissa quebrada do plano, NÃO improvise gambiarra: "
            "chame `flag_premise_flaw(run_id, checkpoint_id, finding, unverified_items)` e pare.\n"
            "4. Ao concluir e validar, chame `save_checkpoint(checkpoint_id, summary, files_changed)`.\n\n"
            f"## Checkpoint Atual\n- Título: {checkpoint['title']}\n- Descrição: {checkpoint['description']}\n"
            f"- Critério de aceitação: {checkpoint['acceptance_criteria']}\n"
            f"- Tentativa anterior / erro: {checkpoint.get('last_error') or 'nenhum'}\n\n"
            f"## Estado Mínimo de Handoff\n```json\n{json.dumps(handoff_state, ensure_ascii=False, indent=2)}\n```\n"
        )

    # ---- Stage 1: Planning -> Critique Gate -> Optional Cross-Review -> Awaiting Approval ----
    def run_plan(self, run_id: str, *, feedback: str = "") -> dict[str, Any]:
        run = self.store.get_run(run_id)
        if not run:
            raise ValueError(f"Run '{run_id}' não encontrada.")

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

        # Allow 1 automatic revision if Critique Gate rejects missing `## Crítica & Premissas`
        for attempt in range(1, 3):
            self._emit(
                "run.planning_started",
                run_id=run_id,
                provider=planner,
                payload={
                    "dry_run": dry_run, "feedback": feedback, "attempt": attempt,
                    "model": model, "effort": planner_effort, "context_only": context_only,
                },
            )
            self._sleep_if_paced()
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
                res = adapter.invoke(
                    stage="plan",
                    prompt=prompt,
                    model_tier="planner",
                    project_dir=Path(run["project_dir"]),
                    run_id=run_id,
                    db_path=self.store.db_path,
                    model_override=model,
                    effort_override=planner_effort,
                )

            if res.rate_limited:
                self.cooldown.trigger_cooldown(planner, res.rate_limit_reason)
                self._emit(
                    "tide.failover",
                    run_id=run_id,
                    provider=planner,
                    payload={"reason": res.rate_limit_reason, "stage": "plan"},
                )
                fallback = self._select_provider(order, dry_run=dry_run, exclude={planner})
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

        if not gate_result or not gate_result.passed:
            err = f"Critique Gate bloqueou aprovação: {gate_error}"
            self.store.update_run(run_id, status="failed", last_error=err, plan_markdown=plan_output)
            self._emit("run.failed", run_id=run_id, provider=planner, payload={"error": err})
            return self.store.get_run_snapshot(run_id)  # type: ignore[return-value]

        # Persist parsed critiques, decisions, and checkpoints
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
        if run["cross_review"]:
            reviewer = self._select_provider(order, dry_run=dry_run, exclude={planner})
            if reviewer:
                self.store.update_run(run_id, status="cross_review", active_provider=reviewer)
                self._emit(
                    "cross_review.started",
                    run_id=run_id,
                    provider=reviewer,
                    payload={"planner": planner},
                )
                self._sleep_if_paced()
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
                        model_override=rev_model,
                        effort_override=rev_effort,
                    )

                if rev_res.ok:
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
                    self._emit(
                        "cross_review.skipped",
                        run_id=run_id,
                        provider=reviewer,
                        payload={"reason": rev_res.error_summary},
                    )
            else:
                self._emit(
                    "cross_review.skipped",
                    run_id=run_id,
                    payload={"reason": "Apenas 1 provedor disponível no momento (assinaturas parciais)."},
                )

        # User Approval Gate
        self.store.update_run(run_id, status="awaiting_approval", active_provider=planner)
        self._emit(
            "run.awaiting_approval",
            run_id=run_id,
            provider=planner,
            payload={"checkpoints": len(cps)},
        )
        return self.store.get_run_snapshot(run_id)  # type: ignore[return-value]

    # ---- Stage 2: Execute Checkpoints (Sync or Background Thread) ----
    def approve_and_start_background(self, run_id: str, adjustment_note: str = "") -> dict[str, Any]:
        run = self.store.get_run(run_id)
        if not run:
            raise ValueError(f"Run '{run_id}' não encontrada.")
        if adjustment_note.strip():
            self.handoff.log_decision(run_id, "user", "Diretriz de aprovação", adjustment_note.strip())
        self._pause_flags[run_id] = threading.Event()
        self.store.update_run(run_id, status="executing", last_error="")
        self._emit("run.approved", run_id=run_id, payload={"adjustment_note": adjustment_note})

        t = threading.Thread(target=self.execute_run_sync, args=(run_id,), daemon=True)
        with self._worker_lock:
            self._active_workers[run_id] = t
        t.start()
        return self.store.get_run_snapshot(run_id)  # type: ignore[return-value]

    def pause_run(self, run_id: str) -> dict[str, Any]:
        ev = self._pause_flags.setdefault(run_id, threading.Event())
        ev.set()
        self.store.update_run(run_id, status="paused")
        self._emit("run.paused", run_id=run_id, payload={"reason": "Pausado pelo usuário"})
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
            if not active or not self._is_provider_usable(active, dry_run=dry_run):
                active = self._select_provider(order, dry_run=dry_run)
                if not active:
                    err = "Todos os provedores da esteira estão em cooldown ou aguardando login."
                    self.store.update_run(run_id, status="paused", last_error=err)
                    self._emit("tide.failover_exhausted", run_id=run_id, payload={"error": err})
                    return self.store.get_run_snapshot(run_id)  # type: ignore[return-value]
                self.store.update_run(run_id, active_provider=active)

            # Determine model tier & effort (auto-escalate if checkpoint marked escalated)
            is_escalated = next_cp["model_tier"] == "escalation" or next_cp["status"] == "escalated"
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
                res = adapter.invoke(
                    stage="execute",
                    prompt=prompt,
                    model_tier=tier,
                    project_dir=project_dir,
                    run_id=run_id,
                    checkpoint_id=next_cp["id"],
                    db_path=self.store.db_path,
                    model_override=model,
                    effort_override=exec_effort,
                )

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

            # Case B: Rate limit / 429 -> git stash + 5h cooldown + failover to next provider
            if res.rate_limited:
                self.store.update_run(run_id, status="failover")
                stash_info = self.git_guard.stash_partial_work(
                    project_dir, run_id, next_cp["id"], active
                )
                cd_info = self.cooldown.trigger_cooldown(active, res.rate_limit_reason)
                self.store.update_checkpoint(
                    next_cp["id"],
                    status="stashed",
                    stash_ref=stash_info.get("stash_ref", ""),
                    last_error=res.rate_limit_reason,
                )
                next_provider = self._select_provider(order, dry_run=dry_run, exclude={active})
                self._emit(
                    "tide.failover",
                    run_id=run_id,
                    provider=next_provider or "",
                    checkpoint_id=next_cp["id"],
                    payload={
                        "from_provider": active,
                        "to_provider": next_provider,
                        "reason": res.rate_limit_reason,
                        "cooldown_until": cd_info["cooldown_until"],
                        "stashed": stash_info.get("stashed", False),
                        "stash_ref": stash_info.get("stash_ref", ""),
                        "preserved_decisions": len(handoff_state.get("active_decisions", [])),
                        "preserved_unverified": len(handoff_state.get("open_unverified", [])),
                    },
                )
                self._sleep_if_paced()
                if not next_provider:
                    err = "Cota esgotada em todos os provedores disponíveis. Aguardando cooldown ou desbloqueio manual."
                    self.store.update_run(run_id, status="paused", last_error=err)
                    return self.store.get_run_snapshot(run_id)  # type: ignore[return-value]
                self.store.update_run(run_id, status="executing", active_provider=next_provider)
                continue

            # Case C: Execution failure -> record_failure + auto-escalation after 2 identical errors
            if not res.ok:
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

            # Case D: Success -> refresh quota cache, log decisions, clean checkpoint git commit, save_checkpoint
            if not dry_run:
                self.quota.invalidate(active)
            for dec in res.decisions:
                self.handoff.log_decision(run_id, active, dec["topic"], dec["rationale"])

            commit_info = self.git_guard.create_checkpoint_commit(
                project_dir, int(next_cp["seq"]), next_cp["title"]
            )
            changed = res.files_changed or commit_info.get("files") or []
            if commit_info.get("commit_sha"):
                self.store.update_checkpoint(next_cp["id"], commit_sha=commit_info["commit_sha"])

            # Check if an external real CLI already paused via MCP flag_premise_flaw
            refreshed_run = self.store.get_run(run_id)
            if refreshed_run and refreshed_run["status"] == "paused_flaw":
                return self.store.get_run_snapshot(run_id)  # type: ignore[return-value]

            summary_text = compress_stdout(res.output_text, 600) or f"Checkpoint #{next_cp['seq']} concluído por {active}/{model}."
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
                    "commit_sha": commit_info.get("commit_sha", ""),
                    "files_changed": changed,
                    "log": compress_stdout(res.raw_stdout or summary_text, 800),
                },
            )

    def _is_provider_usable(self, provider: str, *, dry_run: bool) -> bool:
        if provider not in self.adapters:
            return False
        cd = self.cooldown.get_state(provider)
        if cd["status"] == "disabled":
            return False
        if cd["status"] == "cooldown" and cd["remaining_seconds"] > 0:
            return False
        if dry_run:
            return True
        statuses = {p["provider"]: p for p in self.list_providers_status(refresh=False, include_quota=False)}
        info = statuses.get(provider)
        return bool(info and info["status"] in {"ready", "active"})
