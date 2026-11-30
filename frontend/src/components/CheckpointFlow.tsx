import { motion } from "framer-motion";
import {
  AlertTriangle,
  ArrowUpRight,
  CheckCircle2,
  Circle,
  GitCommit,
  GitPullRequestDraft,
  Loader2,
  PauseCircle,
} from "lucide-react";
import type { Checkpoint, Run } from "../types";

const CALM_SPRING = { type: "spring" as const, stiffness: 120, damping: 24, mass: 0.9 };

interface CheckpointFlowProps {
  run: Run | null;
  checkpoints: Checkpoint[];
}

function tierBadge(tier: string) {
  switch (tier) {
    case "escalation":
      return {
        label: "Escalado → Topo",
        cls: "border-tide-amber/40 bg-tide-amber/15 text-tide-amber",
      };
    case "executor_power":
      return {
        label: "Máximo",
        cls: "border-tide-action/35 bg-tide-action/15 text-tide-glacial",
      };
    case "executor_standard":
      return {
        label: "Padrão",
        cls: "border-tide-light/25 bg-tide-light/10 text-tide-glacial",
      };
    default:
      return {
        label: "Eco",
        cls: "border-tide-ready/25 bg-tide-ready/10 text-tide-ready",
      };
  }
}

function checkpointIcon(status: Checkpoint["status"]) {
  switch (status) {
    case "completed":
      return <CheckCircle2 className="h-5 w-5 text-tide-ready shrink-0" />;
    case "running":
      return <Loader2 className="h-5 w-5 text-tide-action animate-spin shrink-0" />;
    case "escalated":
      return <ArrowUpRight className="h-5 w-5 text-tide-amber shrink-0" />;
    case "paused_flaw":
      return <PauseCircle className="h-5 w-5 text-tide-amber shrink-0" />;
    case "stashed":
      return <GitPullRequestDraft className="h-5 w-5 text-tide-light shrink-0" />;
    case "failed":
      return <AlertTriangle className="h-5 w-5 text-tide-amber shrink-0" />;
    default:
      return <Circle className="h-5 w-5 text-slate-600 shrink-0" />;
  }
}

export function CheckpointFlow({ run, checkpoints }: CheckpointFlowProps) {
  const total = checkpoints.length;
  const completed = checkpoints.filter((c) => c.status === "completed").length;
  const pct = total > 0 ? Math.round((completed / total) * 100) : 0;

  return (
    <section className="tide-panel flex flex-col rounded-2xl p-6 min-h-[480px]">
      <div className="flex items-center justify-between gap-3">
        <div>
          <h2 className="text-sm font-semibold uppercase tracking-wider text-tide-glacial">
            Fluxo de Checkpoints
          </h2>
          <p className="text-xs text-slate-400 mt-0.5">
            {run
              ? `${completed} de ${total} concluídos · Provedor ativo: ${run.active_provider ?? "—"}`
              : "Descreva uma tarefa no rodapé para iniciar o planejamento"}
          </p>
        </div>
        <span className="font-mono text-xs text-tide-light">{pct}%</span>
      </div>

      {/* Fluid wave progress bar */}
      <div className="mt-4 h-2 w-full overflow-hidden rounded-full bg-abyss/90 border border-tide-light/10">
        <motion.div
          className="h-full rounded-full"
          style={{
            background:
              run?.status === "paused_flaw"
                ? "linear-gradient(90deg, #FCD34D, #7DD3FC)"
                : "linear-gradient(90deg, #38BDF8, #5EEAD4)",
          }}
          initial={{ width: 0 }}
          animate={{ width: `${pct}%` }}
          transition={CALM_SPRING}
        />
      </div>

      {/* Checkpoint list */}
      <div className="mt-6 flex-1 space-y-3 overflow-y-auto pr-1">
        {checkpoints.length === 0 ? (
          <div className="flex h-full min-h-[300px] flex-col items-center justify-center rounded-xl border border-dashed border-tide-light/10 bg-abyss/40 p-8 text-center">
            <p className="text-sm text-slate-300">Nenhum checkpoint ativo ainda.</p>
            <p className="mt-1.5 max-w-xs text-xs text-slate-500 leading-relaxed">
              Ative o <span className="text-tide-amber">Modo Simulação (Dry-Run)</span> no topo
              para testar toda a esteira (Critique Gate, Revisão Cruzada, Escalonamento,
              Objeção e Failover 429) sem gastar cota.
            </p>
          </div>
        ) : (
          checkpoints.map((cp) => {
            const tier = tierBadge(cp.model_tier);
            const isHighlighted =
              cp.status === "running" || cp.status === "paused_flaw" || cp.status === "escalated";

            return (
              <motion.article
                key={cp.id}
                layout
                initial={{ opacity: 0, y: 10 }}
                animate={{ opacity: 1, y: 0 }}
                transition={CALM_SPRING}
                className={`rounded-xl p-4 transition-colors ${
                  cp.status === "paused_flaw"
                    ? "bg-tide-amber/5 border border-tide-amber/35 shadow-amberGlow"
                    : isHighlighted
                    ? "bg-elevated border border-tide-action/35 shadow-tideGlow"
                    : "bg-elevated/60 border border-tide-light/10"
                }`}
              >
                <div className="flex items-start gap-3">
                  <div className="mt-0.5">{checkpointIcon(cp.status)}</div>
                  <div className="min-w-0 flex-1">
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <h3 className="text-sm font-semibold text-slate-100">
                        <span className="font-mono text-xs text-slate-500 mr-1.5">
                          #{cp.seq}
                        </span>
                        {cp.title}
                      </h3>
                      <span
                        className={`rounded-full border px-2 py-0.5 text-[10px] font-medium ${tier.cls}`}
                      >
                        {tier.label}
                      </span>
                    </div>

                    {cp.description && (
                      <p className="mt-1 text-xs text-slate-400 leading-relaxed">
                        {cp.description}
                      </p>
                    )}

                    {/* Metadata badges */}
                    <div className="mt-3 flex flex-wrap items-center gap-2 text-[11px] font-mono text-slate-400">
                      {cp.provider && (
                        <span className="rounded-md bg-abyss/80 px-2 py-0.5 border border-tide-light/10 text-tide-glacial">
                          {cp.provider}
                          {cp.model_name ? ` · ${cp.model_name}` : ""}
                        </span>
                      )}
                      {cp.attempts > 0 && (
                        <span className="rounded-md bg-abyss/80 px-2 py-0.5 border border-tide-light/10">
                          tentativas: {cp.attempts}
                        </span>
                      )}
                      {cp.commit_sha && (
                        <span className="inline-flex items-center gap-1 rounded-md bg-tide-ready/10 px-2 py-0.5 border border-tide-ready/25 text-tide-ready">
                          <GitCommit className="h-3 w-3" /> {cp.commit_sha}
                        </span>
                      )}
                      {cp.stash_ref && (
                        <span className="rounded-md bg-tide-light/10 px-2 py-0.5 border border-tide-light/25 text-tide-light">
                          stash salvo
                        </span>
                      )}
                    </div>

                    {cp.summary && (
                      <p className="mt-2.5 rounded-lg bg-abyss/60 px-3 py-2 text-xs text-slate-300 border border-tide-light/10">
                        {cp.summary}
                      </p>
                    )}

                    {cp.last_error && cp.status !== "completed" && (
                      <p className="mt-2 rounded-lg bg-tide-amber/10 px-3 py-2 font-mono text-[11px] text-tide-amber border border-tide-amber/25">
                        {cp.last_error}
                      </p>
                    )}
                  </div>
                </div>
              </motion.article>
            );
          })
        )}
      </div>
    </section>
  );
}
