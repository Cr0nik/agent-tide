import { useState } from "react";
import { AnimatePresence, motion } from "framer-motion";
import {
  AlertTriangle,
  BookmarkCheck,
  Check,
  ChevronDown,
  FileDiff,
  GitBranch,
  Play,
  RotateCcw,
  Scale,
  ShieldAlert,
  TerminalSquare,
} from "lucide-react";
import type { Critique, Decision, GitDiffSummary, Run, TideEvent } from "../types";

const CALM_SPRING = { type: "spring" as const, stiffness: 120, damping: 24, mass: 0.9 };

interface CritiqueDrawerProps {
  run: Run | null;
  critiques: Critique[];
  decisions: Decision[];
  events: TideEvent[];
  diffSummary: GitDiffSummary | null;
  busy: boolean;
  onApprove: (note: string) => Promise<void>;
  onAdjust: (feedback: string) => Promise<void>;
  onResumeFlaw: (note: string, action: "continue" | "replan") => Promise<void>;
  onRefreshDiff: () => Promise<void>;
}

export function CritiqueDrawer({
  run,
  critiques,
  decisions,
  events,
  diffSummary,
  busy,
  onApprove,
  onAdjust,
  onResumeFlaw,
  onRefreshDiff,
}: CritiqueDrawerProps) {
  const [feedback, setFeedback] = useState("");
  const [showAdjust, setShowAdjust] = useState(false);
  const [flawNote, setFlawNote] = useState(
    "Aprovado manter campo `version >= 2` com fallback de migração explícita."
  );
  const [openTab, setOpenTab] = useState<"none" | "diff" | "logs">("none");

  const risks = critiques.filter((c) => c.kind === "risk");
  const tradeoffs = critiques.filter((c) => c.kind === "tradeoff");
  const unverified = critiques.filter((c) => c.kind === "unverified");
  const objections = critiques.filter(
    (c) => c.kind === "premise_flaw" || c.kind === "objection"
  );

  const toggleTab = async (tab: "diff" | "logs") => {
    if (openTab === tab) {
      setOpenTab("none");
      return;
    }
    setOpenTab(tab);
    if (tab === "diff" && run) {
      await onRefreshDiff();
    }
  };

  return (
    <section className="tide-panel flex flex-col rounded-2xl p-6 min-h-[480px] space-y-6">
      {/* 1. Highlighted Critique & Premises Block */}
      <div>
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-2">
            <ShieldAlert className="h-4 w-4 text-tide-amber" />
            <h2 className="text-sm font-semibold uppercase tracking-wider text-tide-glacial">
              Crítica &amp; Premissas
            </h2>
          </div>
          <div className="flex items-center gap-2 text-[11px] font-mono">
            <span className="rounded-full border border-tide-amber/30 bg-tide-amber/10 px-2.5 py-0.5 text-tide-amber">
              {unverified.length} [NÃO VERIFICADO]
            </span>
            <span className="rounded-full border border-tide-light/15 bg-elevated px-2.5 py-0.5 text-slate-300">
              {objections.length} objeções
            </span>
          </div>
        </div>

        {/* Flaw Pause Intervention Card (flag_premise_flaw) */}
        <AnimatePresence>
          {run?.status === "paused_flaw" && (
            <motion.div
              initial={{ opacity: 0, y: -8 }}
              animate={{ opacity: 1, y: 0 }}
              exit={{ opacity: 0, y: -8 }}
              transition={CALM_SPRING}
              className="mt-4 rounded-xl border border-tide-amber/40 bg-tide-amber/10 p-4 shadow-amberGlow space-y-3"
            >
              <div className="flex items-center gap-2 text-xs font-semibold text-tide-amber">
                <AlertTriangle className="h-4 w-4" />
                Execução pausada via `flag_premise_flaw` — Decisão humana necessária
              </div>
              <p className="text-xs text-slate-200 leading-relaxed">
                {run.last_error ||
                  "O executor encontrou uma contradição real no código e interrompeu a etapa antes de improvisar."}
              </p>
              <textarea
                rows={2}
                value={flawNote}
                onChange={(e) => setFlawNote(e.target.value)}
                placeholder="Informe como o agente deve resolver a premissa quebrada..."
                className="w-full rounded-lg border border-tide-amber/30 bg-abyss/80 px-3 py-2 text-xs text-slate-100 placeholder:text-slate-500 focus:outline-none focus:border-tide-amber"
              />
              <div className="flex flex-wrap items-center gap-2">
                <button
                  type="button"
                  disabled={busy || !flawNote.trim()}
                  onClick={() => onResumeFlaw(flawNote.trim(), "continue")}
                  className="inline-flex items-center gap-1.5 rounded-xl bg-tide-amber/20 border border-tide-amber/45 px-4 py-2 text-xs font-semibold text-tide-amber hover:bg-tide-amber/30 transition-colors disabled:opacity-50"
                >
                  <Play className="h-3.5 w-3.5" />
                  Registrar Decisão &amp; Retomar
                </button>
                <button
                  type="button"
                  disabled={busy || !flawNote.trim()}
                  onClick={() => onResumeFlaw(flawNote.trim(), "replan")}
                  className="inline-flex items-center gap-1.5 rounded-xl border border-tide-light/20 bg-elevated px-3.5 py-2 text-xs font-medium text-slate-200 hover:bg-elevated/80 transition-colors disabled:opacity-50"
                >
                  <RotateCcw className="h-3.5 w-3.5" />
                  Replanejar
                </button>
              </div>
            </motion.div>
          )}
        </AnimatePresence>

        {/* Structured Critique Groups */}
        {critiques.length === 0 ? (
          <div className="mt-4 rounded-xl border border-dashed border-tide-light/10 bg-abyss/40 p-5 text-xs text-slate-500">
            O Critique Gate exige que todo plano exponha Riscos, Trade-offs e itens{" "}
            <span className="font-mono text-tide-amber">[NÃO VERIFICADO]</span> antes de
            liberar sua aprovação.
          </div>
        ) : (
          <div className="mt-4 space-y-3 max-h-[300px] overflow-y-auto pr-1">
            {objections.length > 0 && (
              <div className="rounded-xl border border-tide-amber/30 bg-tide-amber/5 p-3.5 space-y-2">
                <div className="text-[11px] font-semibold uppercase tracking-wide text-tide-amber">
                  Objeções &amp; Premissas Contestadas
                </div>
                {objections.map((c) => (
                  <div
                    key={c.id}
                    className="flex items-start justify-between gap-2 text-xs text-slate-200"
                  >
                    <span className="leading-relaxed">{c.content}</span>
                    <span className="shrink-0 rounded bg-abyss/80 px-1.5 py-0.5 font-mono text-[10px] text-tide-amber">
                      {c.source_stage === "executor_flaw" ? "flag_flaw" : c.provider}
                    </span>
                  </div>
                ))}
              </div>
            )}

            {unverified.length > 0 && (
              <div className="rounded-xl border border-tide-amber/25 bg-abyss/60 p-3.5 space-y-2">
                <div className="text-[11px] font-semibold uppercase tracking-wide text-tide-amber">
                  Itens [NÃO VERIFICADO]
                </div>
                <div className="space-y-1.5">
                  {unverified.map((c) => (
                    <div key={c.id} className="flex items-start gap-2 text-xs text-slate-200">
                      <span className="mt-0.5 shrink-0 rounded border border-tide-amber/40 bg-tide-amber/15 px-1.5 py-0.5 font-mono text-[10px] text-tide-amber">
                        [NÃO VERIFICADO]
                      </span>
                      <span className="leading-relaxed">
                        {c.content.replace(/\[N[ÃA]O\s+VERIFICADO\]/gi, "").trim()}
                      </span>
                    </div>
                  ))}
                </div>
              </div>
            )}

            <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
              {risks.length > 0 && (
                <div className="rounded-xl border border-tide-light/10 bg-elevated/60 p-3.5 space-y-2">
                  <div className="flex items-center gap-1.5 text-[11px] font-semibold uppercase tracking-wide text-tide-light">
                    <AlertTriangle className="h-3.5 w-3.5" /> Riscos
                  </div>
                  <ul className="space-y-1.5 text-xs text-slate-300 leading-relaxed list-disc pl-4">
                    {risks.map((c) => (
                      <li key={c.id}>{c.content}</li>
                    ))}
                  </ul>
                </div>
              )}

              {tradeoffs.length > 0 && (
                <div className="rounded-xl border border-tide-light/10 bg-elevated/60 p-3.5 space-y-2">
                  <div className="flex items-center gap-1.5 text-[11px] font-semibold uppercase tracking-wide text-tide-glacial">
                    <Scale className="h-3.5 w-3.5" /> Trade-offs
                  </div>
                  <ul className="space-y-1.5 text-xs text-slate-300 leading-relaxed list-disc pl-4">
                    {tradeoffs.map((c) => (
                      <li key={c.id}>{c.content}</li>
                    ))}
                  </ul>
                </div>
              )}
            </div>
          </div>
        )}

        {/* User Approval Gate Controls */}
        {run?.status === "awaiting_approval" && (
          <motion.div
            initial={{ opacity: 0, y: 6 }}
            animate={{ opacity: 1, y: 0 }}
            transition={CALM_SPRING}
            className="mt-4 rounded-xl border border-tide-ready/30 bg-tide-ready/5 p-4 space-y-3"
          >
            <div className="flex flex-wrap items-center justify-between gap-2">
              <span className="text-xs font-medium text-tide-ready">
                Critique Gate aprovado · Pronto para executar checkpoints
              </span>
              <div className="flex items-center gap-2">
                <button
                  type="button"
                  disabled={busy}
                  onClick={() => setShowAdjust((v) => !v)}
                  className="rounded-xl border border-tide-light/20 bg-elevated px-3.5 py-2 text-xs font-medium text-slate-200 hover:bg-elevated/80 transition-colors"
                >
                  Ajustar Plano
                </button>
                <button
                  type="button"
                  disabled={busy}
                  onClick={() => onApprove(feedback)}
                  className="inline-flex items-center gap-1.5 rounded-xl bg-tide-action/25 border border-tide-action/50 px-4 py-2 text-xs font-semibold text-tide-glacial shadow-tideGlow hover:bg-tide-action/35 transition-colors disabled:opacity-50"
                >
                  <Check className="h-3.5 w-3.5" />
                  Aprovar &amp; Executar
                </button>
              </div>
            </div>

            {showAdjust && (
              <div className="flex gap-2">
                <input
                  type="text"
                  value={feedback}
                  onChange={(e) => setFeedback(e.target.value)}
                  placeholder="Descreva o ajuste desejado no plano..."
                  className="flex-1 rounded-lg border border-tide-light/15 bg-abyss/80 px-3 py-2 text-xs text-slate-100 placeholder:text-slate-500 focus:outline-none focus:border-tide-action"
                />
                <button
                  type="button"
                  disabled={busy || !feedback.trim()}
                  onClick={async () => {
                    await onAdjust(feedback.trim());
                    setFeedback("");
                    setShowAdjust(false);
                  }}
                  className="rounded-lg border border-tide-light/30 bg-tide-light/15 px-3 py-2 text-xs font-medium text-tide-glacial hover:bg-tide-light/25 disabled:opacity-50"
                >
                  Replanejar
                </button>
              </div>
            )}
          </motion.div>
        )}
      </div>

      {/* 2. Active Handoff MCP Decisions */}
      <div className="border-t border-tide-light/10 pt-5">
        <div className="flex items-center justify-between">
          <div className="flex items-center gap-2">
            <BookmarkCheck className="h-4 w-4 text-tide-ready" />
            <h3 className="text-xs font-semibold uppercase tracking-wider text-slate-300">
              Decisões Ativas (Handoff MCP)
            </h3>
          </div>
          <span className="font-mono text-[11px] text-slate-500">
            {decisions.length} registradas
          </span>
        </div>

        <div className="mt-3 space-y-2 max-h-[150px] overflow-y-auto pr-1">
          {decisions.length === 0 ? (
            <p className="text-xs text-slate-500">
              Nenhuma decisão registrada ainda. Decisões salvas aqui sobrevivem ao failover entre provedores.
            </p>
          ) : (
            decisions.map((d) => (
              <div
                key={d.id}
                className="rounded-xl border border-tide-light/10 bg-abyss/60 px-3.5 py-2.5"
              >
                <div className="flex items-center justify-between gap-2">
                  <span className="text-xs font-semibold text-slate-200">{d.topic}</span>
                  <span className="rounded bg-elevated px-1.5 py-0.5 font-mono text-[10px] text-tide-light">
                    {d.provider}
                  </span>
                </div>
                <p className="mt-1 text-xs text-slate-400 leading-relaxed">{d.rationale}</p>
              </div>
            ))
          )}
        </div>
      </div>

      {/* 3. On-Demand Collapsible Tabs: Git Diff & Compressed Logs */}
      <div className="mt-auto border-t border-tide-light/10 pt-4">
        <div className="flex items-center gap-2">
          <button
            type="button"
            onClick={() => toggleTab("diff")}
            className={`inline-flex items-center gap-1.5 rounded-xl border px-3 py-1.5 text-xs font-medium transition-colors ${
              openTab === "diff"
                ? "border-tide-light/30 bg-tide-light/10 text-tide-glacial"
                : "border-tide-light/10 bg-abyss/60 text-slate-400 hover:text-slate-200"
            }`}
          >
            <FileDiff className="h-3.5 w-3.5" />
            Git Diff
            <ChevronDown
              className={`h-3 w-3 transition-transform ${
                openTab === "diff" ? "rotate-180" : ""
              }`}
            />
          </button>

          <button
            type="button"
            onClick={() => toggleTab("logs")}
            className={`inline-flex items-center gap-1.5 rounded-xl border px-3 py-1.5 text-xs font-medium transition-colors ${
              openTab === "logs"
                ? "border-tide-light/30 bg-tide-light/10 text-tide-glacial"
                : "border-tide-light/10 bg-abyss/60 text-slate-400 hover:text-slate-200"
            }`}
          >
            <TerminalSquare className="h-3.5 w-3.5" />
            Logs Comprimidos ({events.length})
            <ChevronDown
              className={`h-3 w-3 transition-transform ${
                openTab === "logs" ? "rotate-180" : ""
              }`}
            />
          </button>
        </div>

        <AnimatePresence>
          {openTab === "diff" && (
            <motion.div
              initial={{ height: 0, opacity: 0 }}
              animate={{ height: "auto", opacity: 1 }}
              exit={{ height: 0, opacity: 0 }}
              transition={CALM_SPRING}
              className="overflow-hidden"
            >
              <div className="mt-3 rounded-xl border border-tide-light/10 bg-abyss/85 p-3.5 font-mono text-[11px] text-slate-300 max-h-56 overflow-auto">
                {!diffSummary ? (
                  <span className="text-slate-500">Carregando status Git...</span>
                ) : !diffSummary.is_git_repo ? (
                  <span className="text-slate-500">
                    Diretório alvo ainda não é um repositório Git.
                  </span>
                ) : (
                  <div className="space-y-2">
                    {diffSummary.stashes.length > 0 && (
                      <div className="text-tide-light flex items-center gap-1.5">
                        <GitBranch className="h-3.5 w-3.5" />
                        Stashes: {diffSummary.stashes.join(" | ")}
                      </div>
                    )}
                    <pre className="whitespace-pre-wrap text-slate-300">
                      {diffSummary.diff || diffSummary.status || "Árvore de trabalho limpa."}
                    </pre>
                  </div>
                )}
              </div>
            </motion.div>
          )}

          {openTab === "logs" && (
            <motion.div
              initial={{ height: 0, opacity: 0 }}
              animate={{ height: "auto", opacity: 1 }}
              exit={{ height: 0, opacity: 0 }}
              transition={CALM_SPRING}
              className="overflow-hidden"
            >
              <div className="mt-3 rounded-xl border border-tide-light/10 bg-abyss/85 p-3.5 font-mono text-[11px] max-h-56 overflow-auto space-y-1.5">
                {events.length === 0 ? (
                  <span className="text-slate-500">Sem eventos registrados nesta sessão.</span>
                ) : (
                  events.slice(-40).map((e) => (
                    <div key={e.id} className="flex gap-2 text-slate-300">
                      <span className="text-tide-light shrink-0">{e.event_type}</span>
                      {e.provider && (
                        <span className="text-tide-ready shrink-0">[{e.provider}]</span>
                      )}
                      <span className="text-slate-400 truncate">
                        {JSON.stringify(e.payload)}
                      </span>
                    </div>
                  ))
                )}
              </div>
            </motion.div>
          )}
        </AnimatePresence>
      </div>
    </section>
  );
}
