import { memo, useEffect, useMemo, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { AnimatePresence, motion } from "framer-motion";
import {
  Activity,
  ArrowDown,
  ArrowUp,
  Check,
  ChevronDown,
  Clock,
  Folder,
  FolderPlus,
  GripVertical,
  MoreHorizontal,
  Palette,
  PanelLeftClose,
  PanelLeftOpen,
  Pencil,
  Pin,
  PinOff,
  Plus,
  RefreshCw,
  Settings,
  SlidersHorizontal,
  Trash2,
  Waves,
  Workflow,
  X,
} from "lucide-react";
import { CHAT_COLORS, getChatColorSpec } from "../chatColors";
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
  onRenameChat: (threadId: string, title: string) => Promise<void>;
  onTogglePinChat: (threadId: string, pinned: boolean) => Promise<void>;
  onSetChatColor: (threadId: string, color: string) => Promise<void>;
  onReorderChats: (threadIds: string[]) => Promise<void>;
  onAddProject: (path: string, name?: string) => Promise<void>;
  onDeleteProject: (projectId: string) => Promise<void>;
  onInspectSubscription: (providerId: string) => void;
  onRefreshUsage: (provider?: string) => Promise<void>;
}

function formatShortCountdown(seconds: number): string {
  if (seconds <= 0) return "";
  const d = Math.floor(seconds / 86400);
  const h = Math.floor((seconds % 86400) / 3600);
  const m = Math.floor((seconds % 3600) / 60);
  if (d > 0) return `${d}d ${h}h`;
  if (h > 0) return `${h}h ${String(m).padStart(2, "0")}m`;
  if (m > 0) return `${m}m`;
  return "<1m";
}

function formatResetEta(iso?: string | null): string {
  if (!iso) return "";
  const ms = new Date(iso).getTime() - Date.now();
  if (!Number.isFinite(ms) || ms <= 0) return "";
  return formatShortCountdown(Math.floor(ms / 1000));
}

function quotaToneClass(remainingPct: number): { text: string; bar: string } {
  if (remainingPct <= 15) {
    return { text: "text-rose-400", bar: "bg-rose-500" };
  }
  if (remainingPct <= 35) {
    return { text: "text-tide-amber", bar: "bg-tide-amber" };
  }
  return { text: "text-tide-ready", bar: "bg-tide-ready" };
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

function projectKey(path: string): string {
  const slashed = path.trim().replace(/\\/g, "/");
  if (!slashed) return "";
  const normalized = slashed.replace(/\/+$/, "") || "/";
  return /^(?:[a-z]:|\/\/)/i.test(slashed) ? normalized.toLowerCase() : normalized;
}

interface ProjectGroup {
  key: string;
  path: string;
  name: string;
  projectId?: string;
  threads: ChatThread[];
}

export const Sidebar = memo(function Sidebar({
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
  onRenameChat,
  onTogglePinChat,
  onSetChatColor,
  onReorderChats,
  onAddProject,
  onDeleteProject,
  onInspectSubscription,
  onRefreshUsage,
}: SidebarProps) {
  const [collapsedProjects, setCollapsedProjects] = useState<Set<string>>(() => new Set());
  const [customPath, setCustomPath] = useState("");
  const [tick, setTick] = useState(0);
  const [refreshingUsage, setRefreshingUsage] = useState(false);

  // Conversation management: inline rename, portal context menu, drag-and-drop reorder
  const [editingThreadId, setEditingThreadId] = useState<string | null>(null);
  const [renameDraft, setRenameDraft] = useState("");
  const [menuState, setMenuState] = useState<{
    threadId: string;
    top: number;
    left: number;
  } | null>(null);
  const [draggingId, setDraggingId] = useState<string | null>(null);
  const [dragOverId, setDragOverId] = useState<string | null>(null);
  const menuRef = useRef<HTMLDivElement | null>(null);
  const activeProjectKey = projectKey(threads.find((thread) => thread.id === activeChatId)?.project_dir ?? "");

  useEffect(() => {
    setCollapsedProjects((current) => {
      if (!current.has(activeProjectKey)) return current;
      const next = new Set(current);
      next.delete(activeProjectKey);
      return next;
    });
  }, [activeChatId, activeProjectKey]);

  useEffect(() => {
    const id = setInterval(() => {
      if (document.visibilityState === "visible") {
        setTick((t) => t + 1);
      }
    }, 15000);
    return () => clearInterval(id);
  }, []);

  useEffect(() => {
    if (!menuState) return;
    const onDown = (e: MouseEvent) => {
      if (menuRef.current && !menuRef.current.contains(e.target as Node)) {
        setMenuState(null);
      }
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") setMenuState(null);
    };
    document.addEventListener("mousedown", onDown);
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("mousedown", onDown);
      document.removeEventListener("keydown", onKey);
    };
  }, [menuState]);

  const openThreadMenu = (threadId: string, anchorRect: DOMRect) => {
    const menuWidth = 224;
    const menuHeight = 250;
    const left = Math.min(
      window.innerWidth - menuWidth - 12,
      Math.max(12, anchorRect.right + 6)
    );
    const top = Math.min(
      window.innerHeight - menuHeight - 12,
      Math.max(12, anchorRect.top)
    );
    setMenuState((cur) =>
      cur?.threadId === threadId ? null : { threadId, top, left }
    );
  };

  const startRename = (t: ChatThread) => {
    setMenuState(null);
    setEditingThreadId(t.id);
    setRenameDraft(t.title);
  };

  const commitRename = async (threadId: string) => {
    const clean = renameDraft.trim();
    setEditingThreadId(null);
    if (!clean) return;
    const original = threads.find((t) => t.id === threadId);
    if (original && original.title === clean) return;
    await onRenameChat(threadId, clean);
  };

  const moveThreadInGroup = async (threadId: string, direction: -1 | 1) => {
    const target = threads.find((t) => t.id === threadId);
    if (!target) return;
    const key = projectKey(target.project_dir);
    const sameGroup = threads.filter((t) => projectKey(t.project_dir) === key && t.pinned === target.pinned);
    const idx = sameGroup.findIndex((t) => t.id === threadId);
    const nextIdx = idx + direction;
    if (idx < 0 || nextIdx < 0 || nextIdx >= sameGroup.length) return;

    const reorderedGroup = [...sameGroup];
    const [item] = reorderedGroup.splice(idx, 1);
    reorderedGroup.splice(nextIdx, 0, item);

    await saveGroupOrder(reorderedGroup);
  };

  const saveGroupOrder = (group: ChatThread[]) => {
    const ids = new Set(group.map((thread) => thread.id));
    let index = 0;
    return onReorderChats(threads.map((thread) => ids.has(thread.id) ? group[index++].id : thread.id));
  };

  const handleDropReorder = async (sourceId: string, targetId: string) => {
    if (!sourceId || !targetId || sourceId === targetId) return;
    const source = threads.find((t) => t.id === sourceId);
    const target = threads.find((t) => t.id === targetId);
    if (!source || !target) return;
    const key = projectKey(target.project_dir);
    if (projectKey(source.project_dir) !== key) return;

    // If dropped onto a different pin section, align pin state smoothly first
    const targetPinned = target.pinned;
    if (source.pinned !== targetPinned) {
      await onTogglePinChat(source.id, targetPinned);
    }

    const group = threads.filter((t) => t.id !== source.id && t.pinned === targetPinned && projectKey(t.project_dir) === key);
    const insertAt = group.findIndex((t) => t.id === target.id);
    group.splice(insertAt, 0, source);
    await saveGroupOrder(group);
  };

  const getLiveSeconds = (p: ProviderInfo): number => {
    void tick;
    if (p.status !== "cooldown" || !p.cooldown_until) return p.remaining_seconds;
    return Math.max(
      0,
      Math.floor((new Date(p.cooldown_until).getTime() - Date.now()) / 1000)
    );
  };

  const visibleThreads = useMemo(
    () =>
      threads.filter(
        (t) =>
          (t.message_count ?? 0) > 0 ||
          Boolean(t.linked_run_id) ||
          (Boolean(t.title?.trim()) && t.title.trim() !== "Nova Conversa")
      ),
    [threads]
  );

  const { registeredGroups, otherGroups, looseThreads } = useMemo(() => {
    const groups = new Map<string, ProjectGroup>();
    for (const project of projects) {
      const key = projectKey(project.path);
      groups.set(key, { key, path: project.path, name: project.name, projectId: project.id, threads: [] });
    }

    const looseThreads: ChatThread[] = [];
    for (const thread of visibleThreads) {
      const key = projectKey(thread.project_dir);
      if (!key) {
        looseThreads.push(thread);
        continue;
      }
      let group = groups.get(key);
      if (!group) {
        const path = thread.project_dir;
        const name = path.split(/[\\/]/).filter(Boolean).pop() ?? path;
        group = { key, path, name, threads: [] };
        groups.set(key, group);
      }
      group.threads.push(thread);
    }

    const projectGroups = [...groups.values()];
    return {
      registeredGroups: projectGroups.filter((group) => group.projectId),
      otherGroups: projectGroups.filter((group) => !group.projectId),
      looseThreads,
    };
  }, [projects, visibleThreads]);
  const unaddedDiscovered = useMemo(() => {
    const savedPaths = new Set(projects.map((p) => p.path.toLowerCase()));
    return discoveredProjects.filter((d) => !savedPaths.has(d.path.toLowerCase()));
  }, [projects, discoveredProjects]);

  const draggedThread = threads.find((thread) => thread.id === draggingId);
  const renderThread = (t: ChatThread) => {
    const isActive = activeView === "chat" && activeChatId === t.id;
    const isEditing = editingThreadId === t.id;
    const isDragging = draggingId === t.id;
    const isDragOver = dragOverId === t.id && draggingId !== t.id;
    const colorSpec = getChatColorSpec(t.color);
    const canDropInGroup = draggedThread && projectKey(draggedThread.project_dir) === projectKey(t.project_dir);

    return (
      <div
        key={t.id}
        draggable={!isEditing}
        onDragStart={(e) => {
          setDraggingId(t.id);
          e.dataTransfer.effectAllowed = "move";
          e.dataTransfer.setData("text/plain", t.id);
        }}
        onDragOver={(e) => {
          if (draggingId === t.id || !canDropInGroup) return;
          e.preventDefault();
          e.dataTransfer.dropEffect = "move";
          if (dragOverId !== t.id) setDragOverId(t.id);
        }}
        onDragLeave={() => {
          if (dragOverId === t.id) setDragOverId(null);
        }}
        onDrop={(e) => {
          e.preventDefault();
          const srcId =
            draggingId || e.dataTransfer.getData("text/plain");
          setDraggingId(null);
          setDragOverId(null);
          if (srcId) void handleDropReorder(srcId, t.id);
        }}
        onDragEnd={() => {
          setDraggingId(null);
          setDragOverId(null);
        }}
        onClick={() => {
          if (!isEditing) void onSelectChat(t.id);
        }}
        onContextMenu={(e) => {
          e.preventDefault();
          openThreadMenu(t.id, e.currentTarget.getBoundingClientRect());
        }}
        role="button"
        aria-current={isActive ? "true" : undefined}
        tabIndex={0}
        onKeyDown={(e) => {
          if (e.key === "Enter" && !isEditing) void onSelectChat(t.id);
        }}
        className={`group relative flex cursor-pointer items-start justify-between gap-1.5 rounded-xl px-2 py-2 text-xs transition-colors border ${
          isActive
            ? `${colorSpec.id ? colorSpec.activeBorderClass : "bg-elevated border-tide-light/20"} text-slate-50`
            : `${colorSpec.id ? colorSpec.rowTintClass : "hover:bg-elevated/55"} text-slate-300 border-transparent`
        } ${isDragging ? "opacity-45 scale-[0.98]" : ""} ${
          isDragOver ? "ring-2 ring-tide-light/70 ring-offset-1 ring-offset-[#09101B]" : ""
        }`}
      >
        {/* Subtle left color accent stripe */}
        {colorSpec.id && (
          <span
            aria-hidden="true"
            className={`absolute left-0.5 top-2 bottom-2 w-1 rounded-full ${colorSpec.barClass}`}
          />
        )}

        {/* Subtle drag handle on hover */}
        <span
          className="mt-0.5 -ml-0.5 hidden shrink-0 cursor-grab text-slate-600 group-hover:inline-flex active:cursor-grabbing"
          title="Arraste para reordenar"
        >
          <GripVertical className="h-3 w-3" />
        </span>

        <div className={`min-w-0 flex-1 ${colorSpec.id ? "pl-1" : ""}`}>
          {isEditing ? (
            <input
              type="text"
              autoFocus
              value={renameDraft}
              onClick={(e) => e.stopPropagation()}
              onChange={(e) => setRenameDraft(e.target.value)}
              onBlur={() => void commitRename(t.id)}
              onKeyDown={(e) => {
                e.stopPropagation();
                if (e.key === "Enter") {
                  e.preventDefault();
                  void commitRename(t.id);
                } else if (e.key === "Escape") {
                  setEditingThreadId(null);
                }
              }}
              aria-label="Novo nome da conversa"
              className="w-full rounded-md border border-tide-light/45 bg-abyss px-1.5 py-0.5 text-xs text-slate-100 focus:outline-none"
            />
          ) : (
            <div
              className="flex items-center gap-1.5"
              onDoubleClick={(e) => {
                e.stopPropagation();
                startRename(t);
              }}
              title="Clique para abrir · duplo clique para renomear"
            >
              {t.pinned && (
                <Pin className="h-2.5 w-2.5 shrink-0 text-tide-light" />
              )}
              {t.orchestrator_enabled && (
                <Waves className="h-3 w-3 shrink-0 text-tide-action" />
              )}
              <span className="truncate font-normal">{t.title}</span>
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
              openThreadMenu(t.id, e.currentTarget.getBoundingClientRect());
            }}
            className={`rounded-md p-0.5 text-slate-400 hover:bg-abyss hover:text-tide-light transition-colors inline-flex ${
              menuState?.threadId === t.id
                ? "bg-abyss text-tide-light opacity-100"
                : "opacity-100 sm:opacity-0 sm:group-hover:opacity-100 sm:group-focus-within:opacity-100"
            }`}
            title="Opções da conversa (fixar, cor, renomear, reordenar)"
            aria-label={`Opções da conversa ${t.title}`}
          >
            <MoreHorizontal className="h-3.5 w-3.5" />
          </button>
        </div>
      </div>
    );
  };

  const renderProjectGroup = ({ key, path, name, projectId, threads: projectThreads }: ProjectGroup) => {
    const expanded = !collapsedProjects.has(key);
    const listId = `project-chats-${encodeURIComponent(key)}`;

    return (
      <div key={key} role="group" aria-label={name}>
        <div className="group flex items-center gap-1 rounded-lg hover:bg-elevated/60 focus-within:bg-elevated/60">
          <button
            type="button"
            aria-expanded={expanded}
            aria-controls={listId}
            title={path}
            onClick={() => setCollapsedProjects((current) => {
              const next = new Set(current);
              if (next.has(key)) next.delete(key);
              else next.add(key);
              return next;
            })}
            className="flex min-w-0 flex-1 items-center gap-2 px-2 py-2 text-left text-xs font-medium text-slate-300"
          >
            <ChevronDown className={`h-3 w-3 shrink-0 text-slate-500 ${expanded ? "" : "-rotate-90"}`} />
            <Folder className="h-3.5 w-3.5 shrink-0 text-slate-400" />
            <span className="truncate">{name}</span>
          </button>
          <div className="flex shrink-0 items-center gap-0.5 pr-1 sm:opacity-0 group-hover:opacity-100 group-focus-within:opacity-100">
            <button
              type="button"
              onClick={() => void onNewProjectChat(path)}
              className="rounded-md p-1 text-slate-400 hover:bg-abyss hover:text-tide-light"
              title={`Nova conversa em ${name}`}
              aria-label={`Nova conversa em ${name}`}
            >
              <Plus className="h-3.5 w-3.5" />
            </button>
            {projectId && (
              <button
                type="button"
                onClick={() => void onDeleteProject(projectId)}
                className="rounded-md p-1 text-slate-500 hover:bg-abyss hover:text-tide-amber"
                title="Remover da lista"
                aria-label={`Remover ${name} da lista`}
              >
                <Trash2 className="h-3 w-3" />
              </button>
            )}
          </div>
        </div>
        <div id={listId} hidden={!expanded} className="ml-3 space-y-0.5 border-l border-tide-light/10 pl-2">
          {expanded && projectThreads.map(renderThread)}
        </div>
      </div>
    );
  };

  if (collapsed) {
    return (
      <aside className="relative z-30 flex h-screen w-16 shrink-0 flex-col items-center border-r border-tide-light/10 bg-[linear-gradient(180deg,rgba(11,20,34,0.97)_0%,rgba(9,16,27,0.985)_36%,rgba(8,14,24,0.99)_100%)] py-4 gap-2.5">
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
      <aside className="max-[600px]:absolute relative z-30 flex h-screen w-[276px] shrink-0 flex-col border-r border-tide-light/10 bg-[linear-gradient(180deg,rgba(11,20,34,0.97)_0%,rgba(9,16,27,0.985)_36%,rgba(8,14,24,0.99)_100%)]">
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

        <div className="flex-1 space-y-5 overflow-y-auto px-3 py-3">
          <section aria-label="Projetos" className="space-y-1">
            <div className="mb-1.5 flex items-center justify-between px-1.5">
              <h2 className="text-xs font-semibold text-slate-300">Projetos</h2>
              <button
                type="button"
                onClick={() => onSetAddProjectModalOpen(true)}
                className="rounded-md p-1 text-slate-400 hover:bg-elevated hover:text-tide-light"
                title="Adicionar projeto local"
                aria-label="Adicionar projeto local"
              >
                <FolderPlus className="h-3.5 w-3.5" />
              </button>
            </div>
            {registeredGroups.map(renderProjectGroup)}
            {otherGroups.length > 0 && (
              <div className="space-y-0.5 pt-1">
                <h3 className="px-2 text-[10px] font-medium text-slate-500">Projetos fora da lista</h3>
                {otherGroups.map(renderProjectGroup)}
              </div>
            )}
            {registeredGroups.length + otherGroups.length === 0 && (
              <p className="px-2.5 py-1.5 text-[11px] text-slate-500">Nenhum projeto adicionado.</p>
            )}
          </section>

          <section aria-label="Conversas sem projeto" className="border-t border-tide-light/10 pt-3">
            <div className="mb-1.5 flex items-center justify-between px-1.5">
              <h2 className="text-xs font-semibold text-slate-300">Conversas sem projeto</h2>
              <button
                type="button"
                onClick={() => void onNewNormalChat()}
                className="rounded-md p-1 text-slate-400 hover:bg-elevated hover:text-tide-light"
                title="Nova conversa sem projeto"
                aria-label="Nova conversa sem projeto"
              >
                <Plus className="h-3.5 w-3.5" />
              </button>
            </div>
            <div className="space-y-0.5">
              {looseThreads.map(renderThread)}
              {looseThreads.length === 0 && (
                <p className="px-2.5 py-1.5 text-[11px] text-slate-500">Nenhuma conversa sem projeto.</p>
              )}
            </div>
          </section>
        </div>

        {/* Persistent Visible Subscription Usage Footer Widget */}
        <div className="border-t border-tide-light/10 bg-abyss/70 p-3">
          <div className="mb-2 flex items-center justify-between px-1">
            <span className="inline-flex items-center gap-1.5 text-[10px] font-semibold uppercase tracking-wider text-slate-400">
              <Activity className="h-3 w-3 text-tide-light" />
              Uso das Assinaturas
            </span>
            <div className="flex items-center gap-1.5">
              <span className="text-[10px] text-slate-500">cota real</span>
              <button
                type="button"
                disabled={refreshingUsage}
                onClick={async () => {
                  setRefreshingUsage(true);
                  try {
                    await onRefreshUsage();
                  } finally {
                    setRefreshingUsage(false);
                  }
                }}
                className="rounded-md p-0.5 text-slate-500 hover:bg-elevated hover:text-tide-light transition-colors disabled:opacity-50"
                title="Atualizar cota real das 3 assinaturas"
                aria-label="Atualizar cota real das assinaturas"
              >
                <RefreshCw className={`h-3 w-3 ${refreshingUsage ? "animate-spin" : ""}`} />
              </button>
            </div>
          </div>

          <div className="space-y-1.5">
            {providers.map((p) => {
              const liveSec = getLiveSeconds(p);
              const isCooldown = p.status === "cooldown" && liveSec > 0;
              const isReady = p.status === "ready" || p.status === "active";

              const quota = p.usage?.quota;
              const hasRealQuota =
                quota != null &&
                quota.primary_percent_remaining != null &&
                quota.windows.length > 0;
              const remPct = hasRealQuota ? quota.primary_percent_remaining! : null;
              const primaryWins = (quota?.windows ?? []).filter(
                (w) => w.group !== "secondary" && w.percent_remaining != null
              );
              const win5h = primaryWins.find((w) => w.kind === "session");
              const win7d = primaryWins.find((w) => w.kind === "weekly");
              const summaryWindows = [
                win5h ? { tag: "5h", win: win5h } : null,
                win7d ? { tag: "7d", win: win7d } : null,
              ].filter((entry): entry is { tag: string; win: NonNullable<typeof win5h> } => entry !== null);
              const limitingWin = quota?.windows.find(
                (w) => w.id === quota.primary_limiting_window_id
              );
              const paceMarkerPct =
                limitingWin?.pace?.status !== "unknown"
                  ? limitingWin?.pace?.time_remaining_percent
                  : undefined;
              const resetEta = formatResetEta(quota?.primary_resets_at);
              const tone = remPct != null ? quotaToneClass(remPct) : null;

              const fillPct = isCooldown
                ? Math.max(8, Math.round((liveSec / (5 * 3600)) * 100))
                : remPct != null
                ? Math.max(2, Math.min(100, Math.round(remPct)))
                : 0;

              return (
                <button
                  key={p.provider}
                  type="button"
                  onClick={() => onInspectSubscription(p.provider)}
                  className="group w-full rounded-xl border border-tide-light/10 bg-surface/80 px-2.5 py-2 text-left hover:border-tide-light/25 hover:bg-elevated/80 transition-colors"
                >
                  <div className="flex items-center justify-between gap-2 text-[11px]">
                    <span className="inline-flex items-center gap-1.5 font-medium text-slate-200 min-w-0">
                      <span
                        className={`h-2 w-2 shrink-0 rounded-full ${
                          isCooldown
                            ? "bg-tide-cooldown"
                            : remPct != null && remPct <= 0
                            ? "bg-rose-500"
                            : isReady || quota?.status === "fresh"
                            ? "bg-tide-ready shadow-[0_0_6px_rgba(94,234,212,0.5)]"
                            : "bg-tide-amber"
                        }`}
                      />
                      <span className="truncate">{p.display_name}</span>
                      {quota?.stale && (
                        <span className="rounded bg-slate-800 px-1 py-px text-[9px] font-mono text-slate-400">
                          cache
                        </span>
                      )}
                    </span>

                    {isCooldown ? (
                      <span title="Cooldown do provedor" className="inline-flex items-center gap-1 font-mono text-[10px] text-tide-amber shrink-0">
                        <Clock className="h-2.5 w-2.5" />
                        {formatShortCountdown(liveSec)}
                      </span>
                    ) : remPct != null && tone ? (
                      <span className={`font-mono text-[10px] font-semibold shrink-0 ${tone.text}`}>
                        {Math.round(remPct)}% livre
                      </span>
                    ) : quota?.auth_status === "expired_refreshable" ? (
                      <span className="text-[10px] text-tide-amber shrink-0">Renovar OAuth</span>
                    ) : !p.authenticated || quota?.status === "auth_required" ? (
                      <span className="text-[10px] text-tide-amber shrink-0">Fazer login</span>
                    ) : quota?.status === "rate_limited" ? (
                      <span className="text-[10px] text-tide-amber shrink-0">Rate limit</span>
                    ) : (
                      <span className="font-mono text-[10px] text-slate-500 shrink-0">
                        Indisponível
                      </span>
                    )}
                  </div>

                  {summaryWindows.length > 0 ? (
                    <div className="mt-1.5 space-y-1">
                      {summaryWindows.map(({ tag, win }) => {
                        const wRem = Math.round(win.percent_remaining!);
                        const wFill = Math.max(2, Math.min(100, wRem));
                        const wTone = quotaToneClass(wRem);
                        const wPace =
                          win.pace?.status !== "unknown"
                            ? win.pace?.time_remaining_percent
                            : undefined;
                        const wReset = formatResetEta(win.resets_at);
                        const isBottleneck = win.id === quota?.primary_limiting_window_id;
                        return (
                          <div key={win.id} className="flex items-center gap-1.5 font-mono text-[9.5px]">
                            <span
                              className={`w-4 shrink-0 ${
                                isBottleneck ? "font-semibold text-slate-200" : "text-slate-500"
                              }`}
                            >
                              {tag}
                            </span>
                            <div className="relative h-1.5 flex-1 overflow-hidden rounded-full bg-abyss">
                              <div
                                className={`h-full rounded-full transition-all duration-300 ${wTone.bar}`}
                                style={{ width: `${wFill}%` }}
                              />
                              {wPace != null && wPace > 0 && wPace < 100 && (
                                <div
                                  className="absolute top-0 bottom-0 w-[1.5px] bg-white/75"
                                  style={{ left: `${Math.min(99, Math.max(1, wPace))}%` }}
                                  title={`Tempo restante do ciclo ${tag}: ${Math.round(wPace)}%`}
                                />
                              )}
                            </div>
                            <span className={`w-7 shrink-0 text-right ${wTone.text}`}>
                              {wRem}%
                            </span>
                            <span className="w-[46px] shrink-0 text-right text-[9px] text-slate-500">
                              {wReset ? `↻ ${wReset}` : "—"}
                            </span>
                          </div>
                        );
                      })}
                    </div>
                  ) : (
                    <>
                      <div className="relative mt-1.5 h-1.5 w-full overflow-hidden rounded-full bg-abyss">
                        <div
                          className={`h-full rounded-full transition-all duration-300 ${
                            isCooldown
                              ? "bg-tide-amber/80"
                              : tone
                              ? tone.bar
                              : isReady
                              ? "bg-slate-600"
                              : "bg-slate-800"
                          }`}
                          style={{ width: `${fillPct}%` }}
                        />
                        {paceMarkerPct != null && paceMarkerPct > 0 && paceMarkerPct < 100 && !isCooldown && (
                          <div
                            className="absolute top-0 bottom-0 w-[1.5px] bg-white/75"
                            style={{ left: `${Math.min(99, Math.max(1, paceMarkerPct))}%` }}
                            title={`Tempo restante do ciclo: ${Math.round(paceMarkerPct)}%`}
                          />
                        )}
                      </div>

                      {hasRealQuota && resetEta && (
                        <div className="mt-1 flex items-center justify-end font-mono text-[9.5px] text-slate-500">
                          <span>↻ {resetEta}</span>
                        </div>
                      )}
                    </>
                  )}
                </button>
              );
            })}
          </div>
        </div>
      </aside>

      {/* Add Local Project Modal */}
      <AnimatePresence>
        {addProjectModalOpen && (
          <motion.div
            initial={{ opacity: 0 }}
            animate={{ opacity: 1 }}
            exit={{ opacity: 0 }}
            onClick={() => onSetAddProjectModalOpen(false)}
            className="fixed inset-0 z-50 flex items-center justify-center bg-abyss/82 p-4"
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

      {/* Portal-mounted Conversation Actions Popover (Pin, Rename, Color, Reorder, Delete) */}
      {menuState &&
        typeof document !== "undefined" &&
        (() => {
          const targetThread = threads.find((x) => x.id === menuState.threadId);
          if (!targetThread) return null;
          const targetKey = projectKey(targetThread.project_dir);
          const sameGroup = visibleThreads.filter(
            (x) => projectKey(x.project_dir) === targetKey && x.pinned === targetThread.pinned
          );
          const groupIdx = sameGroup.findIndex((x) => x.id === targetThread.id);
          const canMoveUp = groupIdx > 0;
          const canMoveDown = groupIdx >= 0 && groupIdx < sameGroup.length - 1;

          return createPortal(
            <div
              ref={menuRef}
              style={{ top: menuState.top, left: menuState.left }}
              className="fixed z-[120] w-56 rounded-2xl border border-tide-light/20 bg-[#0D1726]/98 p-1.5 shadow-[inset_0_1px_0_rgba(186,230,253,0.07),0_24px_60px_-14px_rgba(0,0,0,0.92)] text-xs"
            >
              <button
                type="button"
                onClick={() => {
                  setMenuState(null);
                  void onTogglePinChat(targetThread.id, !targetThread.pinned);
                }}
                className="flex w-full items-center gap-2.5 rounded-xl px-2.5 py-2 text-left text-slate-200 hover:bg-elevated transition-colors"
              >
                {targetThread.pinned ? (
                  <>
                    <PinOff className="h-3.5 w-3.5 text-tide-amber" />
                    <span>Desafixar conversa</span>
                  </>
                ) : (
                  <>
                    <Pin className="h-3.5 w-3.5 text-tide-light" />
                    <span>Fixar no topo</span>
                  </>
                )}
              </button>

              <button
                type="button"
                onClick={() => startRename(targetThread)}
                className="flex w-full items-center gap-2.5 rounded-xl px-2.5 py-2 text-left text-slate-200 hover:bg-elevated transition-colors"
              >
                <Pencil className="h-3.5 w-3.5 text-tide-light" />
                <span>Renomear</span>
              </button>

              <div className="grid grid-cols-2 gap-1 px-1 py-1">
                <button
                  type="button"
                  disabled={!canMoveUp}
                  onClick={() => {
                    setMenuState(null);
                    void moveThreadInGroup(targetThread.id, -1);
                  }}
                  className="inline-flex items-center justify-center gap-1 rounded-lg border border-tide-light/12 bg-abyss/60 px-2 py-1.5 text-[11px] text-slate-300 hover:bg-elevated hover:text-slate-100 disabled:opacity-35 transition-colors"
                  title="Mover conversa para cima"
                >
                  <ArrowUp className="h-3 w-3" />
                  Subir
                </button>
                <button
                  type="button"
                  disabled={!canMoveDown}
                  onClick={() => {
                    setMenuState(null);
                    void moveThreadInGroup(targetThread.id, 1);
                  }}
                  className="inline-flex items-center justify-center gap-1 rounded-lg border border-tide-light/12 bg-abyss/60 px-2 py-1.5 text-[11px] text-slate-300 hover:bg-elevated hover:text-slate-100 disabled:opacity-35 transition-colors"
                  title="Mover conversa para baixo"
                >
                  <ArrowDown className="h-3 w-3" />
                  Descer
                </button>
              </div>

              {/* Color Swatches */}
              <div className="my-1 border-t border-tide-light/10 px-2 pt-2 pb-1.5">
                <div className="mb-2 flex items-center gap-1.5 text-[10px] font-medium text-slate-400">
                  <Palette className="h-3 w-3 text-tide-light" />
                  <span>Cor da conversa</span>
                </div>
                <div className="flex items-center justify-between gap-1">
                  {CHAT_COLORS.map((c) => {
                    const selected = (targetThread.color || "") === c.id;
                    return (
                      <button
                        key={c.id || "default"}
                        type="button"
                        onClick={() => {
                          setMenuState(null);
                          void onSetChatColor(targetThread.id, c.id);
                        }}
                        title={c.label}
                        aria-label={`Cor ${c.label}`}
                        style={{ backgroundColor: c.swatchHex }}
                        className={`flex h-5 w-5 items-center justify-center rounded-full transition-transform hover:scale-110 ${
                          selected
                            ? "ring-2 ring-white ring-offset-2 ring-offset-[#0D1726]"
                            : "opacity-85 hover:opacity-100"
                        }`}
                      >
                        {selected && <Check className="h-3 w-3 text-abyss stroke-[3]" />}
                      </button>
                    );
                  })}
                </div>
              </div>

              <div className="my-1 h-px bg-tide-light/10" />

              <button
                type="button"
                onClick={() => {
                  setMenuState(null);
                  void onDeleteChat(targetThread.id);
                }}
                className="flex w-full items-center gap-2.5 rounded-xl px-2.5 py-2 text-left text-rose-400 hover:bg-rose-500/15 transition-colors"
              >
                <Trash2 className="h-3.5 w-3.5" />
                <span>Excluir conversa</span>
              </button>
            </div>,
            document.body
          );
        })()}
    </>
  );
});
