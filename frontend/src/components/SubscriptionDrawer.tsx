import { useState } from "react";
import { AnimatePresence, motion } from "framer-motion";
import {
  Activity,
  AlertCircle,
  CheckCircle2,
  Clock,
  Copy,
  LockOpen,
  MinusCircle,
  RefreshCw,
  Terminal,
  X,
} from "lucide-react";
import type { EconomyItemStatus, ExecutionMode, ProviderInfo } from "../types";

const CALM_SPRING = { type: "spring" as const, stiffness: 140, damping: 26, mass: 0.9 };

interface SubscriptionDrawerProps {
  provider: ProviderInfo | null;
  activeMode: ExecutionMode;
  onClose: () => void;
  onRevalidate: (provider?: string, fixGeminiOAuth?: boolean) => Promise<void>;
  onUnlock: (provider: string) => Promise<void>;
}

function formatTokens(n: number): string {
  if (n >= 1_000_000) return `${(n / 1_000_000).toFixed(1)}M`;
  if (n >= 1_000) return `${(n / 1_000).toFixed(1)}k`;
  return String(n);
}

function formatCountdown(seconds: number): string {
  if (seconds <= 0) return "";
  const h = Math.floor(seconds / 3600);
  const m = Math.floor((seconds % 3600) / 60);
  return `${h}h ${String(m).padStart(2, "0")}m`;
}

function EconomyRow({ label, status }: { label: string; status: EconomyItemStatus }) {
  if (status === "active") {
    return (
      <div className="flex items-center justify-between rounded-xl border border-tide-ready/20 bg-tide-ready/5 px-3.5 py-2 text-xs">
        <span className="text-slate-200">{label}</span>
        <span className="inline-flex items-center gap-1.5 font-medium text-tide-ready">
          <CheckCircle2 className="h-3.5 w-3.5" /> Ativo
        </span>
      </div>
    );
  }
  if (status === "unsupported_native") {
    return (
      <div className="flex items-center justify-between rounded-xl border border-slate-700/50 bg-slate-900/50 px-3.5 py-2 text-xs">
        <span className="text-slate-300">{label}</span>
        <span className="inline-flex items-center gap-1.5 text-slate-400">
          <MinusCircle className="h-3.5 w-3.5" /> Fallback ativo
        </span>
      </div>
    );
  }
  return (
    <div className="flex items-center justify-between rounded-xl border border-tide-amber/25 bg-tide-amber/5 px-3.5 py-2 text-xs">
      <span className="text-slate-200">{label}</span>
      <span className="inline-flex items-center gap-1.5 font-medium text-tide-amber">
        <AlertCircle className="h-3.5 w-3.5" /> Pendente
      </span>
    </div>
  );
}

export function SubscriptionDrawer({
  provider,
  activeMode,
  onClose,
  onRevalidate,
  onUnlock,
}: SubscriptionDrawerProps) {
  const [revalidating, setRevalidating] = useState(false);
  const [copiedCmd, setCopiedCmd] = useState<string | null>(null);

  const handleCopy = (cmd: string) => {
    navigator.clipboard?.writeText(cmd).catch(() => {});
    setCopiedCmd(cmd);
    setTimeout(() => setCopiedCmd(null), 1600);
  };

  const handleRevalidate = async (fixGemini = false) => {
    if (!provider) return;
    setRevalidating(true);
    try {
      await onRevalidate(provider.provider, fixGemini);
    } finally {
      setRevalidating(false);
    }
  };

  return (
    <AnimatePresence>
      {provider && (
        <motion.div
          initial={{ opacity: 0 }}
          animate={{ opacity: 1 }}
          exit={{ opacity: 0 }}
          className="fixed inset-0 z-50 flex justify-end bg-abyss/75 backdrop-blur-sm"
          onClick={onClose}
        >
          <motion.aside
            initial={{ x: 420 }}
            animate={{ x: 0 }}
            exit={{ x: 420 }}
            transition={CALM_SPRING}
            onClick={(e) => e.stopPropagation()}
            className="flex h-full w-full max-w-md flex-col border-l border-tide-light/15 bg-surface/98 p-6 shadow-2xl overflow-y-auto"
          >
            <div className="flex items-start justify-between gap-4 pb-5 border-b border-tide-light/10">
              <div>
                <h2 className="text-lg font-semibold text-slate-100">
                  {provider.display_name}
                </h2>
                <p className="text-xs text-slate-400 mt-0.5">
                  {provider.subscription_label}
                </p>
              </div>
              <button
                type="button"
                onClick={onClose}
                aria-label="Fechar detalhes da assinatura"
                className="rounded-xl p-1.5 text-slate-400 hover:bg-elevated hover:text-slate-100"
              >
                <X className="h-5 w-5" />
              </button>
            </div>

            {/* Real Usage Summary (5h / 7d) */}
            <div className="mt-5 rounded-2xl border border-tide-light/12 bg-elevated/70 p-4 space-y-3">
              <div className="flex items-center justify-between">
                <span className="inline-flex items-center gap-1.5 text-xs font-semibold text-tide-glacial">
                  <Activity className="h-3.5 w-3.5 text-tide-light" />
                  Uso Medido Localmente
                </span>
                {provider.status === "cooldown" && provider.remaining_seconds > 0 && (
                  <span className="inline-flex items-center gap-1 rounded-full bg-tide-amber/15 border border-tide-amber/30 px-2 py-0.5 text-[10px] font-mono text-tide-amber">
                    <Clock className="h-3 w-3" />
                    Cooldown {formatCountdown(provider.remaining_seconds)}
                  </span>
                )}
              </div>

              <div className="grid grid-cols-2 gap-2.5">
                <div className="rounded-xl bg-abyss/80 border border-tide-light/10 p-3">
                  <div className="text-[10px] uppercase tracking-wider text-slate-500">
                    Janela 5 horas
                  </div>
                  <div className="mt-1 text-base font-semibold text-slate-100">
                    {provider.usage?.window_5h_calls ?? 0}{" "}
                    <span className="text-xs font-normal text-slate-400">chamadas</span>
                  </div>
                  <div className="font-mono text-[10px] text-tide-light mt-0.5">
                    {formatTokens(provider.usage?.window_5h_tokens ?? 0)} tokens
                    {(provider.usage?.window_5h_cache_tokens ?? 0) > 0 && (
                      <span className="text-tide-ready">
                        {" "}· {formatTokens(provider.usage?.window_5h_cache_tokens ?? 0)} cache
                      </span>
                    )}
                  </div>
                </div>
                <div className="rounded-xl bg-abyss/80 border border-tide-light/10 p-3">
                  <div className="text-[10px] uppercase tracking-wider text-slate-500">
                    Últimos 7 dias
                  </div>
                  <div className="mt-1 text-base font-semibold text-slate-100">
                    {provider.usage?.window_7d_calls ?? 0}{" "}
                    <span className="text-xs font-normal text-slate-400">chamadas</span>
                  </div>
                  <div className="font-mono text-[10px] text-slate-400 mt-0.5">
                    {formatTokens(provider.usage?.window_7d_tokens ?? 0)} tokens
                    {(provider.usage?.window_7d_cache_tokens ?? 0) > 0 && (
                      <span className="text-tide-ready">
                        {" "}· {formatTokens(provider.usage?.window_7d_cache_tokens ?? 0)} cache
                      </span>
                    )}
                  </div>
                </div>
              </div>

              <p className="text-[10px] text-slate-500 leading-relaxed">
                CLIs agênticos (como `agy`) carregam ~11k tokens fixos de prompt/MCP no 1º turno;
                nos turnos seguintes da mesma conversa o Agent Tide reutiliza a sessão para aproveitar
                cache de prompt (~70–85% reaproveitado).
              </p>
            </div>

            {/* OAuth Activation Guide (zero API keys!) */}
            {(!provider.installed || !provider.authenticated) && (
              <div className="mt-5 rounded-2xl border border-tide-amber/25 bg-tide-amber/5 p-4 space-y-3">
                <div className="flex items-center gap-2 text-xs font-semibold text-tide-amber">
                  <Terminal className="h-4 w-4" />
                  Conectar Assinatura (OAuth · Sem API Key)
                </div>
                <p className="text-xs text-slate-300 leading-relaxed">
                  {provider.login_notes}
                </p>
                {!provider.installed && (
                  <div className="flex items-center justify-between gap-2 rounded-xl bg-abyss px-3 py-2 font-mono text-xs text-tide-glacial border border-tide-light/10">
                    <span className="truncate">{provider.install_command}</span>
                    <button
                      type="button"
                      onClick={() => handleCopy(provider.install_command)}
                      className="text-slate-400 hover:text-tide-light"
                      title="Copiar comando"
                    >
                      <Copy className="h-3.5 w-3.5" />
                    </button>
                  </div>
                )}
                <div className="flex items-center justify-between gap-2 rounded-xl bg-abyss px-3 py-2 font-mono text-xs text-tide-glacial border border-tide-light/10">
                  <span className="truncate">{provider.login_command}</span>
                  <button
                    type="button"
                    onClick={() => handleCopy(provider.login_command)}
                    className="text-slate-400 hover:text-tide-light"
                    title="Copiar comando"
                  >
                    <Copy className="h-3.5 w-3.5" />
                  </button>
                </div>
                {copiedCmd && (
                  <div className="text-[11px] text-tide-ready">Comando copiado.</div>
                )}
              </div>
            )}

            {/* 5/5 Economy Protection */}
            <div className="mt-5 space-y-2">
              <div className="text-[11px] font-semibold uppercase tracking-wider text-slate-400">
                Economia &amp; Proteção ({Object.values(provider.economy).filter((v) => v === "active").length}/5)
              </div>
              <EconomyRow label="Regras Unificadas" status={provider.economy.rules} />
              <EconomyRow label="Handoff MCP" status={provider.economy.handoff_mcp} />
              <EconomyRow label="Context Mode" status={provider.economy.context_mode} />
              <EconomyRow label="CodeGraph" status={provider.economy.codegraph} />
              <EconomyRow label="RTK (Compressão Terminal)" status={provider.economy.rtk} />
            </div>

            {/* Active Profile summary */}
            {provider.profiles?.[activeMode] && (
              <div className="mt-5 rounded-xl border border-tide-light/10 bg-abyss/70 p-3.5 text-xs">
                <div className="text-[10px] uppercase tracking-wider text-slate-500">
                  Perfil ativo ({activeMode})
                </div>
                <div className="mt-1.5 font-mono text-[11px] text-slate-300">
                  Planejador:{" "}
                  <span className="text-tide-glacial">
                    {provider.profiles[activeMode].planner.model}
                  </span>{" "}
                  ({provider.profiles[activeMode].planner.effort})
                </div>
                <div className="mt-1 font-mono text-[11px] text-slate-300">
                  Executor:{" "}
                  <span className="text-tide-ready">
                    {provider.profiles[activeMode].executor.model}
                  </span>{" "}
                  ({provider.profiles[activeMode].executor.effort})
                </div>
              </div>
            )}

            <div className="mt-auto pt-6 space-y-2.5">
              {provider.status === "cooldown" && (
                <button
                  type="button"
                  onClick={() => void onUnlock(provider.provider)}
                  className="flex w-full items-center justify-center gap-2 rounded-xl border border-tide-light/25 bg-elevated px-4 py-2.5 text-xs font-medium text-tide-glacial hover:bg-elevated/80 transition-colors"
                >
                  <LockOpen className="h-4 w-4" />
                  Desbloquear Cooldown
                </button>
              )}

              <button
                type="button"
                disabled={revalidating}
                onClick={() => void handleRevalidate(false)}
                className="flex w-full items-center justify-center gap-2 rounded-xl bg-tide-action/20 border border-tide-action/45 px-4 py-2.5 text-xs font-semibold text-tide-glacial shadow-tideGlow hover:bg-tide-action/30 transition-colors disabled:opacity-50"
              >
                <RefreshCw className={`h-3.5 w-3.5 ${revalidating ? "animate-spin" : ""}`} />
                {revalidating ? "Revalidando..." : "Revalidar & Propagar agora"}
              </button>
            </div>
          </motion.aside>
        </motion.div>
      )}
    </AnimatePresence>
  );
}
