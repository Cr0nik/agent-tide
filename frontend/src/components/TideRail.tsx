import { useEffect, useState } from "react";
import { AnimatePresence, Reorder, motion } from "framer-motion";
import {
  AlertCircle,
  CheckCircle2,
  Clock,
  Copy,
  FolderOpen,
  GripVertical,
  LockOpen,
  MinusCircle,
  RefreshCw,
  ShieldCheck,
  Sparkles,
  Terminal,
  Waves,
  X,
  Zap,
} from "lucide-react";
import type {
  EconomyItemStatus,
  ExecutionMode,
  ProviderInfo,
  RunStatus,
} from "../types";
import { getWaveStatusLabel } from "./WaveCanvas";

const CALM_SPRING = { type: "spring" as const, stiffness: 120, damping: 24, mass: 0.9 };

interface TideRailProps {
  providers: ProviderInfo[];
  sseConnected: boolean;
  runStatus: RunStatus;
  mode: ExecutionMode;
  crossReview: boolean;
  dryRun: boolean;
  projectDir: string;
  onModeChange: (mode: ExecutionMode) => void;
  onCrossReviewChange: (v: boolean) => void;
  onDryRunChange: (v: boolean) => void;
  onProjectDirChange: (v: string) => void;
  onReorder: (nextOrder: string[]) => void;
  onRevalidate: (provider?: string, fixGeminiOAuth?: boolean) => Promise<void>;
  onUnlock: (provider: string) => Promise<void>;
}

function formatCountdown(seconds: number): string {
  if (seconds <= 0) return "";
  const h = Math.floor(seconds / 3600);
  const m = Math.floor((seconds % 3600) / 60);
  const s = seconds % 60;
  return `${h}h ${String(m).padStart(2, "0")}m ${String(s).padStart(2, "0")}s`;
}

function statusMeta(p: ProviderInfo, liveSeconds: number) {
  switch (p.status) {
    case "active":
      return {
        label: "Em execução",
        dot: "bg-tide-action shadow-[0_0_10px_#38BDF8]",
        badge: "text-tide-glacial bg-tide-action/15 border-tide-action/30",
      };
    case "ready":
      return {
        label: "Pronto (OAuth)",
        dot: "bg-tide-ready shadow-[0_0_8px_#5EEAD4]",
        badge: "text-tide-ready bg-tide-ready/10 border-tide-ready/25",
      };
    case "cooldown":
      return {
        label: `Cooldown · ${formatCountdown(liveSeconds)}`,
        dot: "bg-tide-cooldown",
        badge: "text-tide-cooldown bg-slate-800/70 border-slate-600/40",
      };
    case "needs_login":
      return {
        label: "Aguardando Login",
        dot: "bg-tide-amber",
        badge: "text-tide-amber bg-tide-amber/10 border-tide-amber/25",
      };
    case "not_installed":
      return {
        label: "CLI não instalado",
        dot: "bg-slate-500",
        badge: "text-slate-400 bg-slate-900/70 border-slate-700/60",
      };
    default:
      return {
        label: "Desativado",
        dot: "bg-slate-600",
        badge: "text-slate-400 bg-slate-900/60 border-slate-700/40",
      };
  }
}

function EconomyPill({
  label,
  status,
}: {
  label: string;
  status: EconomyItemStatus;
}) {
  if (status === "active") {
    return (
      <div className="flex items-center justify-between rounded-xl border border-tide-ready/20 bg-tide-ready/5 px-3.5 py-2.5 text-sm">
        <span className="text-slate-200">{label}</span>
        <span className="inline-flex items-center gap-1.5 text-xs font-medium text-tide-ready">
          <CheckCircle2 className="h-3.5 w-3.5" /> Ativo
        </span>
      </div>
    );
  }
  if (status === "unsupported_native") {
    return (
      <div className="flex items-center justify-between rounded-xl border border-slate-700/50 bg-slate-900/50 px-3.5 py-2.5 text-sm">
        <span className="text-slate-300">{label}</span>
        <span className="inline-flex items-center gap-1.5 text-xs font-medium text-tide-cooldown">
          <MinusCircle className="h-3.5 w-3.5" /> Fallback ativo
        </span>
      </div>
    );
  }
  return (
    <div className="flex items-center justify-between rounded-xl border border-tide-amber/25 bg-tide-amber/5 px-3.5 py-2.5 text-sm">
      <span className="text-slate-200">{label}</span>
      <span className="inline-flex items-center gap-1.5 text-xs font-medium text-tide-amber">
        <AlertCircle className="h-3.5 w-3.5" /> Pendente
      </span>
    </div>
  );
}

function shortModelLabel(id: string): string {
  return id
    .replace("gemini-4-", "")
    .replace("gemini-3.8-", "3.8-")
    .replace("-xhigh", "")
    .replace("-high", "")
    .replace("-medium", "")
    .replace("-low", "");
}

export function TideRail({
  providers,
  sseConnected,
  runStatus,
  mode,
  crossReview,
  dryRun,
  projectDir,
  onModeChange,
  onCrossReviewChange,
  onDryRunChange,
  onProjectDirChange,
  onReorder,
  onRevalidate,
  onUnlock,
}: TideRailProps) {
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [revalidating, setRevalidating] = useState(false);
  const [copiedCmd, setCopiedCmd] = useState<string | null>(null);
  const [tick, setTick] = useState(0);

  useEffect(() => {
    const id = setInterval(() => setTick((t) => t + 1), 1000);
    return () => clearInterval(id);
  }, []);

  const selectedProvider = providers.find((p) => p.provider === selectedId) ?? null;

  const getLiveSeconds = (p: ProviderInfo): number => {
    if (p.status !== "cooldown" || !p.cooldown_until) return p.remaining_seconds;
    const diff = Math.floor((new Date(p.cooldown_until).getTime() - Date.now()) / 1000);
    void tick;
    return Math.max(0, diff);
  };

  const handleCopy = (cmd: string) => {
    navigator.clipboard?.writeText(cmd).catch(() => {});
    setCopiedCmd(cmd);
    setTimeout(() => setCopiedCmd(null), 1600);
  };

  const handleRevalidateClick = async (provider?: string, fixGemini = false) => {
    setRevalidating(true);
    try {
      await onRevalidate(provider, fixGemini);
    } finally {
      setRevalidating(false);
    }
  };

  return (
    <header className="relative z-20 w-full px-6 pt-6">
      <div className="tide-panel rounded-2xl p-5 shadow-2xl">
        {/* Top Row: Wave Mood + SSE */}
        <div className="flex flex-wrap items-center justify-between gap-4 pb-4 border-b border-tide-light/10">
          <div className="flex items-center gap-3">
            <div className="flex h-9 w-9 items-center justify-center rounded-xl bg-tide-action/15 border border-tide-light/20 text-tide-light shadow-tideGlow">
              <Waves className="h-4 w-4" />
            </div>
            <div>
              <div className="flex items-center gap-2">
                <h1 className="text-base font-semibold tracking-tight text-slate-50">
                  Orquestrador Multi-Agentes
                </h1>
                <span className="rounded-full border border-tide-light/15 bg-elevated/90 px-2 py-0.5 text-[10px] font-medium text-tide-glacial">
                  Subscription-Only · Zero API Key
                </span>
              </div>
              <p className="text-xs text-slate-400 mt-0.5">
                {getWaveStatusLabel(runStatus)}
              </p>
            </div>
          </div>

          <span
            className={`inline-flex items-center gap-2 rounded-full border px-3 py-1 text-xs font-medium ${
              sseConnected
                ? "border-tide-ready/25 bg-tide-ready/10 text-tide-ready"
                : "border-tide-amber/25 bg-tide-amber/10 text-tide-amber"
            }`}
          >
            <span
              className={`h-2 w-2 rounded-full ${
                sseConnected ? "bg-tide-ready" : "bg-tide-amber"
              }`}
            />
            {sseConnected ? "SSE conectado" : "Reconectando SSE"}
          </span>
        </div>

        {/* Middle Row: Draggable 3-Provider Tide Rail */}
        <div className="mt-4">
          <div className="mb-2 flex items-center justify-between text-xs text-slate-400">
            <span>
              Esteira de Failover{" "}
              <span className="text-slate-500">
                (arraste para priorizar · clique para ver stack OAuth e modelos)
              </span>
            </span>
            {dryRun && (
              <span className="inline-flex items-center gap-1.5 rounded-full border border-tide-light/25 bg-tide-light/10 px-2.5 py-0.5 text-[11px] font-medium text-tide-glacial">
                <Sparkles className="h-3 w-3" /> Modo Simulação ativo
              </span>
            )}
          </div>

          <Reorder.Group
            axis="x"
            values={providers.map((p) => p.provider)}
            onReorder={onReorder}
            className="grid grid-cols-1 gap-3 xl:grid-cols-3"
          >
            {providers.map((p, index) => {
              const liveSec = getLiveSeconds(p);
              const meta = statusMeta(p, liveSec);
              const activeCount = Object.values(p.economy).filter(
                (v) => v === "active"
              ).length;
              const activeProfile = p.profiles?.[mode];
              const plannerLabel = activeProfile
                ? `${shortModelLabel(activeProfile.planner.model)} (${activeProfile.planner.effort})`
                : p.models.planner;
              const execLabel = activeProfile
                ? `${shortModelLabel(activeProfile.executor.model)} (${activeProfile.executor.effort})`
                : p.models.executor_standard;

              return (
                <Reorder.Item
                  key={p.provider}
                  value={p.provider}
                  transition={CALM_SPRING}
                  whileDrag={{ scale: 1.02 }}
                  className="list-none"
                >
                  <motion.div
                    layout
                    transition={CALM_SPRING}
                    onClick={() => setSelectedId(p.provider)}
                    role="button"
                    tabIndex={0}
                    onKeyDown={(e) => {
                      if (e.key === "Enter" || e.key === " ") setSelectedId(p.provider);
                    }}
                    className={`group flex cursor-pointer items-center justify-between rounded-xl px-4 py-3 transition-colors ${
                      p.status === "active"
                        ? "bg-elevated border border-tide-action/45 shadow-tideGlow"
                        : "bg-elevated/70 border border-tide-light/10 hover:border-tide-light/25 hover:bg-elevated"
                    }`}
                  >
                    <div className="flex items-center gap-3 min-w-0">
                      <GripVertical className="h-4 w-4 shrink-0 text-slate-500 group-hover:text-tide-light cursor-grab" />
                      <div className="min-w-0">
                        <div className="flex items-center gap-2">
                          <span className="text-xs font-mono text-slate-500">
                            0{index + 1}
                          </span>
                          <span className="font-semibold text-slate-100 truncate">
                            {p.display_name}
                          </span>
                          <span className={`h-2 w-2 rounded-full ${meta.dot}`} />
                        </div>
                        <div className="mt-1 flex items-center gap-2">
                          <span
                            className={`inline-flex items-center gap-1 rounded-full border px-2 py-0.5 text-[11px] font-medium ${meta.badge}`}
                          >
                            {p.status === "cooldown" && <Clock className="h-3 w-3" />}
                            {meta.label}
                          </span>
                        </div>
                      </div>
                    </div>

                    <div className="text-right shrink-0 pl-2">
                      <div className="inline-flex items-center gap-1 text-[11px] text-slate-400">
                        <ShieldCheck className="h-3.5 w-3.5 text-tide-light" />
                        <span>{activeCount}/5</span>
                      </div>
                      <div
                        className="text-[10px] font-mono text-tide-glacial/90 mt-0.5"
                        title={`Planejador: ${plannerLabel} | Executor: ${execLabel}`}
                      >
                        {plannerLabel} → {execLabel}
                      </div>
                    </div>
                  </motion.div>
                </Reorder.Item>
              );
            })}
          </Reorder.Group>
        </div>

        {/* Bottom Controls Strip: Eco | Padrão | Máximo, Cross-Review, Dry-Run, Project Dir */}
        <div className="mt-4 flex flex-wrap items-center justify-between gap-3 pt-4 border-t border-tide-light/10">
          <div className="flex flex-wrap items-center gap-2.5">
            {/* Eco | Padrão | Máximo Segmented Control */}
            <div className="inline-flex rounded-xl border border-tide-light/15 bg-abyss/80 p-1">
              {(
                [
                  ["eco", "Eco"],
                  ["standard", "Padrão"],
                  ["power", "Máximo"],
                ] as const
              ).map(([m, label]) => (
                <button
                  key={m}
                  type="button"
                  onClick={() => onModeChange(m)}
                  className={`inline-flex items-center gap-1 rounded-lg px-3 py-1.5 text-xs font-medium transition-all ${
                    mode === m
                      ? m === "power"
                        ? "bg-tide-action/25 text-tide-glacial border border-tide-action/50 shadow-tideGlow"
                        : "bg-tide-action/20 text-tide-glacial border border-tide-action/40"
                      : "text-slate-400 hover:text-slate-200 border border-transparent"
                  }`}
                >
                  {m === "power" && <Zap className="h-3 w-3 text-tide-light" />}
                  {label}
                </button>
              ))}
            </div>

            <button
              type="button"
              onClick={() => onCrossReviewChange(!crossReview)}
              className={`inline-flex items-center gap-2 rounded-xl border px-3 py-2 text-xs font-medium transition-all ${
                crossReview
                  ? "border-tide-light/30 bg-tide-light/10 text-tide-glacial"
                  : "border-tide-light/10 bg-abyss/60 text-slate-400 hover:text-slate-200"
              }`}
            >
              <span
                className={`h-2 w-2 rounded-full ${
                  crossReview ? "bg-tide-light" : "bg-slate-600"
                }`}
              />
              Revisão Cruzada
            </button>

            <button
              type="button"
              onClick={() => onDryRunChange(!dryRun)}
              className={`inline-flex items-center gap-2 rounded-xl border px-3 py-2 text-xs font-medium transition-all ${
                dryRun
                  ? "border-tide-amber/35 bg-tide-amber/10 text-tide-amber"
                  : "border-tide-light/10 bg-abyss/60 text-slate-400 hover:text-slate-200"
              }`}
            >
              <Sparkles className="h-3.5 w-3.5" />
              Modo Simulação (Dry-Run)
            </button>
          </div>

          <div className="flex items-center gap-2 rounded-xl border border-tide-light/10 bg-abyss/75 px-3 py-1.5 min-w-[240px] flex-1 max-w-md">
            <FolderOpen className="h-4 w-4 shrink-0 text-tide-light/70" />
            <input
              type="text"
              value={projectDir}
              onChange={(e) => onProjectDirChange(e.target.value)}
              placeholder="Diretório do projeto alvo..."
              aria-label="Diretório do projeto"
              className="w-full bg-transparent font-mono text-xs text-slate-200 placeholder:text-slate-500 focus:outline-none"
            />
          </div>
        </div>
      </div>

      {/* Provider Details Drawer */}
      <AnimatePresence>
        {selectedProvider && (
          <motion.div
            initial={{ opacity: 0 }}
            animate={{ opacity: 1 }}
            exit={{ opacity: 0 }}
            className="fixed inset-0 z-50 flex justify-end bg-abyss/70 backdrop-blur-sm"
            onClick={() => setSelectedId(null)}
          >
            <motion.aside
              initial={{ x: 420 }}
              animate={{ x: 0 }}
              exit={{ x: 420 }}
              transition={CALM_SPRING}
              onClick={(e) => e.stopPropagation()}
              className="flex h-full w-full max-w-md flex-col border-l border-tide-light/15 bg-surface/95 p-7 shadow-2xl overflow-y-auto"
            >
              <div className="flex items-start justify-between gap-4 pb-5 border-b border-tide-light/10">
                <div>
                  <h2 className="text-lg font-semibold text-slate-100">
                    {selectedProvider.display_name}
                  </h2>
                  <p className="text-xs text-slate-400 mt-0.5">
                    {selectedProvider.subscription_label}
                  </p>
                </div>
                <button
                  type="button"
                  onClick={() => setSelectedId(null)}
                  className="rounded-lg p-1.5 text-slate-400 hover:bg-elevated hover:text-slate-100"
                  aria-label="Fechar painel"
                >
                  <X className="h-5 w-5" />
                </button>
              </div>

              <div className="mt-5 space-y-3">
                <div className="rounded-xl border border-tide-light/10 bg-elevated/70 p-4">
                  <div className="text-xs font-medium text-slate-400">
                    Estado da Assinatura
                  </div>
                  <div className="mt-1.5 text-sm font-medium text-slate-100">
                    {selectedProvider.reason || selectedProvider.status}
                  </div>
                  {selectedProvider.executable && (
                    <div className="mt-2 font-mono text-[11px] text-slate-400 break-all">
                      Binário: {selectedProvider.executable}
                    </div>
                  )}
                </div>

                {(!selectedProvider.installed || !selectedProvider.authenticated) && (
                  <div className="rounded-xl border border-tide-amber/25 bg-tide-amber/5 p-4 space-y-3">
                    <div className="flex items-center gap-2 text-xs font-semibold text-tide-amber">
                      <Terminal className="h-4 w-4" />
                      Guia de Ativação via Assinatura (OAuth · Sem API Key)
                    </div>
                    <p className="text-xs text-slate-300 leading-relaxed">
                      {selectedProvider.login_notes}
                    </p>

                    {!selectedProvider.installed && (
                      <div>
                        <div className="text-[11px] text-slate-400 mb-1">
                          1. Instalar CLI oficial:
                        </div>
                        <div className="flex items-center justify-between gap-2 rounded-lg bg-abyss px-3 py-2 font-mono text-xs text-tide-glacial border border-tide-light/10">
                          <span className="truncate">{selectedProvider.install_command}</span>
                          <button
                            type="button"
                            onClick={() => handleCopy(selectedProvider.install_command)}
                            className="text-slate-400 hover:text-tide-light"
                            title="Copiar comando"
                          >
                            <Copy className="h-3.5 w-3.5" />
                          </button>
                        </div>
                      </div>
                    )}

                    <div>
                      <div className="text-[11px] text-slate-400 mb-1">
                        Autenticar por login da assinatura:
                      </div>
                      <div className="flex items-center justify-between gap-2 rounded-lg bg-abyss px-3 py-2 font-mono text-xs text-tide-glacial border border-tide-light/10">
                        <span className="truncate">{selectedProvider.login_command}</span>
                        <button
                          type="button"
                          onClick={() => handleCopy(selectedProvider.login_command)}
                          className="text-slate-400 hover:text-tide-light"
                          title="Copiar comando"
                        >
                          <Copy className="h-3.5 w-3.5" />
                        </button>
                      </div>
                      {copiedCmd && (
                        <div className="mt-1 text-[11px] text-tide-ready">
                          Comando copiado para a área de transferência.
                        </div>
                      )}
                    </div>
                  </div>
                )}
              </div>

              <div className="mt-6">
                <h3 className="text-xs font-semibold uppercase tracking-wider text-slate-400 mb-3">
                  Proteção &amp; Economia Ativa
                </h3>
                <div className="space-y-2">
                  <EconomyPill label="Regras Unificadas" status={selectedProvider.economy.rules} />
                  <EconomyPill label="Handoff MCP" status={selectedProvider.economy.handoff_mcp} />
                  <EconomyPill label="Context Mode" status={selectedProvider.economy.context_mode} />
                  <EconomyPill label="CodeGraph" status={selectedProvider.economy.codegraph} />
                  <EconomyPill label="RTK (Hook Terminal)" status={selectedProvider.economy.rtk} />
                </div>
              </div>

              {/* Verified Mode Profiles Matrix */}
              {selectedProvider.profiles && (
                <div className="mt-6">
                  <h3 className="text-xs font-semibold uppercase tracking-wider text-slate-400 mb-3">
                    Perfis Verificados (Planejador → Executor)
                  </h3>
                  <div className="space-y-2 text-xs">
                    {(
                      [
                        ["power", "Máximo (Power)"],
                        ["standard", "Padrão"],
                        ["eco", "Eco"],
                      ] as const
                    ).map(([key, label]) => {
                      const prof = selectedProvider.profiles?.[key];
                      if (!prof) return null;
                      return (
                        <div
                          key={key}
                          className={`rounded-xl border px-3.5 py-2.5 ${
                            mode === key
                              ? "border-tide-action/40 bg-tide-action/10"
                              : "border-tide-light/10 bg-abyss/70"
                          }`}
                        >
                          <div className="flex items-center justify-between">
                            <span className="font-medium text-slate-200">{label}</span>
                            {mode === key && (
                              <span className="text-[10px] font-mono text-tide-light">ativo</span>
                            )}
                          </div>
                          <div className="mt-1 font-mono text-[11px] text-slate-400">
                            Plan: <span className="text-tide-glacial">{prof.planner.model}</span> ({prof.planner.effort})
                            {" · "}
                            Exec: <span className="text-tide-ready">{prof.executor.model}</span> ({prof.executor.effort})
                          </div>
                        </div>
                      );
                    })}
                  </div>
                </div>
              )}

              <div className="mt-auto pt-6 space-y-2.5">
                {selectedProvider.status === "cooldown" && (
                  <button
                    type="button"
                    onClick={() => onUnlock(selectedProvider.provider)}
                    className="flex w-full items-center justify-center gap-2 rounded-xl border border-tide-light/25 bg-elevated px-4 py-2.5 text-sm font-medium text-tide-glacial hover:bg-elevated/80 transition-colors"
                  >
                    <LockOpen className="h-4 w-4" />
                    Desbloquear Cooldown Manualmente
                  </button>
                )}

                <button
                  type="button"
                  disabled={revalidating}
                  onClick={() => handleRevalidateClick(selectedProvider.provider, false)}
                  className="flex w-full items-center justify-center gap-2 rounded-xl bg-tide-action/20 border border-tide-action/45 px-4 py-3 text-sm font-semibold text-tide-glacial shadow-tideGlow hover:bg-tide-action/30 transition-colors disabled:opacity-50"
                >
                  <RefreshCw className={`h-4 w-4 ${revalidating ? "animate-spin" : ""}`} />
                  {revalidating ? "Revalidando e propagando..." : "Revalidar & Propagar agora"}
                </button>
              </div>
            </motion.aside>
          </motion.div>
        )}
      </AnimatePresence>
    </header>
  );
}
