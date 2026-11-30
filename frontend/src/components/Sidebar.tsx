import { useEffect, useState } from "react";
import { motion } from "framer-motion";
import {
  Activity,
  Clock,
  GitBranch,
  MessageSquare,
  PanelLeftClose,
  PanelLeftOpen,
  Pin,
  Plus,
  SlidersHorizontal,
  Trash2,
  Waves,
  Workflow,
} from "lucide-react";
import type { BranchInfo, ChatThread, ProviderInfo } from "../types";
import { SelectMenu } from "./ui/SelectMenu";

export type ActiveView = "chat" | "orchestrator_settings" | "customizations";

interface SidebarProps {
  collapsed: boolean;
  activeView: ActiveView;
  activeChatId: string | null;
  threads: ChatThread[];
  providers: ProviderInfo[];
  branchInfo: BranchInfo | null;
  skillsCount: number;
  mcpsCount: number;
  onToggleCollapse: () => void;
  onSelectView: (view: ActiveView) => void;
  onNewNormalChat: () => Promise<void>;
  onNewProjectBranchChat: (branchName?: string) => Promise<void>;
  onSelectChat: (threadId: string) => Promise<void>;
  onDeleteChat: (threadId: string) => Promise<void>;
  onTogglePinChat: (thread: ChatThread) => Promise<void>;
  onSwitchBranch: (branchName: string, createNew?: boolean) => Promise<void>;
  onInspectSubscription: (providerId: string) => void;
}

function formatShortCountdown(seconds: number): string {
  if (seconds <= 0) return "";
  const h = Math.floor(seconds / 3600);
  const m = Math.floor((seconds % 3600) / 60);
  return `${h}h ${String(m).padStart(2, "0")}m`;
}

function formatCompactTokens(n: number): string {
  if (n >= 1_000_000) return `${(n / 1_000_000).toFixed(1)}M`;
  if (n >= 1_000) return `${(n / 1_000).toFixed(1)}k`;
  return String(n);
}

export function Sidebar({
  collapsed,
  activeView,
  activeChatId,
  threads,
  providers,
  branchInfo,
  skillsCount,
  mcpsCount,
  onToggleCollapse,
  onSelectView,
  onNewNormalChat,
  onNewProjectBranchChat,
  onSelectChat,
  onDeleteChat,
  onTogglePinChat,
  onSwitchBranch,
  onInspectSubscription,
}: SidebarProps) {
  const [newBranchName, setNewBranchName] = useState("");
  const [creatingBranch, setCreatingBranch] = useState(false);
  const [tick, setTick] = useState(0);

  useEffect(() => {
    const id = setInterval(() => setTick((t) => t + 1), 15000);
    return () => clearInterval(id);
  }, []);

  const projectThreads = threads.filter((t) => t.kind === "project_branch");
  const normalThreads = threads.filter((t) => t.kind === "normal");

  const getLiveSeconds = (p: ProviderInfo): number => {
    void tick;
    if (p.status !== "cooldown" || !p.cooldown_until) return p.remaining_seconds;
    return Math.max(
      0,
      Math.floor((new Date(p.cooldown_until).getTime() - Date.now()) / 1000)
    );
  };

  if (collapsed) {
    return (
      <aside className="relative z-30 flex h-screen w-16 shrink-0 flex-col items-center border-r border-tide-light/10 bg-[#09101B]/95 backdrop-blur-xl py-4 gap-2.5">
        <button
          type="button"
          onClick={onToggleCollapse}
          className="rounded-xl p-2 text-tide-light hover:bg-elevated transition-colors"
          title="Expandir barra lateral"
          aria-label="Expandir barra lateral"
        >
          <PanelLeftOpen className="h-5 w-5" />
        </button>

        <button
          type="button"
          onClick={() => void onNewNormalChat()}
          className="rounded-xl bg-tide-action/20 border border-tide-action/40 p-2.5 text-tide-glacial hover:bg-tide-action/30 transition-colors"
          title="Nova conversa"
        >
          <Plus className="h-4 w-4" />
        </button>

        <div className="my-1 h-px w-8 bg-tide-light/10" />

        <button
          type="button"
          onClick={() => onSelectView("orchestrator_settings")}
          className={`rounded-xl p-2.5 transition-colors ${
            activeView === "orchestrator_settings"
              ? "bg-elevated text-tide-light border border-tide-light/25"
              : "text-slate-400 hover:bg-elevated/60 hover:text-slate-200"
          }`}
          title="Configurar Orquestrador"
        >
          <Workflow className="h-4 w-4" />
        </button>

        <button
          type="button"
          onClick={() => onSelectView("customizations")}
          className={`rounded-xl p-2.5 transition-colors ${
            activeView === "customizations"
              ? "bg-elevated text-tide-light border border-tide-light/25"
              : "text-slate-400 hover:bg-elevated/60 hover:text-slate-200"
          }`}
          title="Customizações"
        >
          <SlidersHorizontal className="h-4 w-4" />
        </button>

        {/* Mini subscription status dots at bottom */}
        <div className="mt-auto flex flex-col gap-2 pb-1">
          {providers.map((p) => (
            <button
              key={p.provider}
              type="button"
              onClick={() => onInspectSubscription(p.provider)}
              title={`${p.display_name} — clique para ver uso e assinatura`}
              className="flex h-8 w-8 items-center justify-center rounded-xl border border-tide-light/10 bg-elevated/60 hover:border-tide-light/30"
            >
              <span
                className={`h-2.5 w-2.5 rounded-full ${
                  p.status === "ready" || p.status === "active"
                    ? "bg-tide-ready"
                    : p.status === "cooldown"
                    ? "bg-tide-cooldown"
                    : "bg-tide-amber"
                }`}
              />
            </button>
          ))}
        </div>
      </aside>
    );
  }

  return (
    <motion.aside
      initial={false}
      animate={{ width: 280 }}
      transition={{ type: "spring", stiffness: 140, damping: 26, mass: 0.9 }}
      className="relative z-30 flex h-screen w-[280px] shrink-0 flex-col border-r border-tide-light/10 bg-[#09101B]/95 backdrop-blur-xl"
    >
      {/* Top Brand */}
      <div className="flex items-center justify-between px-4 py-4">
        <div className="flex items-center gap-2.5">
          <div className="flex h-8 w-8 items-center justify-center rounded-xl bg-tide-action/15 border border-tide-light/20 text-tide-light">
            <Waves className="h-4 w-4" />
          </div>
          <span className="text-sm font-semibold tracking-tight text-slate-100">
            Agent Tide
          </span>
        </div>
        <button
          type="button"
          onClick={onToggleCollapse}
          className="rounded-lg p-1.5 text-slate-400 hover:bg-elevated hover:text-slate-200 transition-colors"
          title="Recolher barra lateral"
          aria-label="Recolher barra lateral"
        >
          <PanelLeftClose className="h-4 w-4" />
        </button>
      </div>

      {/* Primary CTA: Single Clean "Nova conversa" button */}
      <div className="px-3 pb-3">
        <button
          type="button"
          onClick={() => void onNewNormalChat()}
          className="flex w-full items-center justify-center gap-2 rounded-xl bg-tide-action/20 border border-tide-action/40 px-3.5 py-2.5 text-xs font-semibold text-tide-glacial shadow-tideGlow hover:bg-tide-action/30 transition-all"
        >
          <Plus className="h-4 w-4" />
          Nova conversa
        </button>
      </div>

      {/* 2 Clean Global Workspace Navigation Items */}
      <nav className="px-3 pb-3 space-y-1 border-b border-tide-light/10">
        <button
          type="button"
          onClick={() => onSelectView("orchestrator_settings")}
          className={`flex w-full items-center justify-between rounded-xl px-3 py-2 text-xs font-medium transition-colors ${
            activeView === "orchestrator_settings"
              ? "bg-elevated text-tide-glacial border border-tide-light/20"
              : "text-slate-300 hover:bg-elevated/60 border border-transparent"
          }`}
        >
          <span className="inline-flex items-center gap-2.5">
            <Workflow className="h-3.5 w-3.5 text-tide-light" />
            Orquestrador
          </span>
          <span className="text-[10px] text-slate-500">Geral</span>
        </button>

        <button
          type="button"
          onClick={() => onSelectView("customizations")}
          className={`flex w-full items-center justify-between rounded-xl px-3 py-2 text-xs font-medium transition-colors ${
            activeView === "customizations"
              ? "bg-elevated text-tide-glacial border border-tide-light/20"
              : "text-slate-300 hover:bg-elevated/60 border border-transparent"
          }`}
        >
          <span className="inline-flex items-center gap-2.5">
            <SlidersHorizontal className="h-3.5 w-3.5 text-tide-light" />
            Customizações
          </span>
          <span className="font-mono text-[10px] text-slate-500">
            {skillsCount} · {mcpsCount}
          </span>
        </button>
      </nav>

      {/* Scrollable Threads Area */}
      <div className="flex-1 overflow-y-auto px-3 py-3 space-y-5">
        {/* Projetos por Branch */}
        <div>
          <div className="mb-2 flex items-center justify-between px-1">
            <span className="text-[10px] font-semibold uppercase tracking-wider text-slate-500">
              Projetos por Branch
            </span>
            <button
              type="button"
              onClick={() => void onNewProjectBranchChat(branchInfo?.current_branch)}
              className="inline-flex items-center gap-1 rounded-lg px-2 py-0.5 text-[10px] font-medium text-tide-light hover:bg-elevated transition-colors"
              title="Nova conversa nesta branch"
            >
              <Plus className="h-3 w-3" /> Chat
            </button>
          </div>

          {branchInfo?.is_git_repo && (
            <div className="mb-2.5 rounded-xl border border-tide-light/10 bg-abyss/60 p-2.5 space-y-2">
              <div className="flex items-center justify-between gap-2">
                <span className="text-xs font-medium text-slate-200 truncate">
                  {branchInfo.project_name}
                </span>
                <button
                  type="button"
                  onClick={() => setCreatingBranch((v) => !v)}
                  className="rounded-lg px-1.5 py-0.5 text-[10px] text-slate-400 hover:bg-elevated hover:text-tide-light transition-colors"
                >
                  + branch
                </button>
              </div>

              <div className="w-full">
                <SelectMenu
                  ariaLabel="Selecionar branch do projeto"
                  compact
                  placement="bottom"
                  menuWidthClass="w-[228px]"
                  value={branchInfo.current_branch}
                  prefixIcon={<GitBranch className="h-3 w-3 text-tide-ready" />}
                  options={branchInfo.branches.map((b) => ({
                    value: b,
                    label: b,
                    dotColor: b === branchInfo.current_branch ? "ready" : "slate",
                  }))}
                  onChange={(b) => void onSwitchBranch(b, false)}
                />
              </div>

              {creatingBranch && (
                <form
                  onSubmit={async (e) => {
                    e.preventDefault();
                    if (!newBranchName.trim()) return;
                    await onSwitchBranch(newBranchName.trim(), true);
                    setNewBranchName("");
                    setCreatingBranch(false);
                  }}
                  className="flex gap-1.5 pt-1"
                >
                  <input
                    type="text"
                    value={newBranchName}
                    onChange={(e) => setNewBranchName(e.target.value)}
                    placeholder="feat/minha-branch"
                    className="flex-1 rounded-lg border border-tide-light/15 bg-surface px-2.5 py-1.5 font-mono text-[11px] text-slate-200 placeholder:text-slate-500 focus:outline-none focus:border-tide-action"
                  />
                  <button
                    type="submit"
                    className="rounded-lg bg-tide-action/25 border border-tide-action/40 px-2.5 py-1 text-[10px] font-medium text-tide-glacial"
                  >
                    Criar
                  </button>
                </form>
              )}
            </div>
          )}

          <div className="space-y-0.5">
            {projectThreads.map((t) => (
              <div
                key={t.id}
                onClick={() => void onSelectChat(t.id)}
                role="button"
                tabIndex={0}
                onKeyDown={(e) => {
                  if (e.key === "Enter") void onSelectChat(t.id);
                }}
                className={`group flex cursor-pointer items-center justify-between gap-2 rounded-xl px-2.5 py-2 text-xs transition-colors ${
                  activeView === "chat" && activeChatId === t.id
                    ? "bg-elevated text-slate-50 border border-tide-light/20"
                    : "text-slate-300 hover:bg-elevated/55 border border-transparent"
                }`}
              >
                <div className="min-w-0 flex-1">
                  <div className="flex items-center gap-1.5">
                    {t.orchestrator_enabled && (
                      <Waves className="h-3 w-3 shrink-0 text-tide-action" />
                    )}
                    <span className="truncate font-medium">{t.title}</span>
                  </div>
                  <div className="mt-0.5 flex items-center gap-1.5 font-mono text-[10px] text-slate-500">
                    <GitBranch className="h-2.5 w-2.5 text-tide-ready" />
                    <span className="truncate">{t.branch_name || "main"}</span>
                  </div>
                </div>
                <div className="hidden items-center gap-0.5 group-hover:flex">
                  <button
                    type="button"
                    onClick={(e) => {
                      e.stopPropagation();
                      void onTogglePinChat(t);
                    }}
                    className={`p-1 rounded-md hover:bg-abyss ${t.pinned ? "text-tide-amber" : "text-slate-500"}`}
                    title="Fixar"
                  >
                    <Pin className="h-3 w-3" />
                  </button>
                  <button
                    type="button"
                    onClick={(e) => {
                      e.stopPropagation();
                      void onDeleteChat(t.id);
                    }}
                    className="p-1 rounded-md text-slate-500 hover:bg-abyss hover:text-tide-amber"
                    title="Excluir"
                  >
                    <Trash2 className="h-3 w-3" />
                  </button>
                </div>
              </div>
            ))}
          </div>
        </div>

        {/* Conversas */}
        <div>
          <div className="mb-2 flex items-center justify-between px-1">
            <span className="text-[10px] font-semibold uppercase tracking-wider text-slate-500">
              Conversas
            </span>
            <span className="font-mono text-[10px] text-slate-600">
              {normalThreads.length}
            </span>
          </div>

          <div className="space-y-0.5">
            {normalThreads.map((t) => (
              <div
                key={t.id}
                onClick={() => void onSelectChat(t.id)}
                role="button"
                tabIndex={0}
                onKeyDown={(e) => {
                  if (e.key === "Enter") void onSelectChat(t.id);
                }}
                className={`group flex cursor-pointer items-center justify-between gap-2 rounded-xl px-2.5 py-2 text-xs transition-colors ${
                  activeView === "chat" && activeChatId === t.id
                    ? "bg-elevated text-slate-50 border border-tide-light/20"
                    : "text-slate-300 hover:bg-elevated/55 border border-transparent"
                }`}
              >
                <div className="flex items-center gap-2 min-w-0 flex-1">
                  {t.orchestrator_enabled ? (
                    <Waves className="h-3.5 w-3.5 shrink-0 text-tide-action" />
                  ) : (
                    <MessageSquare className="h-3.5 w-3.5 shrink-0 text-slate-500" />
                  )}
                  <span className="truncate">{t.title}</span>
                </div>
                <div className="hidden items-center gap-0.5 group-hover:flex">
                  <button
                    type="button"
                    onClick={(e) => {
                      e.stopPropagation();
                      void onTogglePinChat(t);
                    }}
                    className={`p-1 rounded-md hover:bg-abyss ${t.pinned ? "text-tide-amber" : "text-slate-500"}`}
                    title="Fixar"
                  >
                    <Pin className="h-3 w-3" />
                  </button>
                  <button
                    type="button"
                    onClick={(e) => {
                      e.stopPropagation();
                      void onDeleteChat(t.id);
                    }}
                    className="p-1 rounded-md text-slate-500 hover:bg-abyss hover:text-tide-amber"
                    title="Excluir"
                  >
                    <Trash2 className="h-3 w-3" />
                  </button>
                </div>
              </div>
            ))}
          </div>
        </div>
      </div>

      {/* Persistent Visible Subscription Usage Footer Widget */}
      <div className="border-t border-tide-light/10 bg-abyss/70 p-3">
        <div className="mb-2 flex items-center justify-between px-1">
          <span className="inline-flex items-center gap-1.5 text-[10px] font-semibold uppercase tracking-wider text-slate-400">
            <Activity className="h-3 w-3 text-tide-light" />
            Uso das Assinaturas
          </span>
          <span className="text-[10px] text-slate-500">janela 5h</span>
        </div>

        <div className="space-y-1.5">
          {providers.map((p) => {
            const liveSec = getLiveSeconds(p);
            const calls5h = p.usage?.window_5h_calls ?? 0;
            const tokens5h = p.usage?.window_5h_tokens ?? 0;
            const sim5h = p.usage?.window_5h_sim_calls ?? 0;
            const isCooldown = p.status === "cooldown" && liveSec > 0;
            const isReady = p.status === "ready" || p.status === "active";

            // Visual activity fill: cooldown = 100% slate/amber; active usage scales gently up to 25 calls
            const fillPct = isCooldown
              ? Math.max(8, Math.round((liveSec / (5 * 3600)) * 100))
              : Math.min(100, calls5h > 0 ? Math.max(12, calls5h * 6) : 0);

            return (
              <button
                key={p.provider}
                type="button"
                onClick={() => onInspectSubscription(p.provider)}
                className="group w-full rounded-xl border border-tide-light/10 bg-surface/80 px-2.5 py-2 text-left hover:border-tide-light/25 hover:bg-elevated/80 transition-colors"
              >
                <div className="flex items-center justify-between gap-2 text-[11px]">
                  <span className="inline-flex items-center gap-1.5 font-medium text-slate-200">
                    <span
                      className={`h-2 w-2 rounded-full ${
                        isReady
                          ? "bg-tide-ready shadow-[0_0_6px_rgba(94,234,212,0.5)]"
                          : isCooldown
                          ? "bg-tide-cooldown"
                          : "bg-tide-amber"
                      }`}
                    />
                    {p.display_name}
                  </span>

                  {isCooldown ? (
                    <span className="inline-flex items-center gap-1 font-mono text-[10px] text-tide-amber">
                      <Clock className="h-2.5 w-2.5" />
                      {formatShortCountdown(liveSec)}
                    </span>
                  ) : !p.authenticated ? (
                    <span className="text-[10px] text-tide-amber">Fazer login</span>
                  ) : (
                    <span className="font-mono text-[10px] text-slate-400">
                      {calls5h} {calls5h === 1 ? "uso" : "usos"}
                      {tokens5h > 0 ? ` · ${formatCompactTokens(tokens5h)}` : ""}
                      {calls5h === 0 && sim5h > 0 ? ` (${sim5h} sim)` : ""}
                    </span>
                  )}
                </div>

                {/* Micro usage bar */}
                <div className="mt-1.5 h-1 w-full overflow-hidden rounded-full bg-abyss">
                  <div
                    className={`h-full rounded-full transition-all duration-300 ${
                      isCooldown
                        ? "bg-tide-amber/80"
                        : isReady
                        ? "bg-tide-action"
                        : "bg-slate-700"
                    }`}
                    style={{ width: `${fillPct}%` }}
                  />
                </div>
              </button>
            );
          })}
        </div>
      </div>
    </motion.aside>
  );
}
