"""Deterministic Dry-Run simulator covering the entire Agent Tide pipeline without spending quota.

Simulates:
1. Planning with structured `## Crítica & Premissas` + `[NÃO VERIFICADO]` items + initial decision.
2. Adversarial Cross-Review attacking a plan premise and auditing `[NÃO VERIFICADO]` items.
3. Checkpoint 1 (Eco): 2 identical failures -> automatic escalation to top model -> clean completion.
4. Checkpoint 2: `flag_premise_flaw` pausing the pipeline for human decision -> completion after resume.
5. Checkpoint 3: HTTP 429 rate-limit mid-task -> dirty file + git stash + 5h cooldown + failover to next
   provider preserving decisions and `[NÃO VERIFICADO]` items in SQLite -> clean completion.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from backend.orchestrator.adapters.base import AdapterResult


class MockCLIAdapter:
    """Stateful per-run deterministic simulator for Dry-Run validation."""

    def __init__(self, *, missing_critique_once: bool = False) -> None:
        self.missing_critique_once = missing_critique_once
        self._plan_calls: dict[str, int] = {}
        self._cp_attempts: dict[str, int] = {}
        self._flaw_triggered: set[str] = set()
        self._rate_limit_triggered: set[str] = set()

    def simulate_plan(
        self,
        *,
        run_id: str,
        provider: str,
        model: str,
        goal: str,
        feedback: str = "",
    ) -> AdapterResult:
        count = self._plan_calls.get(run_id, 0) + 1
        self._plan_calls[run_id] = count

        if self.missing_critique_once and count == 1:
            # Intentionally omit `## Crítica & Premissas` so Critique Gate rejects and forces revision
            bad_plan = (
                f"# Plano Inicial — {goal}\n\n"
                "## Checkpoints\n"
                "- **Estruturar camada base** — Criar módulo inicial | Critério: Testes unitários verdes\n"
            )
            return AdapterResult(
                ok=True,
                provider=provider,
                model=model,
                output_text=bad_plan,
                raw_stdout=bad_plan,
            )

        feedback_note = f"\n- **Ajuste aplicado:** {feedback}" if feedback else ""
        plan_md = f"""# Plano Orquestrado — {goal}

## Resumo
Plano estruturado em 3 checkpoints incrementais com validação contínua, preservação de decisões no Handoff MCP e proteção de cota no modo Eco.{feedback_note}

## Crítica & Premissas
### Riscos
- Concorrência de escrita em disco durante handoff pode gerar lock temporário caso o banco não opere em modo WAL.
- Mudança de esquema sem migração idempotente pode quebrar sessões já iniciadas no mesmo workspace.

### Trade-offs
- Executar checkpoints em faixa Eco reduz consumo semanal em ~65%, aceitando escalonamento automático para modelo topo somente após 2 falhas idênticas.
- Usar `git stash` no failover preserva trabalho parcial sem sujar o histórico de commits de checkpoint.

### Itens [NÃO VERIFICADO]
- [NÃO VERIFICADO] Latência real do endpoint de destino sob carga concorrente neste ambiente.
- [NÃO VERIFICADO] Existência de arquivo de configuração legado `.env.local` no repositório alvo.

## Checkpoints
1. **Base & Migração Idempotente** — Preparar estrutura e contrato de dados validado com testes | Critério: Suite de validação unitária passando sem regressões.
2. **Integração & Contrato Crítico** — Conectar fluxo principal validando premissas nos arquivos reais | Critério: Contrato verificado sem contradições abertas.
3. **Resiliência, Failover & Fechamento** — Garantir tolerância a limite de cota, stash seguro e estado consistente | Critério: Handoff validado e árvore Git limpa.
"""
        return AdapterResult(
            ok=True,
            provider=provider,
            model=model,
            output_text=plan_md,
            raw_stdout=plan_md,
            decisions=[
                {
                    "topic": "Persistência transacional de handoff",
                    "rationale": "Manter SQLite WAL como fonte única de verdade entre provedores para sobreviver a failover sem perda de contexto.",
                }
            ],
        )

    def simulate_cross_review(
        self,
        *,
        run_id: str,
        reviewer_provider: str,
        planner_provider: str,
        model: str,
    ) -> AdapterResult:
        review_text = (
            f"[Revisão Cruzada Adversarial por {reviewer_provider} sobre plano de {planner_provider}]\n"
            "- Objeção: o Checkpoint 2 assume que o módulo legado aceita payload parcial sem campo `version`, mas isso não foi verificado no arquivo fonte.\n"
            "- Auditoria de [NÃO VERIFICADO]: confirmar presença de `.env.local` antes de qualquer migração."
        )
        return AdapterResult(
            ok=True,
            provider=reviewer_provider,
            model=model,
            output_text=review_text,
            raw_stdout=review_text,
            critiques=[
                {
                    "kind": "objection",
                    "content": f"[{reviewer_provider}] Premissa contestada: Checkpoint 2 assume payload parcial sem campo `version` — requer validação antes de gravar.",
                },
                {
                    "kind": "unverified",
                    "content": "[NÃO VERIFICADO] Contrato de compatibilidade retroativa do campo `version` no módulo alvo.",
                },
            ],
        )

    def simulate_checkpoint(
        self,
        *,
        run_id: str,
        checkpoint: dict[str, Any],
        provider: str,
        model_tier: str,
        model: str,
        project_dir: Path,
        active_decisions: list[dict[str, Any]],
        open_unverified: list[dict[str, Any]],
        is_git_repo: bool,
    ) -> AdapterResult:
        cp_id = checkpoint["id"]
        seq = int(checkpoint["seq"])
        attempt = self._cp_attempts.get(cp_id, 0) + 1
        self._cp_attempts[cp_id] = attempt

        # Checkpoint 1: 2 identical Eco failures -> triggers automatic escalation -> succeeds on attempt 3
        if seq == 1:
            if attempt <= 2 and model_tier != "escalation":
                err = "AssertionError: schema mismatch na validação do contrato v2 (campo `checksum` ausente)"
                return AdapterResult(
                    ok=False,
                    provider=provider,
                    model=model,
                    exit_code=1,
                    error_summary=err,
                    raw_stderr=err,
                    output_text=err,
                )
            changed = self._touch_sim_file(project_dir, "checkpoint_1_base.txt", f"Concluído por {provider}/{model} ({model_tier})\n") if is_git_repo else ["sim/checkpoint_1_base.py"]
            return AdapterResult(
                ok=True,
                provider=provider,
                model=model,
                output_text=f"Checkpoint #1 concluído após escalonamento automático ({provider}/{model}). Validação v2 aprovada.",
                raw_stdout=f"[DRY-RUN] Escalado para {model_tier} ({model}) -> sucesso.",
                files_changed=changed,
                decisions=[
                    {
                        "topic": "Validação de checksum no contrato v2",
                        "rationale": f"Corrigido após escalonamento ({provider}/{model}): campo checksum obrigatório antes de persistir checkpoint.",
                    }
                ],
            )

        # Checkpoint 2: executor finds real contradiction -> calls flag_premise_flaw -> pauses for human decision
        if seq == 2:
            if cp_id not in self._flaw_triggered:
                self._flaw_triggered.add(cp_id)
                return AdapterResult(
                    ok=False,
                    provider=provider,
                    model=model,
                    exit_code=2,
                    output_text="Premissa contraditória detectada no código real; execução pausada via flag_premise_flaw.",
                    premise_flaw={
                        "finding": (
                            "Contradição encontrada no código alvo: o plano assumia payload opcional sem `version`, "
                            "mas o validador real rejeita registros sem `version >= 2`. Pausado em vez de improvisar gambiarra."
                        ),
                        "unverified_items": [
                            "[NÃO VERIFICADO] Migração automática de registros antigos sem campo `version` exige aprovação humana."
                        ],
                    },
                )
            changed = self._touch_sim_file(project_dir, "checkpoint_2_contract.txt", f"Resolvido após decisão humana por {provider}/{model}\n") if is_git_repo else ["sim/checkpoint_2_contract.py"]
            return AdapterResult(
                ok=True,
                provider=provider,
                model=model,
                output_text=f"Checkpoint #2 concluído respeitando decisão humana ({provider}/{model}).",
                raw_stdout=f"[DRY-RUN] Retomado após resolução de premissa -> sucesso.",
                files_changed=changed,
            )

        # Checkpoint 3: primary provider hits 429 mid-task -> partial dirty file -> git stash + 5h cooldown + failover
        if seq == 3 and cp_id not in self._rate_limit_triggered:
            self._rate_limit_triggered.add(cp_id)
            dirty_file = None
            if is_git_repo:
                dirty_paths = self._touch_sim_file(
                    project_dir,
                    "checkpoint_3_partial_wip.tmp",
                    f"Trabalho parcial interrompido por 429 ({provider})\n",
                )
                dirty_file = dirty_paths[0] if dirty_paths else None
            return AdapterResult(
                ok=False,
                provider=provider,
                model=model,
                exit_code=429,
                rate_limited=True,
                rate_limit_reason="HTTP 429 Too Many Requests: Subscription 5-hour usage limit reached",
                error_summary="HTTP 429 Too Many Requests: Subscription 5-hour usage limit reached",
                raw_stderr="Error 429: usage limit reached for current 5-hour window.",
                dirty_partial_file=dirty_file,
            )

        # After failover (next provider): reads preserved decisions & unverified items and finishes cleanly
        changed = (
            self._touch_sim_file(
                project_dir,
                "checkpoint_3_failover_done.txt",
                f"Concluído pós-failover por {provider}/{model}; decisões preservadas={len(active_decisions)}; unverified={len(open_unverified)}\n",
            )
            if is_git_repo
            else ["sim/checkpoint_3_resilience.py"]
        )
        return AdapterResult(
            ok=True,
            provider=provider,
            model=model,
            output_text=(
                f"Checkpoint #{seq} concluído após failover limpo por {provider}/{model}. "
                f"Preservadas {len(active_decisions)} decisões e {len(open_unverified)} itens [NÃO VERIFICADO] do SQLite."
            ),
            raw_stdout=f"[DRY-RUN] Handoff lido por {provider} com 100% do estado preservado.",
            files_changed=changed,
        )

    @staticmethod
    def _touch_sim_file(project_dir: Path, filename: str, content: str) -> list[str]:
        sim_dir = project_dir / ".agent-tide-sim"
        sim_dir.mkdir(parents=True, exist_ok=True)
        target = sim_dir / filename
        target.write_text(content, encoding="utf-8")
        return [f".agent-tide-sim/{filename}"]
