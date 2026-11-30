import { memo, useEffect, useRef, useState } from "react";
import { AnimatePresence, motion } from "framer-motion";
import {
  AlertTriangle,
  ArrowUpRight,
  Check,
  CheckCircle2,
  ChevronDown,
  Circle,
  FileDiff,
  GitCommit,
  Loader2,
  PauseCircle,
  Play,
  RotateCcw,
  ShieldAlert,
  Shuffle,
  Square,
  TerminalSquare,
  Waves,
} from "lucide-react";
import type { GitDiffSummary, RunSnapshot } from "../types";

const CALM_SPRING = { type: "spring" as const, stiffness: 140, damping: 26, mass: 0.9 };

interface InlineOrchestratorCardProps {
  snapshot: RunSnapshot;
  diffSummary: GitDiffSummary | null;
  busy: boolean;
  replanning?: boolean;
  liveActivity?: string;
  onApprove: (note: string) => Promise<void>;
  onAdjust: (feedback: string) => Promise<void>;
  onResumeFlaw: (note: string, action: "continue" | "replan") => Promise<void>;
  onPause: () => Promise<void>;
  onResume: () => Promise<void>;
  onFailover: () => Promise<void>;
  onRefreshDiff: () => Promise<void>;
}

export const InlineOrchestratorCard = memo(function InlineOrchestratorCard({
  snapshot,
  diffSummary,
  busy,
  replanning = false,
  liveActivity = "",
  onApprove,
  onAdjust,
  onResumeFlaw,
  onPause,
  onResume,
  onFailover,
  onRefreshDiff,
}: InlineOrchestratorCardProps) {
  const { run, checkpoints, critiques, decisions, events } = snapshot;
  const storageKey = `agent-tide:run-collapsed:${run.id}`;
  const [collapsed, setCollapsed] = useState(() => {
    if (run.status === "awaiting_approval" || run.status === "paused_flaw") return false;
    return window.localStorage.getItem(storageKey) === "1";
  });
  const prevStateRef = useRef<{ status: string; updatedAt: string }>({
    status: run.status,
    updatedAt: run.updated_at,
  });

  // Automatically reveal the card whenever a plan/replan finishes awaiting approval or needs a flaw decision
  useEffect(() => {
    const prev = prevStateRef.current;
    const statusChanged = prev.status !== run.status;
    const replanUpdated =
      run.status === "awaiting_approval" && prev.updatedAt !== run.updated_at;
    prevStateRef.current = { status: run.status, updatedAt: run.updated_at };
    if (
      (statusChanged && (run.status === "awaiting_approval" || run.status === "paused_flaw")) ||
      replanUpdated
    ) {
      setCollapsed(false);
      window.localStorage.removeItem(storageKey);
    }
  }, [run.status, run.updated_at, storageKey]);
  const [showCritiqueDetails, setShowCritiqueDetails] = useState(true);
  const [showAdjust, setShowAdjust] = useState(false);
  const [feedback, setFeedback] = useState("");
  const [flawNote, setFlawNote] = useState(
    "Manter validação `version >= 2` com adaptador de compatibilidade explícito."
  );
  const [openDrawer, setOpenDrawer] = useState<"none" | "decisions" | "diff" | "logs">("none");

  const total = checkpoints.length;
  const completed = checkpoints.filter((c) => c.status === "completed").length;
  const pct = total > 0 ? Math.round((completed / total) * 100) : 0;

  const unverified = critiques.filter((c) => c.kind === "unverified");
  const objections = critiques.filter((c) => c.kind === "premise_flaw" || c.kind === "objection");
  const risks = critiques.filter((c) => c.kind === "risk");
  const tradeoffs = critiques.filter((c) => c.kind === "tradeoff");

  const isRunning = run.status === "executing" || run.status === "failover";
  const isPlanning =
    replanning ||
    run.status === "planning" ||
    run.status === "critique_gate" ||
    run.status === "cross_review";
  const canResume =
    (run.status === "paused" || run.status === "failed") &&
    checkpoints.length > 0 &&
    !replanning;

  const latestLogMessage = (() => {
    if (liveActivity) return liveActivity;
    for (let i = events.length - 1; i >= 0; i--) {
      const ev = events[i];
      if (ev.event_type === "checkpoint.log" && typeof ev.payload?.message === "string") {
        return ev.payload.message;
      }
      if (ev.event_type === "checkpoint.started" && typeof ev.payload?.title === "string") {
        return `Checkpoint #${ev.payload.seq ?? ""}: ${ev.payload.title}`;
      }
    }
    return "";
  })();

  const statusHeadline = isPlanning
    ? liveActivity ||
      (replanning
        ? "Atualizando plano com sua mensagem..."
        : run.status === "cross_review"
        ? `Revisão cruzada em ${run.active_provider ?? "outro provedor"}...`
        : run.status === "critique_gate"
        ? "Validando premissas no Critique Gate..."
        : "Planejando checkpoints e premissas...")
    : run.status === "awaiting_approval"
    ? "Plano validado no Critique Gate · Aguardando sua aprovação"
    : run.status === "paused_flaw"
    ? "Pausado: contradição detectada no código"
    : run.status === "completed"
    ? `Concluído · ${completed}/${total} checkpoints`
    : run.status === "failed"
    ? `Falhou · ${completed}/${total} checkpoints`
    : run.status === "paused"
    ? `Pausado · ${completed}/${total} checkpoints`
    : `Ativo em ${run.active_provider ?? "—"} · ${completed}/${total} checkpoints`;

  const toggleDrawer = async (tab: "decisions" | "diff" | "logs") => {
    if (openDrawer === tab) {
      setOpenDrawer("none");
      return;
    }
    setOpenDrawer(tab);
    if (tab === "diff") await onRefreshDiff();
  };

  return (
    <motion.div
      initial={{ opacity: 0, y: 10 }}
      animate={{ opacity: 1, y: 0 }}
      transition={CALM_SPRING}
      className="rounded-2xl border border-tide-light/18 bg-[linear-gradient(180deg,rgba(15,25,42,0.94),rgba(11,19,31,0.97))] shadow-[inset_0_1px_0_rgba(186,230,253,0.06),0_20px_50px_-15px_rgba(0,0,0,0.72)] overflow-hidden"
    >
      {/* Compact Header */}
      <div className="flex flex-wrap items-center justify-between gap-3 border-b border-tide-light/10 px-5 py-3.5 bg-elevated/40">
        <div className="flex items-center gap-2.5 min-w-0 flex-1">
          <div className="flex h-7 w-7 shrink-0 items-center justify-center rounded-lg bg-tide-action/15 text-tide-light">
            {isPlanning || isRunning ? (
              <Loader2 className="h-3.5 w-3.5 animate-spin" />
            ) : (
              <Waves className="h-3.5 w-3.5" />
            )}
          </div>
          <div className="min-w-0">
            <div className="flex items-center gap-2">
              <span className="text-xs font-semibold text-slate-100">
                Orquestrador · {run.mode === "power" ? "Máximo" : run.mode === "eco" ? "Eco" : "Padrão"}
              </span>
              {run.dry_run && (
                <span className="rounded-full border border-tide-amber/30 bg-tide-amber/10 px-2 py-0.5 text-[10px] text-tide-amber">
                  Simulação
                </span>
              )}
            </div>
            <div className="truncate text-[11px] text-slate-400">
              {statusHeadline}
            </div>
          </div>
        </div>

        <div className="flex items-center gap-2 shrink-0">
          {(isRunning || isPlanning) && (
            <button
              type="button"
              onClick={() => void onPause()}
              className="inline-flex items-center gap-1.5 rounded-lg border border-rose-400/35 bg-rose-500/15 px-2.5 py-1.5 text-[11px] font-medium text-rose-200 hover:bg-rose-500/25 hover:text-white transition-colors"
            >
              <Square className="h-2.5 w-2.5 fill-current" /> Parar
            </button>
          )}
          {isRunning && (
            <button
              type="button"
              onClick={() => void onFailover()}
              className="inline-flex items-center gap-1 rounded-lg border border-tide-light/15 bg-abyss/70 px-2.5 py-1.5 text-[11px] text-tide-light hover:bg-elevated"
            >
              <Shuffle className="h-3 w-3" /> Trocar assinatura
            </button>
          )}
          {canResume && (
            <button
              type="button"
              disabled={busy}
              onClick={() => void onResume()}
              className="inline-flex items-center gap-1.5 rounded-lg border border-tide-ready/40 bg-tide-ready/15 px-2.5 py-1.5 text-[11px] font-semibold text-tide-ready hover:bg-tide-ready/25 transition-colors disabled:opacity-50"
            >
              <Play className="h-3 w-3 fill-current" /> Retomar
            </button>
          )}
          <span className="font-mono text-xs text-tide-light">{pct}%</span>
          <button
            type="button"
            aria-expanded={!collapsed}
            aria-controls={`run-details-${run.id}`}
            onClick={() => {
              window.localStorage.setItem(storageKey, collapsed ? "0" : "1");
              setCollapsed(!collapsed);
            }}
            className="inline-flex items-center gap-1 rounded-lg px-2 py-1 text-[11px] text-slate-300 hover:bg-elevated"
          >
            <ChevronDown className={`h-3.5 w-3.5 ${collapsed ? "" : "rotate-180"}`} />
            {collapsed ? "Expandir" : "Minimizar"}
          </button>
        </div>
      </div>

      {/* Slim Progress Line */}
      <div className="relative h-1 w-full overflow-hidden bg-abyss">
        {isPlanning ? (
          <motion.div
            className="absolute inset-y-0 w-1/2 rounded-full"
            style={{
              background: "linear-gradient(90deg, transparent, #38BDF8, #5EEAD4, transparent)",
            }}
            animate={{ x: ["-100%", "220%"] }}
            transition={{ duration: 1.4, repeat: Infinity, ease: "easeInOut" }}
          />
        ) : (
          <motion.div
            className="h-full"
            style={{
              background:
                run.status === "paused_flaw"
                  ? "linear-gradient(90deg, #FCD34D, #7DD3FC)"
                  : "linear-gradient(90deg, #38BDF8, #5EEAD4)",
            }}
            initial={{ width: 0 }}
            animate={{ width: `${pct}%` }}
            transition={CALM_SPRING}
          />
        )}
      </div>

      {isRunning && latestLogMessage && (
        <div className="flex items-center gap-2 border-b border-tide-light/10 bg-abyss/55 px-5 py-2 text-[11px] text-slate-300">
          <span className="h-1.5 w-1.5 shrink-0 rounded-full bg-tide-ready animate-pulse" />
          <span className="truncate font-mono text-[10.5px] text-tide-glacial">
            {latestLogMessage}
          </span>
        </div>
      )}

      <div id={`run-details-${run.id}`} hidden={collapsed} className="p-5 space-y-4">
        {run.status === "paused" && checkpoints.length > 0 && !replanning && (
          <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-tide-light/20 bg-tide-action/10 px-4 py-3 text-xs text-slate-200">
            <span>
              Execução pausada em <span className="font-mono text-tide-light">{completed}/{total}</span> checkpoints. Envie outra mensagem abaixo para ajustar o rumo e continuar de onde parou, ou clique em Retomar.
            </span>
          </div>
        )}
        {/* Human Decision Box when paused by flag_premise_flaw */}
        {run.status === "paused_flaw" && (
          <div className="rounded-xl border border-tide-amber/35 bg-tide-amber/10 p-4 space-y-3">
            <div className="flex items-center gap-2 text-xs font-semibold text-tide-amber">
              <AlertTriangle className="h-4 w-4" />
              Premissa quebrada detectada — sua decisão é necessária
            </div>
            <p className="text-xs text-slate-200 leading-relaxed">{run.last_error}</p>
            <textarea
              rows={2}
              value={flawNote}
              onChange={(e) => setFlawNote(e.target.value)}
              className="w-full rounded-xl border border-tide-amber/30 bg-abyss/80 px-3 py-2 text-xs text-slate-100 focus:outline-none focus:border-tide-amber"
            />
            <div className="flex flex-wrap gap-2">
              <button
                type="button"
                disabled={busy || !flawNote.trim()}
                onClick={() => void onResumeFlaw(flawNote.trim(), "continue")}
                className="inline-flex items-center gap-1.5 rounded-xl bg-tide-amber/20 border border-tide-amber/45 px-4 py-2 text-xs font-semibold text-tide-amber hover:bg-tide-amber/30 disabled:opacity-50"
              >
                <Play className="h-3.5 w-3.5" />
                Resolver e Continuar
              </button>
              <button
                type="button"
                disabled={busy || !flawNote.trim()}
                onClick={() => void onResumeFlaw(flawNote.trim(), "replan")}
                className="inline-flex items-center gap-1.5 rounded-xl border border-tide-light/15 bg-elevated px-3.5 py-2 text-xs text-slate-200 hover:bg-elevated/80 disabled:opacity-50"
              >
                <RotateCcw className="h-3.5 w-3.5" />
                Replanejar
              </button>
            </div>
          </div>
        )}

        {/* Compact Checkpoints Checklist */}
        <div className="space-y-2">
          {checkpoints.map((cp) => (
            <div
              key={cp.id}
              className={`flex items-start justify-between gap-3 rounded-xl border px-3.5 py-2.5 text-xs ${
                cp.status === "paused_flaw"
                  ? "border-tide-amber/35 bg-tide-amber/5"
                  : cp.status === "running"
                  ? "border-tide-action/35 bg-elevated/80"
                  : "border-tide-light/10 bg-abyss/55"
              }`}
            >
              <div className="flex items-start gap-2.5 min-w-0">
                <div className="mt-0.5 shrink-0">
                  {cp.status === "completed" ? (
                    <CheckCircle2 className="h-4 w-4 text-tide-ready" />
                  ) : cp.status === "running" ? (
                    <Loader2 className="h-4 w-4 text-tide-action animate-spin" />
                  ) : cp.status === "escalated" ? (
                    <ArrowUpRight className="h-4 w-4 text-tide-amber" />
                  ) : cp.status === "paused_flaw" ? (
                    <PauseCircle className="h-4 w-4 text-tide-amber" />
                  ) : (
                    <Circle className="h-4 w-4 text-slate-600" />
                  )}
                </div>
                <div className="min-w-0">
                  <div className="font-medium text-slate-100">
                    <span className="font-mono text-slate-500 mr-1.5">#{cp.seq}</span>
                    {cp.title}
                  </div>
                  {cp.summary && (
                    <div className="mt-1 text-[11px] text-slate-400">{cp.summary}</div>
                  )}
                </div>
              </div>

              <div className="flex items-center gap-1.5 shrink-0 font-mono text-[10px]">
                {cp.model_tier === "escalation" && (
                  <span className="rounded-full border border-tide-amber/35 bg-tide-amber/15 px-2 py-0.5 text-tide-amber">
                    Escalado
                  </span>
                )}
                {cp.provider && (
                  <span className="rounded-md border border-tide-light/10 bg-surface px-2 py-0.5 text-slate-300">
                    {cp.provider}
                  </span>
                )}
                {cp.commit_sha && (
                  <span className="inline-flex items-center gap-1 rounded-md border border-tide-ready/25 bg-tide-ready/10 px-1.5 py-0.5 text-tide-ready">
                    <GitCommit className="h-2.5 w-2.5" />
                    {cp.commit_sha}
                  </span>
                )}
              </div>
            </div>
          ))}
        </div>

        {/* Collapsible Critique & Premises Summary */}
        {critiques.length > 0 && (
          <div className="rounded-xl border border-tide-light/10 bg-abyss/50 overflow-hidden">
            <button
              type="button"
              onClick={() => setShowCritiqueDetails((v) => !v)}
              className="flex w-full items-center justify-between px-3.5 py-2.5 text-xs hover:bg-elevated/40 transition-colors"
            >
              <span className="inline-flex items-center gap-2 font-medium text-slate-200">
                <ShieldAlert className="h-3.5 w-3.5 text-tide-amber" />
                Crítica &amp; Premissas
                <span className="font-mono text-[10px] text-tide-amber">
                  {unverified.length} não verificados · {objections.length} objeções
                </span>
              </span>
              <ChevronDown
                className={`h-3.5 w-3.5 text-slate-400 transition-transform ${
                  showCritiqueDetails ? "rotate-180" : ""
                }`}
              />
            </button>

            <AnimatePresence>
              {showCritiqueDetails && (
                <motion.div
                  initial={{ height: 0, opacity: 0 }}
                  animate={{ height: "auto", opacity: 1 }}
                  exit={{ height: 0, opacity: 0 }}
                  className="overflow-hidden border-t border-tide-light/10 px-3.5 py-3 space-y-2.5 text-xs"
                >
                  {objections.map((o) => (
                    <div
                      key={o.id}
                      className="rounded-lg border border-tide-amber/25 bg-tide-amber/5 px-3 py-2 text-slate-200"
                    >
                      <span className="font-mono text-[10px] text-tide-amber mr-2">OBJEÇÃO</span>
                      {o.content}
                    </div>
                  ))}
                  {unverified.map((u) => (
                    <div key={u.id} className="flex items-start gap-2 text-slate-300">
                      <span className="mt-0.5 shrink-0 rounded bg-tide-amber/15 border border-tide-amber/30 px-1.5 py-0.5 font-mono text-[9px] text-tide-amber">
                        NÃO VERIFICADO
                      </span>
                      <span>{u.content.replace(/\[N[ÃA]O\s+VERIFICADO\]/gi, "").trim()}</span>
                    </div>
                  ))}
                  {(risks.length > 0 || tradeoffs.length > 0) && (
                    <div className="grid grid-cols-1 gap-2 sm:grid-cols-2 pt-1 text-[11px] text-slate-400">
                      {risks.length > 0 && (
                        <div>
                          <div className="font-semibold text-tide-light mb-1">Riscos</div>
                          <ul className="list-disc pl-4 space-y-1">
                            {risks.map((r) => (
                              <li key={r.id}>{r.content}</li>
                            ))}
                          </ul>
                        </div>
                      )}
                      {tradeoffs.length > 0 && (
                        <div>
                          <div className="font-semibold text-tide-glacial mb-1">Trade-offs</div>
                          <ul className="list-disc pl-4 space-y-1">
                            {tradeoffs.map((t) => (
                              <li key={t.id}>{t.content}</li>
                            ))}
                          </ul>
                        </div>
                      )}
                    </div>
                  )}
                </motion.div>
              )}
            </AnimatePresence>
          </div>
        )}

        {/* Approval Action Bar */}
        {run.status === "awaiting_approval" && !replanning && (
          <div className="space-y-2.5 pt-1">
            <div className="flex flex-wrap items-center justify-end gap-2">
              <button
                type="button"
                disabled={busy}
                onClick={() => setShowAdjust((v) => !v)}
                className="rounded-xl border border-tide-light/15 bg-elevated px-3.5 py-2 text-xs font-medium text-slate-200 hover:bg-elevated/80 transition-colors"
              >
                Ajustar plano
              </button>
              <button
                type="button"
                disabled={busy}
                onClick={() => void onApprove(feedback)}
                className="inline-flex items-center gap-1.5 rounded-xl bg-tide-action/25 border border-tide-action/50 px-4 py-2 text-xs font-semibold text-tide-glacial shadow-tideGlow hover:bg-tide-action/35 transition-colors disabled:opacity-50"
              >
                <Check className="h-3.5 w-3.5" />
                Aprovar e Executar
              </button>
            </div>

            {showAdjust && (
              <div className="flex gap-2">
                <input
                  type="text"
                  value={feedback}
                  onChange={(e) => setFeedback(e.target.value)}
                  placeholder="O que deseja ajustar no plano?"
                  className="flex-1 rounded-xl border border-tide-light/15 bg-abyss/80 px-3 py-2 text-xs text-slate-100 placeholder:text-slate-500 focus:outline-none focus:border-tide-action"
                />
                <button
                  type="button"
                  disabled={busy || !feedback.trim()}
                  onClick={async () => {
                    await onAdjust(feedback.trim());
                    setFeedback("");
                    setShowAdjust(false);
                  }}
                  className="rounded-xl border border-tide-light/25 bg-tide-light/15 px-3.5 py-2 text-xs font-medium text-tide-glacial"
                >
                  Replanejar
                </button>
              </div>
            )}
          </div>
        )}

        {/* Progressive Disclosure Technical Details (Hidden by default -> Zero Clutter!) */}
        <div className="flex flex-wrap items-center gap-2 pt-2 border-t border-tide-light/10">
          <button
            type="button"
            onClick={() => void toggleDrawer("decisions")}
            className={`rounded-lg px-2.5 py-1 text-[11px] transition-colors ${
              openDrawer === "decisions"
                ? "bg-elevated text-tide-glacial"
                : "text-slate-400 hover:text-slate-200"
            }`}
          >
            Decisões ({decisions.length})
          </button>
          <button
            type="button"
            onClick={() => void toggleDrawer("diff")}
            className={`inline-flex items-center gap-1 rounded-lg px-2.5 py-1 text-[11px] transition-colors ${
              openDrawer === "diff"
                ? "bg-elevated text-tide-glacial"
                : "text-slate-400 hover:text-slate-200"
            }`}
          >
            <FileDiff className="h-3 w-3" /> Diff Git
          </button>
          <button
            type="button"
            onClick={() => void toggleDrawer("logs")}
            className={`inline-flex items-center gap-1 rounded-lg px-2.5 py-1 text-[11px] transition-colors ${
              openDrawer === "logs"
                ? "bg-elevated text-tide-glacial"
                : "text-slate-400 hover:text-slate-200"
            }`}
          >
            <TerminalSquare className="h-3 w-3" /> Logs ({events.length})
          </button>
        </div>

        {openDrawer === "decisions" && (
          <div className="rounded-xl border border-tide-light/10 bg-abyss/80 p-3 space-y-2 text-xs max-h-44 overflow-auto">
            {decisions.length === 0 ? (
              <span className="text-slate-500">Nenhuma decisão registrada ainda.</span>
            ) : (
              decisions.map((d) => (
                <div key={d.id}>
                  <span className="font-semibold text-slate-200">{d.topic}</span>{" "}
                  <span className="font-mono text-[10px] text-tide-light">({d.provider})</span>
                  <div className="text-[11px] text-slate-400">{d.rationale}</div>
                </div>
              ))
            )}
          </div>
        )}

        {openDrawer === "diff" && (
          <pre className="rounded-xl border border-tide-light/10 bg-abyss/80 p-3 font-mono text-[11px] text-slate-300 max-h-48 overflow-auto whitespace-pre-wrap">
            {diffSummary
              ? diffSummary.diff || diffSummary.status || "Árvore Git limpa."
              : "Carregando diff..."}
          </pre>
        )}

        {openDrawer === "logs" && (
          <div className="rounded-xl border border-tide-light/10 bg-abyss/80 p-3 font-mono text-[10px] text-slate-400 max-h-48 overflow-auto space-y-1">
            {events.slice(-30).map((e) => (
              <div key={e.id} className="truncate">
                <span className="text-tide-light">{e.event_type}</span>{" "}
                {e.provider && <span className="text-tide-ready">[{e.provider}]</span>}{" "}
                <span>{JSON.stringify(e.payload)}</span>
              </div>
            ))}
          </div>
        )}
      </div>
    </motion.div>
  );
});
