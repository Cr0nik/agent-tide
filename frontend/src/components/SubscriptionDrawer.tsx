import { useState } from "react";
import { AnimatePresence, motion } from "framer-motion";
import {
  Activity,
  AlertCircle,
  AlertTriangle,
  CheckCircle2,
  Clock,
  Copy,
  Gauge,
  LockOpen,
  MinusCircle,
  RefreshCw,
  Terminal,
  X,
} from "lucide-react";
import type {
  EconomyItemStatus,
  ExecutionMode,
  ProviderInfo,
  QuotaWindow,
} from "../types";

const CALM_SPRING = { type: "spring" as const, stiffness: 140, damping: 26, mass: 0.9 };

interface SubscriptionDrawerProps {
  provider: ProviderInfo | null;
  activeMode: ExecutionMode;
  onClose: () => void;
  onRevalidate: (provider?: string, fixGeminiOAuth?: boolean) => Promise<void>;
  onRefreshUsage: (provider?: string) => Promise<void>;
  onUnlock: (provider: string) => Promise<void>;
}

function formatTokens(n: number): string {
  if (n >= 1_000_000) return `${(n / 1_000_000).toFixed(1)}M`;
  if (n >= 1_000) return `${(n / 1_000).toFixed(1)}k`;
  return String(n);
}

function formatDuration(seconds: number): string {
  if (seconds <= 0) return "<1m";
  const d = Math.floor(seconds / 86400);
  const h = Math.floor((seconds % 86400) / 3600);
  const m = Math.floor((seconds % 3600) / 60);
  if (d > 0) return `${d}d ${h}h`;
  if (h > 0) return `${h}h ${String(m).padStart(2, "0")}m`;
  if (m > 0) return `${m}m`;
  return "<1m";
}

function formatResetInfo(iso?: string | null): { eta: string; clock: string } | null {
  if (!iso) return null;
  const dt = new Date(iso);
  if (Number.isNaN(dt.getTime())) return null;
  const diffSec = Math.floor((dt.getTime() - Date.now()) / 1000);
  if (diffSec <= 0) return { eta: "expirado", clock: "" };
  const clock = dt.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
  const sameDay = dt.toDateString() === new Date().toDateString();
  const dayStr = sameDay
    ? clock
    : `${dt.toLocaleDateString([], { day: "2-digit", month: "2-digit" })} ${clock}`;
  return { eta: formatDuration(diffSec), clock: dayStr };
}

function formatUpdatedAgo(iso?: string | null): string {
  if (!iso) return "";
  const sec = Math.max(0, Math.floor((Date.now() - new Date(iso).getTime()) / 1000));
  if (sec < 60) return "agora";
  if (sec < 3600) return `há ${Math.floor(sec / 60)}m`;
  return `há ${Math.floor(sec / 3600)}h`;
}

function sourceBadgeLabel(provider: string, source: string): string {
  if (source === "cache") return "Cache local";
  if (provider === "gemini" && source === "cli") return "agy /quota";
  if (provider === "gemini" && source === "cli-rpc") return "Antigravity RPC";
  if (provider === "claude" && source === "oauth") return "Anthropic OAuth";
  if (provider === "codex" && source === "oauth") return "ChatGPT OAuth";
  if (provider === "codex" && source === "cli-rpc") return "Codex RPC";
  if (source.startsWith("pi:")) return source;
  return source;
}

function remainingTone(rem: number): { text: string; bar: string; border: string } {
  if (rem <= 15) {
    return {
      text: "text-rose-400",
      bar: "bg-rose-500",
      border: "border-rose-500/25",
    };
  }
  if (rem <= 35) {
    return {
      text: "text-tide-amber",
      bar: "bg-tide-amber",
      border: "border-tide-amber/25",
    };
  }
  return {
    text: "text-tide-ready",
    bar: "bg-tide-ready",
    border: "border-tide-light/12",
  };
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

function QuotaWindowCard({
  win,
  isLimiting,
}: {
  win: QuotaWindow;
  isLimiting: boolean;
}) {
  const rem = win.percent_remaining;
  const used = win.percent_used;
  const tone = rem != null ? remainingTone(rem) : remainingTone(50);
  const reset = formatResetInfo(win.resets_at);
  const pace = win.pace;
  const markerPct =
    pace && pace.status !== "unknown" && pace.time_remaining_percent != null
      ? pace.time_remaining_percent
      : undefined;

  return (
    <div
      className={`rounded-xl bg-abyss/80 border p-3 space-y-2 ${
        isLimiting ? tone.border : "border-tide-light/10"
      }`}
    >
      <div className="flex items-center justify-between gap-2">
        <div className="flex items-center gap-1.5 min-w-0">
          <span className="text-xs font-medium text-slate-200 truncate">
            {win.label}
          </span>
          {isLimiting && (
            <span className="rounded bg-tide-action/15 border border-tide-action/30 px-1.5 py-px text-[9px] font-mono text-tide-glacial shrink-0">
              gargalo
            </span>
          )}
        </div>
        {rem != null ? (
          <div className="flex items-baseline gap-1.5 font-mono shrink-0">
            <span className={`text-xs font-semibold ${tone.text}`}>
              {Math.round(rem)}% livre
            </span>
            {used != null && (
              <span className="text-[10px] text-slate-500">
                ({Math.round(used)}% uso)
              </span>
            )}
          </div>
        ) : (
          <span className="font-mono text-[10px] text-slate-500">sem %</span>
        )}
      </div>

      {rem != null && (
        <div className="relative h-2 w-full overflow-hidden rounded-full bg-slate-900">
          <div
            className={`h-full rounded-full transition-all duration-300 ${tone.bar}`}
            style={{ width: `${Math.max(2, Math.min(100, rem))}%` }}
          />
          {markerPct != null && markerPct > 0 && markerPct < 100 && (
            <div
              className="absolute top-0 bottom-0 w-[2px] bg-white/85 shadow-[0_0_4px_rgba(255,255,255,0.8)]"
              style={{ left: `${Math.min(99, Math.max(1, markerPct))}%` }}
              title={`Marca do relógio: ${Math.round(markerPct)}% do ciclo restante`}
            />
          )}
        </div>
      )}

      <div className="flex flex-wrap items-center justify-between gap-x-3 gap-y-1 text-[10px] font-mono text-slate-400">
        {reset ? (
          <span>
            Reset em <span className="text-slate-200">{reset.eta}</span>
            {reset.clock ? ` (${reset.clock})` : ""}
          </span>
        ) : (
          <span className="text-slate-500">
            {rem === 100 ? "Ciclo ainda não iniciado" : win.reset_text || "Sem horário de reset"}
          </span>
        )}

        {pace && pace.status !== "unknown" && (
          <span
            className={
              pace.status === "ahead"
                ? "text-tide-amber"
                : pace.status === "behind"
                ? "text-tide-ready"
                : "text-slate-300"
            }
          >
            {pace.burn_multiple != null ? `${pace.burn_multiple.toFixed(1)}x` : ""}
            {pace.reserve_percent_points != null
              ? ` · ${pace.reserve_percent_points > 0 ? "+" : ""}${Math.round(
                  pace.reserve_percent_points
                )}pp`
              : ""}
          </span>
        )}
      </div>

      {(win.spent_usd != null || win.limit_credits != null) && (
        <div className="text-[10px] font-mono text-slate-400">
          {win.spent_usd != null && win.limit_usd != null && (
            <span>
              Gasto: ${win.spent_usd.toFixed(2)} / ${win.limit_usd.toFixed(2)} USD
            </span>
          )}
          {win.used_credits != null && win.limit_credits != null && (
            <span>
              Créditos: {win.used_credits} / {win.limit_credits}
              {win.credit_unit ? ` ${win.credit_unit}` : ""}
            </span>
          )}
        </div>
      )}
    </div>
  );
}

export function SubscriptionDrawer({
  provider,
  activeMode,
  onClose,
  onRevalidate,
  onRefreshUsage,
  onUnlock,
}: SubscriptionDrawerProps) {
  const [revalidating, setRevalidating] = useState(false);
  const [refreshingQuota, setRefreshingQuota] = useState(false);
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

  const handleRefreshQuota = async () => {
    if (!provider) return;
    setRefreshingQuota(true);
    try {
      await onRefreshUsage(provider.provider);
    } finally {
      setRefreshingQuota(false);
    }
  };

  const quota = provider?.usage?.quota;
  const primaryWindows = (quota?.windows ?? []).filter(
    (w) => w.group === "primary" || (!w.group && (w.kind === "session" || w.kind === "weekly"))
  );
  const modelWindows = (quota?.windows ?? []).filter((w) => w.group === "model");
  const secondaryWindows = (quota?.windows ?? []).filter(
    (w) => w.group === "secondary" || w.group === "credits"
  );
  const boundConflict = quota?.effective_availability?.find((ea) => ea.bound_conflict)?.bound_conflict;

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
                <div className="flex items-center gap-2">
                  <h2 className="text-lg font-semibold text-slate-100">
                    {provider.display_name}
                  </h2>
                  {quota?.plan && (
                    <span className="rounded-full border border-tide-light/20 bg-elevated px-2 py-0.5 text-[10px] font-mono text-tide-glacial uppercase">
                      {quota.plan}
                    </span>
                  )}
                </div>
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

            {/* Real Provider Quota Card */}
            <div className="mt-5 rounded-2xl border border-tide-light/15 bg-elevated/75 p-4 space-y-3">
              <div className="flex items-center justify-between gap-2">
                <div className="flex items-center gap-1.5 min-w-0">
                  <Gauge className="h-3.5 w-3.5 text-tide-light shrink-0" />
                  <span className="text-xs font-semibold text-tide-glacial truncate">
                    Cota Real da Assinatura
                  </span>
                </div>
                <div className="flex items-center gap-1.5 shrink-0">
                  {quota?.status === "fresh" && (
                    <span className="rounded-full bg-tide-ready/15 border border-tide-ready/30 px-2 py-0.5 text-[9.5px] font-mono text-tide-ready">
                      {sourceBadgeLabel(provider.provider, quota.source)}
                    </span>
                  )}
                  {quota?.stale && (
                    <span className="rounded-full bg-tide-amber/15 border border-tide-amber/30 px-2 py-0.5 text-[9.5px] font-mono text-tide-amber">
                      Cache ({formatUpdatedAgo(quota.refreshed_at)})
                    </span>
                  )}
                  <button
                    type="button"
                    disabled={refreshingQuota}
                    onClick={() => void handleRefreshQuota()}
                    className="rounded-lg border border-tide-light/15 bg-abyss/70 p-1 text-slate-400 hover:border-tide-light/30 hover:text-tide-light transition-colors disabled:opacity-50"
                    title="Consultar cota real agora"
                    aria-label="Consultar cota real agora"
                  >
                    <RefreshCw
                      className={`h-3 w-3 ${refreshingQuota ? "animate-spin" : ""}`}
                    />
                  </button>
                </div>
              </div>

              {provider.status === "cooldown" && provider.remaining_seconds > 0 && (
                <div className="flex items-center justify-between rounded-xl bg-tide-amber/12 border border-tide-amber/30 px-3 py-2 text-xs text-tide-amber">
                  <span className="inline-flex items-center gap-1.5 font-medium">
                    <Clock className="h-3.5 w-3.5" />
                    Cooldown ativo
                  </span>
                  <span className="font-mono">
                    {formatDuration(provider.remaining_seconds)}
                  </span>
                </div>
              )}

              {/* Effective Runway Headline */}
              {quota && quota.primary_percent_remaining != null && (
                <div className="flex items-center justify-between gap-2 rounded-xl bg-abyss/90 border border-tide-light/10 px-3 py-2.5">
                  <div>
                    <div className="text-[10px] uppercase tracking-wider text-slate-500">
                      Disponibilidade Efetiva
                    </div>
                    <div
                      className={`text-lg font-bold font-mono ${
                        remainingTone(quota.primary_percent_remaining).text
                      }`}
                    >
                      {Math.round(quota.primary_percent_remaining)}% livre
                    </div>
                  </div>
                  <div className="text-right">
                    {quota.primary_runway?.status === "through_reset" && (
                      <span className="inline-flex items-center gap-1 rounded-full bg-tide-ready/15 border border-tide-ready/30 px-2.5 py-1 text-[10px] font-medium text-tide-ready">
                        <CheckCircle2 className="h-3 w-3" />
                        No ritmo até o reset
                      </span>
                    )}
                    {quota.primary_runway?.status === "projected_exhaustion" &&
                      quota.primary_runway.usable_runway_seconds != null && (
                        <span className="inline-flex items-center gap-1 rounded-full bg-tide-amber/15 border border-tide-amber/30 px-2.5 py-1 text-[10px] font-mono text-tide-amber">
                          <AlertTriangle className="h-3 w-3" />
                          Esgota em ~{formatDuration(quota.primary_runway.usable_runway_seconds)}
                        </span>
                      )}
                    {quota.primary_runway?.status === "exhausted_now" && (
                      <span className="inline-flex items-center gap-1 rounded-full bg-rose-500/15 border border-rose-500/35 px-2.5 py-1 text-[10px] font-medium text-rose-400">
                        <AlertCircle className="h-3 w-3" />
                        Esgotada agora
                      </span>
                    )}
                    {quota.refreshed_at && (
                      <div className="mt-1 text-[9.5px] text-slate-500 font-mono">
                        lido {formatUpdatedAgo(quota.refreshed_at)}
                      </div>
                    )}
                  </div>
                </div>
              )}

              {/* Primary Windows */}
              {primaryWindows.length > 0 && (
                <div className="space-y-2">
                  {primaryWindows.map((w) => (
                    <QuotaWindowCard
                      key={w.id}
                      win={w}
                      isLimiting={w.id === quota?.primary_limiting_window_id}
                    />
                  ))}
                </div>
              )}

              {/* Model-Scoped Windows */}
              {modelWindows.length > 0 && (
                <div className="space-y-1.5 pt-1">
                  <div className="text-[10px] font-semibold uppercase tracking-wider text-slate-500">
                    Limites por Modelo
                  </div>
                  {modelWindows.map((w) => (
                    <QuotaWindowCard key={w.id} win={w} isLimiting={false} />
                  ))}
                </div>
              )}

              {/* Secondary Pools / Extra Usage */}
              {secondaryWindows.length > 0 && (
                <div className="space-y-1.5 pt-1">
                  <div className="text-[10px] font-semibold uppercase tracking-wider text-slate-500">
                    Outras Janelas &amp; Uso Extra
                  </div>
                  {secondaryWindows.map((w) => (
                    <QuotaWindowCard key={w.id} win={w} isLimiting={false} />
                  ))}
                </div>
              )}

              {/* Credits Balance (Codex) */}
              {quota?.credits && (quota.credits.remaining != null || quota.credits.unlimited) && (
                <div className="flex items-center justify-between rounded-xl bg-abyss/70 border border-tide-light/10 px-3 py-2 text-[11px] font-mono text-slate-300">
                  <span>Créditos da conta</span>
                  <span className="text-tide-glacial">
                    {quota.credits.unlimited
                      ? "Ilimitado"
                      : `${quota.credits.remaining} ${quota.credits.unit ?? "créditos"}`}
                  </span>
                </div>
              )}

              {/* Bound Conflict Warning (Codex) */}
              {boundConflict && (
                <div className="rounded-xl border border-tide-amber/25 bg-tide-amber/5 px-3 py-2 text-[11px] text-tide-amber">
                  Conflito detectado: janela base esgotada ({boundConflict.exhausted_window_ids.join(", ")}) enquanto janelas específicas ainda reportam saldo ({boundConflict.live_window_ids.join(", ")}).
                </div>
              )}

              {/* Diagnostic when real quota unavailable / expired / error */}
              {quota && quota.status !== "fresh" && quota.error && (
                <div className="rounded-xl border border-slate-700/60 bg-abyss/70 p-3 text-[11px] text-slate-300 space-y-2">
                  <div className="flex items-start gap-2">
                    <AlertCircle className="h-3.5 w-3.5 text-tide-amber shrink-0 mt-0.5" />
                    <span>{quota.error}</span>
                  </div>
                  {quota.remedy_command && (
                    <div className="flex items-center justify-between gap-2 rounded-lg bg-surface px-2.5 py-1.5 font-mono text-[11px] text-tide-glacial border border-tide-light/10">
                      <span className="truncate">{quota.remedy_command}</span>
                      <button
                        type="button"
                        onClick={() => handleCopy(quota.remedy_command!)}
                        className="text-slate-400 hover:text-tide-light"
                        title="Copiar comando"
                      >
                        <Copy className="h-3 w-3" />
                      </button>
                    </div>
                  )}
                </div>
              )}

              {primaryWindows.length > 0 && (
                <p className="text-[10px] text-slate-500 leading-relaxed">
                  A marca branca na barra indica o tempo restante do ciclo: barra à direita da marca significa folga; à esquerda, consumo acima do ritmo linear.
                </p>
              )}
            </div>

            {/* Local Agent Tide Telemetry (5h / 7d) */}
            <div className="mt-4 rounded-2xl border border-tide-light/10 bg-elevated/45 p-4 space-y-3">
              <div className="flex items-center justify-between">
                <span className="inline-flex items-center gap-1.5 text-xs font-semibold text-slate-300">
                  <Activity className="h-3.5 w-3.5 text-tide-light" />
                  Telemetria Local (Agent Tide)
                </span>
              </div>

              <div className="grid grid-cols-2 gap-2.5">
                <div className="rounded-xl bg-abyss/70 border border-tide-light/10 p-3">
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
                <div className="rounded-xl bg-abyss/70 border border-tide-light/10 p-3">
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
            </div>

            {/* OAuth Activation Guide (zero API keys!) */}
            {(!provider.installed || !provider.authenticated) && (
              <div className="mt-4 rounded-2xl border border-tide-amber/25 bg-tide-amber/5 p-4 space-y-3">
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
                Economia &amp; Proteção (
                {Object.values(provider.economy).filter((v) => v === "active").length}/5)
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
