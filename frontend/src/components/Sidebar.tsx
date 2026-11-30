import { useState } from "react";
import { motion } from "framer-motion";
import {
  GitBranch,
  Layers,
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
import type { BranchInfo, ChatThread, Run } from "../types";

export type ActiveView = "orchestrator" | "chat" | "customizations";

interface SidebarProps {
  collapsed: boolean;
  activeView: ActiveView;
  activeChatId: string | null;
  activeRunId: string | null;
  threads: ChatThread[];
  runs: Run[];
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
  onSelectRun: (runId: string) => Promise<void>;
  onSwitchBranch: (branchName: string, createNew?: boolean) => Promise<void>;
}

export function Sidebar({
  collapsed,
  activeView,
  activeChatId,
  activeRunId,
  threads,
  runs,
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
  onSelectRun,
  onSwitchBranch,
}: SidebarProps) {
  const [newBranchName, setNewBranchName] = useState("");
  const [creatingBranch, setCreatingBranch] = useState(false);

  const projectThreads = threads.filter((t) => t.kind === "project_branch");
  const normalThreads = threads.filter((t) => t.kind === "normal");

  if (collapsed) {
    return (
      <aside className="relative z-30 flex h-screen w-16 shrink-0 flex-col items-center border-r border-tide-light/10 bg-surface/85 backdrop-blur-md py-5 gap-3">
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
          title="Nova Conversa"
        >
          <Plus className="h-4 w-4" />
        </button>

        <div className="my-1 h-px w-8 bg-tide-light/10" />

        <button
          type="button"
          onClick={() => onSelectView("orchestrator")}
          className={`rounded-xl p-2.5 transition-colors ${
            activeView === "orchestrator"
              ? "bg-elevated text-tide-light border border-tide-light/25"
              : "text-slate-400 hover:bg-elevated/60 hover:text-slate-200"
          }`}
          title="Orquestrador Multi-Agentes"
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
          title="Customizações (Skills, MCPs, Regras)"
        >
          <SlidersHorizontal className="h-4 w-4" />
        </button>
      </aside>
    );
  }

  return (
    <motion.aside
      initial={false}
      animate={{ width: 276 }}
      transition={{ type: "spring", stiffness: 120, damping: 24, mass: 0.9 }}
      className="relative z-30 flex h-screen w-[276px] shrink-0 flex-col border-r border-tide-light/10 bg-surface/88 backdrop-blur-md"
    >
      {/* Header Brand */}
      <div className="flex items-center justify-between px-4 py-4 border-b border-tide-light/10">
        <div className="flex items-center gap-2.5">
          <div className="flex h-8 w-8 items-center justify-center rounded-xl bg-tide-action/15 border border-tide-light/25 text-tide-light">
            <Waves className="h-4 w-4" />
          </div>
          <div>
            <div className="text-sm font-semibold tracking-tight text-slate-100">
              Agent Tide
            </div>
            <div className="text-[10px] text-slate-500">Workspace Multi-Agentes</div>
          </div>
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

      {/* Primary Quick Actions */}
      <div className="grid grid-cols-2 gap-2 px-3 pt-3">
        <button
          type="button"
          onClick={() => void onNewNormalChat()}
          className="inline-flex items-center justify-center gap-1.5 rounded-xl bg-tide-action/20 border border-tide-action/40 px-2.5 py-2 text-xs font-medium text-tide-glacial hover:bg-tide-action/30 transition-colors"
        >
          <Plus className="h-3.5 w-3.5" />
          Nova Conversa
        </button>
        <button
          type="button"
          onClick={() => onSelectView("orchestrator")}
          className={`inline-flex items-center justify-center gap-1.5 rounded-xl border px-2.5 py-2 text-xs font-medium transition-colors ${
            activeView === "orchestrator"
              ? "border-tide-light/35 bg-elevated text-tide-light"
              : "border-tide-light/10 bg-abyss/60 text-slate-300 hover:bg-elevated"
          }`}
        >
          <Workflow className="h-3.5 w-3.5" />
          Orquestrador
        </button>
      </div>

      {/* Customizations Shortcut */}
      <div className="px-3 pt-2 pb-3 border-b border-tide-light/10">
        <button
          type="button"
          onClick={() => onSelectView("customizations")}
          className={`flex w-full items-center justify-between rounded-xl border px-3 py-2 text-xs font-medium transition-colors ${
            activeView === "customizations"
              ? "border-tide-light/35 bg-elevated text-tide-glacial"
              : "border-tide-light/10 bg-abyss/50 text-slate-300 hover:bg-elevated/70"
          }`}
        >
          <span className="inline-flex items-center gap-2">
            <SlidersHorizontal className="h-3.5 w-3.5 text-tide-light" />
            Customizações
          </span>
          <span className="font-mono text-[10px] text-slate-400">
            {skillsCount} skills · {mcpsCount} MCPs
          </span>
        </button>
      </div>

      {/* Scrollable Sections */}
      <div className="flex-1 overflow-y-auto px-3 py-3 space-y-5">
        {/* Section 1: Projetos por Branch */}
        <div>
          <div className="mb-2 flex items-center justify-between px-1">
            <span className="text-[10px] font-semibold uppercase tracking-wider text-slate-400">
              Projetos por Branch
            </span>
            <button
              type="button"
              onClick={() => void onNewProjectBranchChat(branchInfo?.current_branch)}
              className="inline-flex items-center gap-1 rounded-md px-1.5 py-0.5 text-[10px] text-tide-light hover:bg-elevated"
              title="Criar chat vinculado ao projeto e branch atual"
            >
              <Plus className="h-3 w-3" /> Chat
            </button>
          </div>

          {branchInfo?.is_git_repo && (
            <div className="mb-2.5 rounded-xl border border-tide-light/10 bg-abyss/70 p-2.5 space-y-2">
              <div className="flex items-center justify-between gap-2">
                <span className="text-xs font-medium text-slate-200 truncate">
                  {branchInfo.project_name}
                </span>
                <span className="inline-flex items-center gap-1 rounded-full border border-tide-ready/30 bg-tide-ready/10 px-2 py-0.5 font-mono text-[10px] text-tide-ready">
                  <GitBranch className="h-2.5 w-2.5" />
                  {branchInfo.current_branch}
                </span>
              </div>

              <div className="flex items-center gap-1.5">
                <select
                  aria-label="Selecionar branch do projeto"
                  value={branchInfo.current_branch}
                  onChange={(e) => void onSwitchBranch(e.target.value, false)}
                  className="flex-1 rounded-lg border border-tide-light/10 bg-surface px-2 py-1 font-mono text-[11px] text-slate-300 focus:outline-none focus:border-tide-action"
                >
                  {branchInfo.branches.map((b) => (
                    <option key={b} value={b}>
                      {b}
                    </option>
                  ))}
                </select>
                <button
                  type="button"
                  onClick={() => setCreatingBranch((v) => !v)}
                  className="rounded-lg border border-tide-light/15 bg-elevated px-2 py-1 text-[10px] text-tide-glacial hover:border-tide-light/30"
                  title="Nova branch"
                >
                  + branch
                </button>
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
                  className="flex gap-1.5"
                >
                  <input
                    type="text"
                    value={newBranchName}
                    onChange={(e) => setNewBranchName(e.target.value)}
                    placeholder="feat/nome-branch"
                    className="flex-1 rounded-lg border border-tide-light/15 bg-surface px-2 py-1 font-mono text-[11px] text-slate-200 placeholder:text-slate-500 focus:outline-none"
                  />
                  <button
                    type="submit"
                    className="rounded-lg bg-tide-action/25 px-2 py-1 text-[10px] font-medium text-tide-glacial"
                  >
                    Criar
                  </button>
                </form>
              )}
            </div>
          )}

          <div className="space-y-1">
            {projectThreads.length === 0 ? (
              <p className="px-2 py-1.5 text-[11px] text-slate-500">
                Sem chats de branch ainda. Clique em <span className="text-tide-light">+ Chat</span> acima.
              </p>
            ) : (
              projectThreads.map((t) => (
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
                      ? "bg-elevated text-tide-glacial border border-tide-light/20"
                      : "text-slate-300 hover:bg-elevated/60 border border-transparent"
                  }`}
                >
                  <div className="min-w-0 flex-1">
                    <div className="truncate font-medium">{t.title}</div>
                    <div className="mt-0.5 flex items-center gap-1.5 font-mono text-[10px] text-slate-500">
                      <GitBranch className="h-2.5 w-2.5 text-tide-ready" />
                      <span className="truncate">{t.branch_name || "main"}</span>
                      <span>· {t.provider}</span>
                    </div>
                  </div>
                  <div className="hidden items-center gap-1 group-hover:flex">
                    <button
                      type="button"
                      onClick={(e) => {
                        e.stopPropagation();
                        void onTogglePinChat(t);
                      }}
                      className={`p-1 rounded hover:bg-abyss ${t.pinned ? "text-tide-amber" : "text-slate-500"}`}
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
                      className="p-1 rounded text-slate-500 hover:bg-abyss hover:text-tide-amber"
                      title="Excluir"
                    >
                      <Trash2 className="h-3 w-3" />
                    </button>
                  </div>
                </div>
              ))
            )}
          </div>
        </div>

        {/* Section 2: Conversas Normais */}
        <div>
          <div className="mb-2 flex items-center justify-between px-1">
            <span className="text-[10px] font-semibold uppercase tracking-wider text-slate-400">
              Conversas Normais
            </span>
            <span className="font-mono text-[10px] text-slate-500">
              {normalThreads.length}
            </span>
          </div>

          <div className="space-y-1">
            {normalThreads.length === 0 ? (
              <p className="px-2 py-1.5 text-[11px] text-slate-500">
                Inicie uma conversa livre com Gemini, Claude ou ChatGPT.
              </p>
            ) : (
              normalThreads.map((t) => (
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
                      ? "bg-elevated text-tide-glacial border border-tide-light/20"
                      : "text-slate-300 hover:bg-elevated/60 border border-transparent"
                  }`}
                >
                  <div className="flex items-center gap-2 min-w-0 flex-1">
                    <MessageSquare className="h-3.5 w-3.5 shrink-0 text-slate-500" />
                    <div className="min-w-0 flex-1">
                      <div className="truncate">{t.title}</div>
                      <div className="font-mono text-[10px] text-slate-500 truncate">
                        {t.provider} · {t.model || "padrão"}
                      </div>
                    </div>
                  </div>
                  <div className="hidden items-center gap-1 group-hover:flex">
                    <button
                      type="button"
                      onClick={(e) => {
                        e.stopPropagation();
                        void onTogglePinChat(t);
                      }}
                      className={`p-1 rounded hover:bg-abyss ${t.pinned ? "text-tide-amber" : "text-slate-500"}`}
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
                      className="p-1 rounded text-slate-500 hover:bg-abyss hover:text-tide-amber"
                      title="Excluir"
                    >
                      <Trash2 className="h-3 w-3" />
                    </button>
                  </div>
                </div>
              ))
            )}
          </div>
        </div>

        {/* Section 3: Runs Orquestradas Recentes */}
        {runs.length > 0 && (
          <div>
            <div className="mb-2 flex items-center justify-between px-1">
              <span className="text-[10px] font-semibold uppercase tracking-wider text-slate-400">
                Runs Orquestradas
              </span>
              <span className="font-mono text-[10px] text-slate-500">{runs.length}</span>
            </div>
            <div className="space-y-1">
              {runs.slice(0, 8).map((r) => (
                <button
                  key={r.id}
                  type="button"
                  onClick={() => void onSelectRun(r.id)}
                  className={`flex w-full items-center gap-2 rounded-xl px-2.5 py-2 text-left text-xs transition-colors ${
                    activeView === "orchestrator" && activeRunId === r.id
                      ? "bg-elevated text-tide-glacial border border-tide-light/20"
                      : "text-slate-400 hover:bg-elevated/60 hover:text-slate-200 border border-transparent"
                  }`}
                >
                  <Layers className="h-3.5 w-3.5 shrink-0 text-tide-light/70" />
                  <div className="min-w-0 flex-1">
                    <div className="truncate">{r.title}</div>
                    <div className="font-mono text-[10px] text-slate-500">
                      {r.status} · {r.mode}
                    </div>
                  </div>
                </button>
              ))}
            </div>
          </div>
        )}
      </div>
    </motion.aside>
  );
}
