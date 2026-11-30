import { useEffect, useState } from "react";
import { AnimatePresence, motion } from "framer-motion";
import {
  Activity,
  Clock,
  Folder,
  FolderPlus,
  ListFilter,
  PanelLeftClose,
  PanelLeftOpen,
  Plus,
  Settings,
  SlidersHorizontal,
  Trash2,
  Waves,
  Workflow,
  X,
} from "lucide-react";
import type { ChatThread, ProjectItem, ProviderInfo } from "../types";

export type ActiveView = "chat" | "orchestrator_settings" | "customizations" | "settings";

interface SidebarProps {
  collapsed: boolean;
  activeView: ActiveView;
  activeChatId: string | null;
  userName?: string;
  projects: ProjectItem[];
  discoveredProjects: Array<{ name: string; path: string }>;
  threads: ChatThread[];
  providers: ProviderInfo[];
  skillsCount: number;
  mcpsCount: number;
  addProjectModalOpen: boolean;
  onSetAddProjectModalOpen: (open: boolean) => void;
  onToggleCollapse: () => void;
  onSelectView: (view: ActiveView) => void;
  onNewNormalChat: () => Promise<void>;
  onNewProjectChat: (projectPath: string) => Promise<void>;
  onSelectChat: (threadId: string) => Promise<void>;
  onDeleteChat: (threadId: string) => Promise<void>;
  onAddProject: (path: string, name?: string) => Promise<void>;
  onDeleteProject: (projectId: string) => Promise<void>;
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

function formatRelativeTime(iso: string): string {
  const diffSec = Math.max(0, Math.floor((Date.now() - new Date(iso).getTime()) / 1000));
  if (diffSec < 60) return "agora";
  const mins = Math.floor(diffSec / 60);
  if (mins < 60) return `${mins}m`;
  const hrs = Math.floor(mins / 60);
  if (hrs < 24) return `${hrs}h`;
  return `${Math.floor(hrs / 24)}d`;
}

export function Sidebar({
  collapsed,
  activeView,
  activeChatId,
  userName = "",
  projects,
  discoveredProjects,
  threads,
  providers,
  skillsCount,
  mcpsCount,
  addProjectModalOpen,
  onSetAddProjectModalOpen,
  onToggleCollapse,
  onSelectView,
  onNewNormalChat,
  onNewProjectChat,
  onSelectChat,
  onDeleteChat,
  onAddProject,
  onDeleteProject,
  onInspectSubscription,
}: SidebarProps) {
  const [filterProjectPath, setFilterProjectPath] = useState<string | null>(null);
  const [customPath, setCustomPath] = useState("");
  const [tick, setTick] = useState(0);

  useEffect(() => {
    const id = setInterval(() => setTick((t) => t + 1), 15000);
    return () => clearInterval(id);
  }, []);

  const getLiveSeconds = (p: ProviderInfo): number => {
    void tick;
    if (p.status !== "cooldown" || !p.cooldown_until) return p.remaining_seconds;
    return Math.max(
      0,
      Math.floor((new Date(p.cooldown_until).getTime() - Date.now()) / 1000)
    );
  };

  const visibleThreads = filterProjectPath
    ? threads.filter((t) => t.project_dir === filterProjectPath)
    : threads;

  const projectNameMap = new Map(projects.map((p) => [p.path, p.name]));
  const savedPaths = new Set(projects.map((p) => p.path.toLowerCase()));
  const unaddedDiscovered = discoveredProjects.filter(
    (d) => !savedPaths.has(d.path.toLowerCase())
  );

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
          title="Orquestrador"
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

        <button
          type="button"
          onClick={() => onSelectView("settings")}
          className={`rounded-xl p-2.5 transition-colors ${
            activeView === "settings"
              ? "bg-elevated text-tide-light border border-tide-light/25"
              : "text-slate-400 hover:bg-elevated/60 hover:text-slate-200"
          }`}
          title="Configurações"
        >
          <Settings className="h-4 w-4" />
        </button>

        <div className="mt-auto flex flex-col gap-2 pb-1">
          {providers.map((p) => (
            <button
              key={p.provider}
              type="button"
              onClick={() => onInspectSubscription(p.provider)}
              title={`${p.display_name} — ver uso e assinatura`}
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
    <>
      <motion.aside
        initial={false}
        animate={{ width: 276 }}
        transition={{ type: "spring", stiffness: 140, damping: 26, mass: 0.9 }}
        className="relative z-30 flex h-screen w-[276px] shrink-0 flex-col border-r border-tide-light/10 bg-[#09101B]/95 backdrop-blur-xl"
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

        {/* Workspace Global Tabs */}
        <nav className="px-3 pb-3 space-y-0.5 border-b border-tide-light/10">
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

          <button
            type="button"
            onClick={() => onSelectView("settings")}
            className={`flex w-full items-center justify-between rounded-xl px-3 py-2 text-xs font-medium transition-colors ${
              activeView === "settings"
                ? "bg-elevated text-tide-glacial border border-tide-light/20"
                : "text-slate-300 hover:bg-elevated/60 border border-transparent"
            }`}
          >
            <span className="inline-flex items-center gap-2.5">
              <Settings className="h-3.5 w-3.5 text-tide-light" />
              Configurações
            </span>
            <span className="max-w-[78px] truncate text-[10px] text-slate-500">
              {userName || "Perfil"}
            </span>
          </button>
        </nav>

        {/* Scrollable Projects + Conversations (Exact Image 2 clean hierarchy!) */}
        <div className="flex-1 overflow-y-auto px-3 py-3 space-y-5">
          {/* Projects */}
          <div>
            <div className="mb-1.5 flex items-center justify-between px-1.5">
              <span className="text-xs font-semibold text-slate-300">Projetos</span>
              <div className="flex items-center gap-1">
                {filterProjectPath && (
                  <button
                    type="button"
                    onClick={() => setFilterProjectPath(null)}
                    className="rounded-md p-1 text-tide-light hover:bg-elevated"
                    title="Limpar filtro de projeto"
                  >
                    <ListFilter className="h-3.5 w-3.5" />
                  </button>
                )}
                <button
                  type="button"
                  onClick={() => onSetAddProjectModalOpen(true)}
                  className="rounded-md p-1 text-slate-400 hover:bg-elevated hover:text-tide-light transition-colors"
                  title="Adicionar projeto local"
                  aria-label="Adicionar projeto local"
                >
                  <FolderPlus className="h-3.5 w-3.5" />
                </button>
              </div>
            </div>

            <div className="space-y-0.5">
              {projects.map((proj) => {
                const isFiltered = filterProjectPath === proj.path;
                return (
                  <div
                    key={proj.id}
                    onClick={() =>
                      setFilterProjectPath((cur) => (cur === proj.path ? null : proj.path))
                    }
                    role="button"
                    tabIndex={0}
                    onKeyDown={(e) => {
                      if (e.key === "Enter") {
                        setFilterProjectPath((cur) => (cur === proj.path ? null : proj.path));
                      }
                    }}
                    className={`group flex cursor-pointer items-center justify-between gap-2 rounded-xl px-2.5 py-2 text-xs transition-colors ${
                      isFiltered
                        ? "bg-elevated text-tide-glacial border border-tide-light/20"
                        : "text-slate-300 hover:bg-elevated/60 border border-transparent"
                    }`}
                  >
                    <div className="flex items-center gap-2.5 min-w-0">
                      <Folder
                        className={`h-3.5 w-3.5 shrink-0 ${
                          isFiltered ? "text-tide-light" : "text-slate-500"
                        }`}
                      />
                      <span className="truncate font-medium">{proj.name}</span>
                    </div>

                    <div className="flex items-center gap-0.5 opacity-0 group-hover:opacity-100 transition-opacity">
                      <button
                        type="button"
                        onClick={(e) => {
                          e.stopPropagation();
                          void onDeleteProject(proj.id);
                        }}
                        className="rounded-md p-1 text-slate-500 hover:bg-abyss hover:text-tide-amber"
                        title="Remover da lista"
                      >
                        <Trash2 className="h-3 w-3" />
                      </button>
                      <button
                        type="button"
                        onClick={(e) => {
                          e.stopPropagation();
                          void onNewProjectChat(proj.path);
                        }}
                        className="rounded-md p-1 text-slate-400 hover:bg-abyss hover:text-tide-light"
                        title={`Nova conversa em ${proj.name}`}
                      >
                        <Plus className="h-3.5 w-3.5" />
                      </button>
                    </div>
                  </div>
                );
              })}
            </div>
          </div>

          {/* Conversations */}
          <div>
            <div className="mb-1.5 flex items-center justify-between px-1.5">
              <span className="text-xs font-semibold text-slate-300">
                Conversas
                {filterProjectPath && (
                  <span className="ml-1.5 font-normal text-[10px] text-tide-light">
                    ({projectNameMap.get(filterProjectPath) ?? "filtro"})
                  </span>
                )}
              </span>
              <button
                type="button"
                onClick={() =>
                  filterProjectPath
                    ? void onNewProjectChat(filterProjectPath)
                    : void onNewNormalChat()
                }
                className="rounded-md p-1 text-slate-400 hover:bg-elevated hover:text-tide-light transition-colors"
                title="Nova conversa"
                aria-label="Nova conversa"
              >
                <Plus className="h-3.5 w-3.5" />
              </button>
            </div>

            <div className="space-y-0.5">
              {visibleThreads.length === 0 ? (
                <p className="px-2.5 py-2 text-[11px] text-slate-500">
                  Nenhuma conversa ainda. Clique em + acima.
                </p>
              ) : (
                visibleThreads.map((t) => {
                  const projLabel =
                    t.project_dir
                      ? projectNameMap.get(t.project_dir) ||
                        t.project_dir.split(/[\\/]/).pop()
                      : "";
                  const isActive = activeView === "chat" && activeChatId === t.id;
                  return (
                    <div
                      key={t.id}
                      onClick={() => void onSelectChat(t.id)}
                      role="button"
                      tabIndex={0}
                      onKeyDown={(e) => {
                        if (e.key === "Enter") void onSelectChat(t.id);
                      }}
                      className={`group flex cursor-pointer items-start justify-between gap-2 rounded-xl px-2.5 py-2 text-xs transition-colors ${
                        isActive
                          ? "bg-elevated text-slate-50 border border-tide-light/20"
                          : "text-slate-300 hover:bg-elevated/55 border border-transparent"
                      }`}
                    >
                      <div className="min-w-0 flex-1">
                        <div className="flex items-center gap-1.5">
                          {t.orchestrator_enabled && (
                            <Waves className="h-3 w-3 shrink-0 text-tide-action" />
                          )}
                          <span className="truncate font-normal">{t.title}</span>
                        </div>
                        {projLabel && (
                          <div className="mt-0.5 flex items-center gap-1.5 text-[11px] text-slate-500">
                            <Folder className="h-3 w-3 shrink-0" />
                            <span className="truncate">{projLabel}</span>
                          </div>
                        )}
                      </div>

                      <div className="flex items-center gap-1 shrink-0 pt-0.5">
                        <span className="text-[10px] text-slate-500 group-hover:hidden">
                          {formatRelativeTime(t.updated_at)}
                        </span>
                        <button
                          type="button"
                          onClick={(e) => {
                            e.stopPropagation();
                            void onDeleteChat(t.id);
                          }}
                          className="hidden group-hover:inline-flex rounded-md p-0.5 text-slate-500 hover:text-tide-amber"
                          title="Excluir conversa"
                        >
                          <Trash2 className="h-3 w-3" />
                        </button>
                      </div>
                    </div>
                  );
                })
              )}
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

      {/* Add Local Project Modal */}
      <AnimatePresence>
        {addProjectModalOpen && (
          <motion.div
            initial={{ opacity: 0 }}
            animate={{ opacity: 1 }}
            exit={{ opacity: 0 }}
            onClick={() => onSetAddProjectModalOpen(false)}
            className="fixed inset-0 z-50 flex items-center justify-center bg-abyss/75 backdrop-blur-sm p-4"
          >
            <motion.div
              initial={{ opacity: 0, scale: 0.96, y: 8 }}
              animate={{ opacity: 1, scale: 1, y: 0 }}
              exit={{ opacity: 0, scale: 0.96, y: 8 }}
              onClick={(e) => e.stopPropagation()}
              className="w-full max-w-md rounded-2xl border border-tide-light/18 bg-[#0D1726]/98 p-6 shadow-2xl space-y-4"
            >
              <div className="flex items-center justify-between">
                <h2 className="text-sm font-semibold text-slate-100">
                  Adicionar Projeto Local
                </h2>
                <button
                  type="button"
                  onClick={() => onSetAddProjectModalOpen(false)}
                  className="rounded-lg p-1 text-slate-400 hover:bg-elevated hover:text-slate-100"
                >
                  <X className="h-4 w-4" />
                </button>
              </div>

              <form
                onSubmit={async (e) => {
                  e.preventDefault();
                  if (!customPath.trim()) return;
                  await onAddProject(customPath.trim());
                  setCustomPath("");
                  onSetAddProjectModalOpen(false);
                }}
                className="flex gap-2"
              >
                <input
                  type="text"
                  value={customPath}
                  onChange={(e) => setCustomPath(e.target.value)}
                  placeholder="Caminho da pasta do projeto..."
                  className="flex-1 rounded-xl border border-tide-light/15 bg-abyss/80 px-3 py-2 font-mono text-xs text-slate-100 placeholder:text-slate-500 focus:outline-none focus:border-tide-action"
                />
                <button
                  type="submit"
                  disabled={!customPath.trim()}
                  className="rounded-xl bg-tide-action px-3.5 py-2 text-xs font-semibold text-abyss hover:bg-tide-light disabled:opacity-45"
                >
                  Adicionar
                </button>
              </form>

              {unaddedDiscovered.length > 0 && (
                <div className="space-y-2">
                  <div className="text-[10px] font-semibold uppercase tracking-wider text-slate-500">
                    Repositórios Git detectados nesta máquina
                  </div>
                  <div className="max-h-56 overflow-y-auto space-y-1">
                    {unaddedDiscovered.map((d) => (
                      <button
                        key={d.path}
                        type="button"
                        onClick={async () => {
                          await onAddProject(d.path, d.name);
                          onSetAddProjectModalOpen(false);
                        }}
                        className="flex w-full items-center justify-between gap-2 rounded-xl border border-tide-light/10 bg-abyss/60 px-3 py-2 text-left hover:border-tide-light/25 hover:bg-elevated transition-colors"
                      >
                        <div className="flex items-center gap-2 min-w-0">
                          <Folder className="h-3.5 w-3.5 shrink-0 text-tide-light" />
                          <div className="min-w-0">
                            <div className="text-xs font-medium text-slate-100 truncate">
                              {d.name}
                            </div>
                            <div className="font-mono text-[10px] text-slate-500 truncate">
                              {d.path}
                            </div>
                          </div>
                        </div>
                        <Plus className="h-3.5 w-3.5 shrink-0 text-tide-light" />
                      </button>
                    ))}
                  </div>
                </div>
              )}
            </motion.div>
          </motion.div>
        )}
      </AnimatePresence>
    </>
  );
}
