import { lazy, Suspense, useCallback, useEffect, useMemo, useRef, useState } from "react";
import { api, subscribeTideEvents } from "./api";
import { ChatWorkspace, type LiveTurnInfo } from "./components/ChatWorkspace";
import { requestedTab } from "./components/ChatResponse";
import { Sidebar, type ActiveView } from "./components/Sidebar";
import { SubscriptionDrawer } from "./components/SubscriptionDrawer";
import { WaveCanvas } from "./components/WaveCanvas";
import { preferredChatModel, profileForMode } from "./modelOptions";

const CustomizationsView = lazy(() =>
  import("./components/CustomizationsView").then((m) => ({ default: m.CustomizationsView }))
);
const OrchestratorSettingsView = lazy(() =>
  import("./components/OrchestratorSettingsView").then((m) => ({
    default: m.OrchestratorSettingsView,
  }))
);
const SettingsView = lazy(() =>
  import("./components/SettingsView").then((m) => ({ default: m.SettingsView }))
);
import type {
  AppUserSettings,
  BranchInfo,
  ChatPermissionMode,
  PlanReviewAction,
  ChatSnapshot,
  ChatThread,
  CustomizationsOverview,
  ExecutionMode,
  GitDiffSummary,
  OrchestratorSettings,
  ProjectItem,
  ProviderInfo,
  TideEvent,
} from "./types";

function openResponseTab(snapshot: ChatSnapshot) {
  const last = snapshot.messages.at(-1);
  const url = snapshot.thread.browser_enabled && requestedTab(last);
  if (url && document.visibilityState === "visible") window.open(url, "_blank", "noopener,noreferrer");
}

const DEFAULT_SETTINGS: OrchestratorSettings = {
  mode: "power",
  cross_review: true,
  dry_run: false,
  default_project_dir: "",
  provider_order: ["gemini", "claude", "codex"],
  model_profiles: {},
};

const DEFAULT_APP_SETTINGS: AppUserSettings = {
  user_name: "",
  user_role: "",
  user_context: "",
  voice_engine_mode: "browser",
  voice_preset_id: "jarvis_pt",
  voice_pronunciation: "Javis",
  voice_custom_greeting: "",
  voice_cinematic_dsp: true,
  chat_width: "wide",
  composer_height: 116,
  default_dry_run: false,
  chat_default_models: {},
};

export const DRAFT_CHAT_ID = "__draft__";

function isVisibleThread(t: ChatThread): boolean {
  return (
    (t.message_count ?? 0) > 0 ||
    Boolean(t.linked_run_id) ||
    (Boolean(t.title?.trim()) && t.title.trim() !== "Nova Conversa")
  );
}

function draftModelChoice(
  provider: ProviderInfo | undefined,
  kind: ChatThread["kind"],
  settings: OrchestratorSettings,
  preferredId?: string,
) {
  const preferred = preferredChatModel(provider, preferredId);
  if (preferred) return preferred;
  const mode = kind === "project_branch" ? settings.mode : "eco";
  const role = kind === "project_branch" ? "planner" : "executor";
  const profile = provider && profileForMode(provider, mode, settings.model_profiles)[role];
  return {
    model: profile?.model || provider?.available_models?.[0]?.id || provider?.models.planner || "",
    effort: profile?.effort || "medium",
  };
}

function buildDraftSnapshot(opts: {
  kind: "normal" | "project_branch";
  projectDir?: string;
  branchName?: string;
  providers: ProviderInfo[];
  settings: OrchestratorSettings;
  appSettings: AppUserSettings;
}): ChatSnapshot {
  const firstProv = opts.providers[0];
  const providerId = firstProv?.provider ?? "gemini";
  const choice = draftModelChoice(firstProv, opts.kind, opts.settings, opts.appSettings.chat_default_models[providerId]);
  const now = new Date().toISOString();
  return {
    thread: {
      id: DRAFT_CHAT_ID,
      title: "",
      kind: opts.kind,
      project_dir: opts.projectDir ?? "",
      branch_name: opts.branchName ?? "",
      worktree_path: "",
      provider: providerId,
      ...choice,
      service_tier: "",
      dry_run: opts.appSettings.default_dry_run,
      plan_mode: false,
      orchestrator_enabled: false,
      orchestrator_mode: "",
      permission_mode: "turbo",
      web_search_enabled: true,
      browser_enabled: true,
      linked_run_id: "",
      pinned: false,
      color: "",
      sort_order: 0,
      message_count: 0,
      created_at: now,
      updated_at: now,
    },
    messages: [],
    linked_run: null,
  };
}

export default function App() {
  const [sidebarCollapsed, setSidebarCollapsed] = useState(() => window.matchMedia("(max-width: 600px)").matches);
  const [activeView, setActiveView] = useState<ActiveView>("chat");
  const [addProjectModalOpen, setAddProjectModalOpen] = useState(false);

  const [providers, setProviders] = useState<ProviderInfo[]>([]);
  const [settings, setSettings] = useState<OrchestratorSettings>(DEFAULT_SETTINGS);
  const [appSettings, setAppSettings] = useState<AppUserSettings>(DEFAULT_APP_SETTINGS);
  const [sseConnected, setSseConnected] = useState(false);

  const [projects, setProjects] = useState<ProjectItem[]>([]);
  const [discoveredProjects, setDiscoveredProjects] = useState<
    Array<{ name: string; path: string }>
  >([]);

  const [threads, setThreads] = useState<ChatThread[]>([]);
  const [activeChat, setActiveChat] = useState<ChatSnapshot | null>(null);
  const [workspaceKey, setWorkspaceKey] = useState<string>("init");
  const [liveActivityByThread, setLiveActivityByThread] = useState<Record<string, string>>({});
  const [liveTurnByThread, setLiveTurnByThread] = useState<Record<string, LiveTurnInfo>>({});
  const [stoppingChats, setStoppingChats] = useState<Set<string>>(() => new Set());
  const [diffSummary, setDiffSummary] = useState<GitDiffSummary | null>(null);
  const [branchInfo, setBranchInfo] = useState<BranchInfo | null>(null);
  const [customizations, setCustomizations] = useState<CustomizationsOverview | null>(null);
  const [inspectedProviderId, setInspectedProviderId] = useState<string | null>(null);

  const [busyChats, setBusyChats] = useState<Map<string, number>>(() => new Map());
  const setChatBusy = useCallback((threadId: string, busy: boolean, startedAt = performance.now()) => {
    setBusyChats((previous) => {
      const next = new Map(previous);
      if (busy) next.set(threadId, startedAt);
      else next.delete(threadId);
      return next;
    });
  }, []);
  const [errorBanner, setErrorBanner] = useState<string | null>(null);
  const [failoverPulseKey, setFailoverPulseKey] = useState(0);
  const [callOverlayOpen, setCallOverlayOpen] = useState(false);

  const activeChatRef = useRef<ChatSnapshot | null>(null);
  const pendingChatUpdate = useRef<Promise<ChatSnapshot> | null>(null);
  const pendingSettingsUpdate = useRef<Promise<unknown>>(Promise.resolve());
  activeChatRef.current = activeChat;
  const activeChatIdRef = useRef<string | null>(null);
  const chatRevision = useRef(0);
  const browserRun = useRef<string | null>(null);
  const providersRef = useRef<ProviderInfo[]>(providers);
  providersRef.current = providers;
  const appSettingsRef = useRef<AppUserSettings>(appSettings);
  appSettingsRef.current = appSettings;
  const settingsRef = useRef<OrchestratorSettings>(settings);
  settingsRef.current = settings;
  const threadsRef = useRef<ChatThread[]>(threads);
  threadsRef.current = threads;
  const lastQuotaPollRef = useRef<number>(0);
  const sseLostRef = useRef<boolean>(false);

  const refreshBranches = useCallback(async (dir: string) => {
    if (!dir) {
      setBranchInfo(null);
      return;
    }
    try {
      const b = await api.getBranches(dir);
      setBranchInfo(b);
    } catch {
      setBranchInfo(null);
    }
  }, []);

  const refreshProjects = useCallback(async () => {
    try {
      const res = await api.listProjects();
      setProjects(res.projects);
      setDiscoveredProjects(res.discovered);
    } catch {
      // ignore
    }
  }, []);

  const refreshCustomizations = useCallback(async (dir?: string) => {
    try {
      const ov = await api.getCustomizations(dir || undefined);
      setCustomizations(ov);
    } catch {
      // ignore
    }
  }, []);

  const refreshChats = useCallback(async () => {
    try {
      const res = await api.listChats();
      setThreads(res.threads);
    } catch {
      // ignore
    }
  }, []);

  const refreshActiveChat = useCallback(async (threadId: string) => {
    const request = ++chatRevision.current;
    try {
      const snap = await api.getChat(threadId);
      // Guard against stale async fetch overwriting a newly opened conversation
      if (activeChatIdRef.current === threadId && request === chatRevision.current) {
        setActiveChat(snap);
        const last = snap.messages.at(-1);
        if (browserRun.current && last?.metadata.execution_report &&
            last.metadata.orchestrated_run_id === browserRun.current && requestedTab(last)) {
          browserRun.current = null;
          openResponseTab(snap);
        }
      }
    } catch {
      // ignore
    }
  }, []);

  const refreshProviders = useCallback(async () => {
    try {
      lastQuotaPollRef.current = Date.now();
      const prov = await api.getProviders(false);
      setProviders(prov.providers);
    } catch {
      // ignore
    }
  }, []);

  const handleRefreshUsage = useCallback(async (provider?: string) => {
    try {
      lastQuotaPollRef.current = Date.now();
      const prov = await api.refreshUsage(provider);
      setProviders(prov.providers);
    } catch {
      try {
        const prov = await api.getProviders(true);
        setProviders(prov.providers);
      } catch {
        // ignore
      }
    }
  }, []);

  const loadInitial = useCallback(async () => {
    try {
      const [health, prov, orchCfg, userCfg, chatsRes, projRes] = await Promise.all([
        api.health(),
        api.getProviders(false),
        api.getOrchestratorSettings(),
        api.getAppSettings().catch(() => DEFAULT_APP_SETTINGS),
        api.listChats(),
        api.listProjects(),
      ]);
      const dir = orchCfg.default_project_dir || health.default_project_dir;
      setProviders(prov.providers);
      setSettings({ ...orchCfg, default_project_dir: dir });
      setAppSettings({ ...DEFAULT_APP_SETTINGS, ...userCfg });
      setThreads(chatsRes.threads);
      setProjects(projRes.projects);
      setDiscoveredProjects(projRes.discovered);

      const visibleThreads = chatsRes.threads.filter(isVisibleThread);
      if (!activeChatIdRef.current && visibleThreads.length > 0) {
        const firstId = visibleThreads[0].id;
        activeChatIdRef.current = firstId;
        const first = await api.getChat(firstId);
        if (activeChatIdRef.current === firstId) {
          setActiveChat(first);
          setWorkspaceKey(firstId);
        }
      } else if (!activeChatIdRef.current) {
        const draftSnap = buildDraftSnapshot({
          kind: "normal",
          providers: prov.providers,
          settings: { ...orchCfg, default_project_dir: dir },
          appSettings: { ...DEFAULT_APP_SETTINGS, ...userCfg },
        });
        activeChatIdRef.current = DRAFT_CHAT_ID;
        setActiveChat(draftSnap);
        setWorkspaceKey(`draft-${Date.now()}`);
      }

      void refreshCustomizations(dir);
    } catch (err) {
      setErrorBanner(
        err instanceof Error ? err.message : "Falha ao conectar ao backend do Agent Tide."
      );
    }
  }, [refreshBranches, refreshCustomizations]);

  useEffect(() => {
    void loadInitial();
  }, [loadInitial]);

  // Keep real subscription quotas gently fresh while visible & on tab focus
  useEffect(() => {
    const id = window.setInterval(() => {
      if (document.visibilityState === "visible") {
        void refreshProviders();
      }
    }, 90_000);
    const onVisibility = () => {
      if (document.visibilityState !== "visible") return;
      if (Date.now() - lastQuotaPollRef.current > 15_000) void refreshProviders();
      if (activeChatIdRef.current && activeChatIdRef.current !== DRAFT_CHAT_ID) {
        void refreshActiveChat(activeChatIdRef.current);
      }
      void refreshChats();
    };
    document.addEventListener("visibilitychange", onVisibility);
    return () => {
      window.clearInterval(id);
      document.removeEventListener("visibilitychange", onVisibility);
    };
  }, [refreshActiveChat, refreshChats, refreshProviders]);

  useEffect(() => {
    if (activeChat?.thread.project_dir) {
      void refreshBranches(activeChat.thread.project_dir);
    } else {
      setBranchInfo(null);
    }
  }, [activeChat?.thread.project_dir, refreshBranches]);

  useEffect(() => {
    let provTimer: number | null = null;
    let chatsTimer: number | null = null;
    let activeChatTimer: number | null = null;
    let pendingChatId: string | null = null;

    const scheduleProviders = (immediate = false) => {
      if (immediate) {
        if (provTimer !== null) {
          window.clearTimeout(provTimer);
          provTimer = null;
        }
        void refreshProviders();
        return;
      }
      if (provTimer !== null) return;
      provTimer = window.setTimeout(() => {
        provTimer = null;
        void refreshProviders();
      }, 1200);
    };

    const scheduleChats = () => {
      if (chatsTimer !== null) return;
      chatsTimer = window.setTimeout(() => {
        chatsTimer = null;
        void refreshChats();
      }, 250);
    };

    const scheduleActiveChat = (threadId: string) => {
      if (!threadId || threadId === DRAFT_CHAT_ID) return;
      pendingChatId = threadId;
      if (activeChatTimer !== null) return;
      activeChatTimer = window.setTimeout(() => {
        activeChatTimer = null;
        const targetId = pendingChatId;
        pendingChatId = null;
        if (targetId && targetId !== DRAFT_CHAT_ID && activeChatIdRef.current === targetId) {
          void refreshActiveChat(targetId);
        }
      }, 160);
    };

    const setThreadLiveActivity = (threadId: string, text: string | null) => {
      if (!threadId) return;
      setLiveActivityByThread((prev) => {
        if (text === null) {
          if (!(threadId in prev)) return prev;
          const next = { ...prev };
          delete next[threadId];
          return next;
        }
        if (prev[threadId] === text) return prev;
        return { ...prev, [threadId]: text };
      });
    };

    const setThreadLiveTurn = (
      threadId: string,
      info: LiveTurnInfo | null,
      preserveFailover = false
    ) => {
      if (!threadId) return;
      setLiveTurnByThread((prev) => {
        if (info === null) {
          if (!(threadId in prev)) return prev;
          const next = { ...prev };
          delete next[threadId];
          return next;
        }
        const cur = prev[threadId];
        const merged: LiveTurnInfo = {
          provider: info.provider || cur?.provider || "",
          model: info.model || cur?.model,
          effort: info.effort !== undefined ? info.effort : cur?.effort,
          failoverFrom: info.failoverFrom ?? (preserveFailover ? cur?.failoverFrom : undefined),
        };
        if (
          cur &&
          cur.provider === merged.provider &&
          cur.model === merged.model &&
          cur.effort === merged.effort &&
          cur.failoverFrom === merged.failoverFrom
        ) {
          return prev;
        }
        return { ...prev, [threadId]: merged };
      });
    };

    const providerDisplayName = (providerId: string) =>
      providersRef.current.find((p) => p.provider === providerId)?.display_name ?? providerId;

    const unsub = subscribeTideEvents(
      (evt: TideEvent) => {
        const evtThreadId =
          typeof evt.payload?.thread_id === "string"
            ? evt.payload.thread_id
            : evt.run_id && evt.run_id === activeChatRef.current?.linked_run?.run.id
            ? activeChatIdRef.current ?? ""
            : "";

        if (evt.event_type === "chat.progress" || evt.event_type === "run.progress") {
          const msg = typeof evt.payload?.message === "string" ? evt.payload.message : "";
          if (evtThreadId && msg) setThreadLiveActivity(evtThreadId, msg);
          if (evt.event_type === "chat.progress" && evtThreadId && evt.provider) {
            const liveModel = typeof evt.payload?.model === "string" ? evt.payload.model : undefined;
            const liveEffort = typeof evt.payload?.effort === "string" ? evt.payload.effort : undefined;
            setThreadLiveTurn(
              evtThreadId,
              { provider: evt.provider, model: liveModel, effort: liveEffort },
              true
            );
          }
          return;
        }
        if (evt.event_type === "run.planning_started" && evtThreadId) {
          const hasFeedback = Boolean(evt.payload?.feedback);
          setThreadLiveActivity(
            evtThreadId,
            hasFeedback
              ? "Replanejando com seu ajuste..."
              : "Planejando e validando premissas..."
          );
        } else if (evt.event_type === "cross_review.started" && evtThreadId) {
          setThreadLiveActivity(
            evtThreadId,
            `Revisão cruzada em ${evt.provider || "outro provedor"}...`
          );
        } else if (evt.event_type === "checkpoint.started" && evtThreadId) {
          const seq = evt.payload?.seq ?? "";
          const title = typeof evt.payload?.title === "string" ? evt.payload.title : "";
          setThreadLiveActivity(
            evtThreadId,
            `Executando checkpoint #${seq}${title ? `: ${title}` : ""}...`
          );
        } else if (evt.event_type === "checkpoint.log" && evtThreadId) {
          const msg = typeof evt.payload?.message === "string" ? evt.payload.message : "";
          if (msg) setThreadLiveActivity(evtThreadId, msg);
        } else if (
          evtThreadId &&
          (evt.event_type === "run.awaiting_approval" ||
            evt.event_type === "run.completed" ||
            evt.event_type === "run.failed" ||
            evt.event_type === "run.paused" ||
            evt.event_type === "run.paused_flaw" ||
            evt.event_type === "chat.stopped" ||
            evt.event_type === "chat.message_created")
        ) {
          setThreadLiveActivity(evtThreadId, null);
          setThreadLiveTurn(evtThreadId, null);
        }

        if (evt.event_type === "tide.failover") {
          setFailoverPulseKey((k) => k + 1);
          scheduleProviders(true);
          scheduleChats();
          const fromProvider =
            typeof evt.payload?.from_provider === "string" ? evt.payload.from_provider : "";
          const toProvider =
            (typeof evt.payload?.to_provider === "string" && evt.payload.to_provider) ||
            evt.provider ||
            "";
          const toModel = typeof evt.payload?.to_model === "string" ? evt.payload.to_model : "";
          const toEffort = typeof evt.payload?.to_effort === "string" ? evt.payload.to_effort : "";
          const reasonKind = typeof evt.payload?.reason_kind === "string" ? evt.payload.reason_kind : "";
          if (evtThreadId && toProvider) {
            const fromLabel = fromProvider ? providerDisplayName(fromProvider) : "";
            const toLabel = providerDisplayName(toProvider);
            let activityText = `Continuando em ${toLabel}...`;
            if (evt.payload?.image_fallback || reasonKind === "image_fallback") {
              activityText = `Tentando gerar a imagem com ${toLabel}...`;
            } else if (fromLabel) {
              if (reasonKind === "transient_rate_limit") {
                activityText = `Limite temporário em ${fromLabel} — continuando em ${toLabel}...`;
              } else if (reasonKind === "auth_required") {
                activityText = `${fromLabel} requer login OAuth — continuando em ${toLabel}...`;
              } else if (
                reasonKind === "not_installed" ||
                reasonKind === "disabled" ||
                reasonKind === "unavailable"
              ) {
                activityText = `${fromLabel} indisponível — continuando em ${toLabel}...`;
              } else {
                activityText = `Cota esgotada em ${fromLabel} — continuando em ${toLabel}...`;
              }
            }
            setThreadLiveActivity(evtThreadId, activityText);
            setThreadLiveTurn(evtThreadId, {
              provider: toProvider,
              model: toModel || undefined,
              effort: toEffort || undefined,
              failoverFrom: fromProvider || undefined,
            });
            setActiveChat((current) => {
              if (
                !current ||
                current.thread.id !== evtThreadId ||
                current.thread.orchestrator_enabled
              ) {
                return current;
              }
              return {
                ...current,
                thread: {
                  ...current.thread,
                  provider: toProvider,
                  model: toModel || current.thread.model,
                  effort: toEffort || current.thread.effort,
                  service_tier: "",
                },
              };
            });
          }
        } else if (
          evt.event_type === "run.completed" ||
          evt.event_type === "run.approved" ||
          evt.event_type === "run.resumed" ||
          evt.event_type.startsWith("provider")
        ) {
          scheduleProviders(true);
        } else if (
          evt.event_type.startsWith("checkpoint.") ||
          evt.event_type.startsWith("chat.")
        ) {
          scheduleProviders(false);
        }

        if (evt.event_type.startsWith("chat.")) {
          scheduleChats();
          // Only refresh currently open chat if the event belongs to IT (never revert a brand-new chat on chat.created!)
          if (
            evt.event_type !== "chat.created" &&
            activeChatIdRef.current &&
            activeChatIdRef.current !== DRAFT_CHAT_ID &&
            (!evtThreadId || evtThreadId === activeChatIdRef.current)
          ) {
            scheduleActiveChat(activeChatIdRef.current);
          }
          return;
        }
        if (
          activeChatIdRef.current &&
          activeChatIdRef.current !== DRAFT_CHAT_ID &&
          (!evt.run_id ||
            evt.run_id === activeChatRef.current?.linked_run?.run.id ||
            evtThreadId === activeChatIdRef.current)
        ) {
          scheduleActiveChat(activeChatIdRef.current);
        }
      },
      (connected) => {
        setSseConnected(connected);
        if (!connected) {
          sseLostRef.current = true;
        } else if (sseLostRef.current) {
          sseLostRef.current = false;
          setErrorBanner(null);
          scheduleProviders(true);
          scheduleChats();
          if (activeChatIdRef.current && activeChatIdRef.current !== DRAFT_CHAT_ID) {
            scheduleActiveChat(activeChatIdRef.current);
          }
        }
      }
    );
    return () => {
      if (provTimer !== null) window.clearTimeout(provTimer);
      if (chatsTimer !== null) window.clearTimeout(chatsTimer);
      if (activeChatTimer !== null) window.clearTimeout(activeChatTimer);
      unsub();
    };
  }, [refreshActiveChat, refreshChats, refreshProviders]);

  // ---- Projects ----
  const handleAddProject = useCallback(
    async (path: string, name?: string) => {
      setErrorBanner(null);
      try {
        const res = await api.addProject(path, name);
        setProjects(res.projects);
        await refreshProjects();
      } catch (err) {
        setErrorBanner(err instanceof Error ? err.message : "Erro ao adicionar projeto.");
      }
    },
    [refreshProjects]
  );

  const handleDeleteProject = useCallback(async (projectId: string) => {
    const res = await api.deleteProject(projectId);
    setProjects(res.projects);
  }, []);

  // ---- Global Orchestrator Settings & Providers ----
  const handleUpdateSettings = useCallback(async (patch: Partial<OrchestratorSettings>) => {
    const request = pendingSettingsUpdate.current
      .catch(() => undefined)
      .then(() => api.updateOrchestratorSettings(patch));
    pendingSettingsUpdate.current = request;
    try {
      const saved = await request;
      setSettings(saved);
      if (patch.dry_run !== undefined) {
        setAppSettings((prev) => ({ ...prev, default_dry_run: saved.dry_run }));
        setActiveChat((current) =>
          current && current.thread.id === DRAFT_CHAT_ID
            ? { ...current, thread: { ...current.thread, dry_run: saved.dry_run } }
            : current
        );
      }
    } catch (error) {
      setErrorBanner(error instanceof Error ? error.message : "Erro ao salvar o perfil do orquestrador.");
    }
  }, []);

  const handleReorder = useCallback(async (nextOrder: string[]) => {
    setProviders((prev) => {
      const map = new Map(prev.map((p) => [p.provider, p]));
      return nextOrder.map((id) => map.get(id)).filter(Boolean) as ProviderInfo[];
    });
    const res = await api.setProviderOrder(nextOrder);
    setProviders(res.providers);
  }, []);

  const handleRevalidate = useCallback(
    async (provider?: string, fixGeminiOAuth = false) => {
      setErrorBanner(null);
      const dir = settingsRef.current.default_project_dir;
      const res = await api.revalidateProviders({
        provider,
        workspace_dir: dir || undefined,
        fix_gemini_oauth: fixGeminiOAuth,
        install_missing: true,
      });
      setProviders(res.providers);
      await refreshCustomizations(dir);
    },
    [refreshCustomizations]
  );

  const handleUnlock = useCallback(async (provider: string) => {
    const res = await api.unlockProvider(provider);
    setProviders(res.providers);
  }, []);

  // ---- User Profile & App Settings ----
  const handleSaveAppSettings = useCallback(async (patch: Partial<AppUserSettings>) => {
    const previousDefaults = appSettingsRef.current.chat_default_models;
    if (!patch.chat_default_models) setAppSettings((prev) => ({ ...prev, ...patch }));
    try {
      const saved = await api.updateAppSettings(patch);
      setAppSettings({ ...DEFAULT_APP_SETTINGS, ...saved });
      if (patch.default_dry_run !== undefined) {
        setSettings((prev) => ({ ...prev, dry_run: saved.default_dry_run }));
        setActiveChat((current) =>
          current && current.thread.id === DRAFT_CHAT_ID
            ? { ...current, thread: { ...current.thread, dry_run: saved.default_dry_run } }
            : current
        );
      }
      if (patch.chat_default_models) {
        const currentProviders = providersRef.current;
        const currentSettings = settingsRef.current;
        setActiveChat((current) => {
          if (!current || current.thread.id !== DRAFT_CHAT_ID) return current;
          const { provider, kind, model, effort } = current.thread;
          const previousId = previousDefaults[provider];
          const nextId = saved.chat_default_models?.[provider];
          if (previousId === nextId) return current;
          const providerInfo = currentProviders.find((item) => item.provider === provider);
          const previous = draftModelChoice(providerInfo, kind, currentSettings, previousId);
          if (model !== previous.model || effort !== previous.effort) return current;
          const choice = draftModelChoice(providerInfo, kind, currentSettings, nextId);
          return { ...current, thread: { ...current.thread, ...choice, service_tier: "" } };
        });
      }
      return true;
    } catch (err) {
      setErrorBanner(
        err instanceof Error ? err.message : "Erro ao salvar configurações."
      );
      return false;
    }
  }, []);

  // ---- Chat & Branch / Worktree Actions ----
  const handleNewNormalChat = useCallback(async () => {
    setErrorBanner(null);
    const draftSnap = buildDraftSnapshot({
      kind: "normal",
      providers: providersRef.current,
      settings: settingsRef.current,
      appSettings: appSettingsRef.current,
    });
    activeChatIdRef.current = DRAFT_CHAT_ID;
    setActiveChat(draftSnap);
    setWorkspaceKey(`draft-${Date.now()}`);
    setActiveView("chat");
    setBranchInfo(null);
  }, []);

  const handleNewProjectChat = useCallback(async (projectPath: string) => {
    setErrorBanner(null);
    let curBranch = "main";
    try {
      const b = await api.getBranches(projectPath);
      setBranchInfo(b);
      if (b.current_branch) curBranch = b.current_branch;
    } catch {
      // non-git folder ok
    }
    const draftSnap = buildDraftSnapshot({
      kind: "project_branch",
      projectDir: projectPath,
      branchName: curBranch,
      providers: providersRef.current,
      settings: settingsRef.current,
      appSettings: appSettingsRef.current,
    });
    activeChatIdRef.current = DRAFT_CHAT_ID;
    setActiveChat(draftSnap);
    setWorkspaceKey(`draft-${Date.now()}`);
    setActiveView("chat");
  }, []);

  const handleSelectChat = useCallback(async (threadId: string) => {
    activeChatIdRef.current = threadId;
    const snap = await api.getChat(threadId);
    if (activeChatIdRef.current === threadId) {
      setActiveChat(snap);
      setWorkspaceKey(threadId);
      setActiveView("chat");
    }
  }, []);

  const handleRenameChat = useCallback(
    async (threadId: string, title: string) => {
      const clean = title.trim();
      if (!clean) return;
      setThreads((prev) =>
        prev.map((t) => (t.id === threadId ? { ...t, title: clean } : t))
      );
      const updated = await api.updateChat(threadId, { title: clean });
      if (activeChatIdRef.current === threadId) {
        setActiveChat(updated);
      }
      await refreshChats();
    },
    [refreshChats]
  );

  const handleTogglePinChat = useCallback(
    async (threadId: string, pinned: boolean) => {
      const updated = await api.updateChat(threadId, { pinned });
      if (activeChatIdRef.current === threadId) {
        setActiveChat(updated);
      }
      await refreshChats();
    },
    [refreshChats]
  );

  const handleSetChatColor = useCallback(
    async (threadId: string, color: string) => {
      setThreads((prev) =>
        prev.map((t) => (t.id === threadId ? { ...t, color } : t))
      );
      const updated = await api.updateChat(threadId, { color });
      if (activeChatIdRef.current === threadId) {
        setActiveChat(updated);
      }
      await refreshChats();
    },
    [refreshChats]
  );

  const handleReorderChats = useCallback(async (nextIds: string[]) => {
    setThreads((prev) => {
      const map = new Map(prev.map((t) => [t.id, t]));
      const ordered = nextIds
        .map((id) => map.get(id))
        .filter(Boolean) as ChatThread[];
      const rest = prev.filter((t) => !nextIds.includes(t.id));
      return [...ordered, ...rest];
    });
    const res = await api.reorderChats(nextIds);
    setThreads(res.threads);
  }, []);

  const handleDeleteChat = useCallback(
    async (threadId: string) => {
      await api.deleteChat(threadId);
      const nextList = threadsRef.current.filter((t) => t.id !== threadId);
      setThreads(nextList);
      if (activeChatIdRef.current === threadId) {
        const visibleNext = nextList.filter(isVisibleThread);
        if (visibleNext.length > 0) {
          await handleSelectChat(visibleNext[0].id);
        } else {
          await handleNewNormalChat();
        }
      }
    },
    [handleNewNormalChat, handleSelectChat]
  );

  const handleUpdateChat = useCallback(
    async (patch: {
      kind?: "normal" | "project_branch";
      project_dir?: string;
      provider?: string;
      model?: string;
      effort?: string;
      service_tier?: string;
      branch_name?: string;
      worktree_path?: string;
      dry_run?: boolean;
      plan_mode?: boolean;
      orchestrator_enabled?: boolean;
      orchestrator_mode?: ExecutionMode;
      permission_mode?: ChatPermissionMode;
      web_search_enabled?: boolean;
      browser_enabled?: boolean;
    }) => {
      const cur = activeChatRef.current;
      if (!cur) return;
      if (cur.thread.id === DRAFT_CHAT_ID) {
        setActiveChat((prev) => {
          if (!prev || prev.thread.id !== DRAFT_CHAT_ID) return prev;
          return {
            ...prev,
            thread: {
              ...prev.thread,
              ...patch,
            },
          };
        });
        return;
      }
      const previous = pendingChatUpdate.current ?? Promise.resolve();
      const request = previous.catch(() => undefined).then(() => api.updateChat(cur.thread.id, patch));
      pendingChatUpdate.current = request;
      try {
        const updated = await request;
        if (activeChatIdRef.current === cur.thread.id) setActiveChat(updated);
        await refreshChats();
      } finally {
        if (pendingChatUpdate.current === request) pendingChatUpdate.current = null;
      }
    },
    [refreshChats]
  );

  const handleSelectProjectOnChat = useCallback(
    async (projectDir: string) => {
      if (!activeChatRef.current) return;
      if (!projectDir) {
        await handleUpdateChat({
          kind: "normal",
          project_dir: "",
          branch_name: "",
          worktree_path: "",
        });
        setBranchInfo(null);
        return;
      }
      let curBranch = "main";
      try {
        const b = await api.getBranches(projectDir);
        setBranchInfo(b);
        if (b.current_branch) curBranch = b.current_branch;
      } catch {
        setBranchInfo(null);
      }
      await handleUpdateChat({
        kind: "project_branch",
        project_dir: projectDir,
        branch_name: curBranch,
        worktree_path: "",
      });
    },
    [handleUpdateChat]
  );

  const handleSelectBranchOnChat = useCallback(
    async (branchName: string) => {
      const cur = activeChatRef.current;
      if (!cur || !cur.thread.project_dir) return;
      setErrorBanner(null);
      try {
        const res = await api.switchBranch({
          project_dir: cur.thread.project_dir,
          branch_name: branchName,
          create_new: false,
        });
        setBranchInfo(res);
        await handleUpdateChat({ branch_name: res.current_branch, worktree_path: "" });
      } catch (err) {
        setErrorBanner(err instanceof Error ? err.message : "Erro ao trocar de branch.");
      }
    },
    [handleUpdateChat]
  );

  const handleCreateWorktreeOnChat = useCallback(
    async (branchName: string) => {
      const cur = activeChatRef.current;
      if (!cur || !cur.thread.project_dir) return;
      setErrorBanner(null);
      try {
        const res = await api.createWorktree({
          project_dir: cur.thread.project_dir,
          branch_name: branchName,
        });
        setBranchInfo(res);
        await handleUpdateChat({
          branch_name: res.branch_name,
          worktree_path: res.worktree_path,
        });
      } catch (err) {
        setErrorBanner(err instanceof Error ? err.message : "Erro ao criar worktree.");
      }
    },
    [handleUpdateChat]
  );

  const ensurePersistedChat = useCallback(async (): Promise<ChatThread | null> => {
    const cur = activeChatRef.current;
    if (!cur) return null;
    if (cur.thread.id !== DRAFT_CHAT_ID) {
      const saved = await pendingChatUpdate.current;
      return saved?.thread.id === cur.thread.id ? saved.thread : cur.thread;
    }
    const t = cur.thread;
    let created = await api.createChat({
      title: "",
      kind: t.kind,
      project_dir: t.project_dir,
      branch_name: t.branch_name,
      worktree_path: t.worktree_path,
      provider: t.provider,
      model: t.model,
      effort: t.effort,
      dry_run: t.dry_run,
      plan_mode: t.plan_mode,
      orchestrator_enabled: t.orchestrator_enabled,
      permission_mode: t.permission_mode ?? "turbo",
      web_search_enabled: t.web_search_enabled ?? true,
      browser_enabled: t.browser_enabled ?? true,
    });
    if (t.orchestrator_mode || t.service_tier) {
      created = await api.updateChat(created.thread.id, {
        orchestrator_mode: t.orchestrator_mode || undefined,
        service_tier: t.service_tier || undefined,
      });
    }
    if (activeChatIdRef.current === DRAFT_CHAT_ID) {
      activeChatIdRef.current = created.thread.id;
      setActiveChat(created);
    }
    return created.thread;
  }, []);

  const handleEnsureThreadId = useCallback(async (): Promise<string | null> => {
    const t = await ensurePersistedChat();
    return t?.id ?? null;
  }, [ensurePersistedChat]);

  const handleSendChatMessage = useCallback(
    async (
      content: string,
      attachmentIds: string[] = [],
      localFiles: File[] = []
    ): Promise<string | null> => {
      const cur = activeChatRef.current;
      if (!cur) return null;
      const initialId = cur.thread.id;
      const startedAt = performance.now();
      setChatBusy(initialId, true, startedAt);
      setErrorBanner(null);
      let persistedId = initialId;
      try {
        const thread = await ensurePersistedChat();
        if (!thread) return null;
        persistedId = thread.id;
        if (persistedId !== initialId) {
          setChatBusy(persistedId, true, startedAt);
          setChatBusy(initialId, false);
        }

        let finalAttachmentIds = [...attachmentIds];
        if (localFiles.length > 0) {
          const uploaded = await api.uploadChatAttachments(thread.id, localFiles);
          finalAttachmentIds = [...finalAttachmentIds, ...uploaded.attachments.map((a) => a.id)];
        }

        const updated = await api.sendChatMessage(thread.id, {
          content,
          attachment_ids: finalAttachmentIds,
          preparation_ms: Math.round(performance.now() - startedAt),
          provider: thread.provider,
          model: thread.model,
          effort: thread.effort,
          dry_run: thread.dry_run,
          plan_mode: thread.plan_mode,
          orchestrator_enabled: thread.orchestrator_enabled,
          permission_mode: thread.permission_mode ?? "turbo",
          web_search_enabled: thread.web_search_enabled ?? true,
          browser_enabled: thread.browser_enabled ?? true,
        });
        if (activeChatIdRef.current === thread.id) {
          chatRevision.current++;
          setActiveChat(updated);
          openResponseTab(updated);
        }
        void Promise.all([refreshChats(), refreshProviders()]);
        const lastAssistant = [...updated.messages]
          .reverse()
          .find((m) => m.role === "assistant");
        return lastAssistant?.content ?? null;
      } catch (err) {
        if (activeChatIdRef.current === persistedId || activeChatIdRef.current === initialId) {
          setErrorBanner(err instanceof Error ? err.message : "Erro ao enviar mensagem.");
        }
        if (persistedId !== DRAFT_CHAT_ID) await refreshActiveChat(persistedId);
        return null;
      } finally {
        setChatBusy(initialId, false);
        setChatBusy(persistedId, false);
        setLiveActivityByThread((prev) => {
          if (!(persistedId in prev) && !(initialId in prev)) return prev;
          const next = { ...prev };
          delete next[initialId];
          delete next[persistedId];
          return next;
        });
        setLiveTurnByThread((prev) => {
          if (!(persistedId in prev) && !(initialId in prev)) return prev;
          const next = { ...prev };
          delete next[initialId];
          delete next[persistedId];
          return next;
        });
      }
    },
    [ensurePersistedChat, refreshActiveChat, refreshChats, refreshProviders, setChatBusy]
  );

  const updateMessage = useCallback(async (messageId: string, content?: string, action?: PlanReviewAction) => {
    const threadId = activeChatRef.current?.thread.id;
    if (!threadId || threadId === DRAFT_CHAT_ID) return false;
    setChatBusy(threadId, true);
    setErrorBanner(null);
    try {
      const snapshot = action ? await api.reviewChatPlan(threadId, messageId, action, content) : content === undefined
        ? await api.retryChatMessage(threadId, messageId)
        : await api.editChatMessage(threadId, messageId, content);
      if (activeChatIdRef.current === threadId) {
        chatRevision.current++;
        setActiveChat(snapshot);
        openResponseTab(snapshot);
      }
      void Promise.all([refreshChats(), refreshProviders()]);
      return true;
    } catch (err) {
      if (activeChatIdRef.current === threadId) {
        setErrorBanner(err instanceof Error ? err.message : "Erro ao tentar novamente.");
      }
      await refreshActiveChat(threadId);
      return false;
    } finally {
      setChatBusy(threadId, false);
      setLiveActivityByThread((prev) => {
        if (!(threadId in prev)) return prev;
        const next = { ...prev };
        delete next[threadId];
        return next;
      });
      setLiveTurnByThread((prev) => {
        if (!(threadId in prev)) return prev;
        const next = { ...prev };
        delete next[threadId];
        return next;
      });
    }
  }, [refreshActiveChat, refreshChats, refreshProviders, setChatBusy]);

  const handleRetryChatMessage = useCallback(async (messageId: string) => {
    await updateMessage(messageId);
  }, [updateMessage]);

  const handleStopChat = useCallback(async () => {
    const cur = activeChatRef.current;
    if (!cur || cur.thread.id === DRAFT_CHAT_ID) return;
    const tid = cur.thread.id;
    setStoppingChats((prev) => {
      const next = new Set(prev);
      next.add(tid);
      return next;
    });
    try {
      const stopped = await api.stopChat(tid);
      if (activeChatIdRef.current === tid) {
        setActiveChat(stopped);
      }
      setLiveActivityByThread((prev) => {
        if (!(tid in prev)) return prev;
        const next = { ...prev };
        delete next[tid];
        return next;
      });
      await refreshChats();
    } catch (err) {
      setErrorBanner(err instanceof Error ? err.message : "Erro ao interromper execução.");
    } finally {
      setStoppingChats((prev) => {
        const next = new Set(prev);
        next.delete(tid);
        return next;
      });
    }
  }, [refreshChats]);

  const handleResumeRun = useCallback(async () => {
    const cur = activeChatRef.current;
    const runId = cur?.linked_run?.run.id;
    if (!runId || !cur) return;
    setChatBusy(cur.thread.id, true);
    try {
      await api.resumeRun(runId);
      browserRun.current = runId;
      await refreshActiveChat(cur.thread.id);
    } finally {
      setChatBusy(cur.thread.id, false);
    }
  }, [refreshActiveChat, setChatBusy]);

  const handleRefreshAfterVoiceTurn = useCallback(async () => {
    const cur = activeChatRef.current;
    if (!cur) return;
    await Promise.all([
      refreshActiveChat(cur.thread.id),
      refreshChats(),
      refreshProviders(),
    ]);
  }, [refreshActiveChat, refreshChats, refreshProviders]);

  // ---- Inline Orchestrated Run Actions ----
  const handleApproveRun = useCallback(
    async (note: string) => {
      const cur = activeChatRef.current;
      const runId = cur?.linked_run?.run.id;
      if (!runId || !cur) return;
      setChatBusy(cur.thread.id, true);
      try {
        await api.approveRun(runId, note);
        browserRun.current = runId;
        await refreshActiveChat(cur.thread.id);
      } finally {
        setChatBusy(cur.thread.id, false);
      }
    },
    [refreshActiveChat, setChatBusy]
  );

  const handleAdjustRun = useCallback(
    async (feedback: string) => {
      const cur = activeChatRef.current;
      const runId = cur?.linked_run?.run.id;
      if (!runId || !cur) return;
      setChatBusy(cur.thread.id, true);
      try {
        await api.adjustPlan(runId, feedback);
        await refreshActiveChat(cur.thread.id);
      } finally {
        setChatBusy(cur.thread.id, false);
      }
    },
    [refreshActiveChat, setChatBusy]
  );

  const handleResumeFlaw = useCallback(
    async (note: string, action: "continue" | "replan") => {
      const cur = activeChatRef.current;
      const runId = cur?.linked_run?.run.id;
      if (!runId || !cur) return;
      setChatBusy(cur.thread.id, true);
      try {
        await api.resumeFlaw(runId, note, action);
        browserRun.current = runId;
        await refreshActiveChat(cur.thread.id);
      } finally {
        setChatBusy(cur.thread.id, false);
      }
    },
    [refreshActiveChat, setChatBusy]
  );

  const handlePauseRun = useCallback(async () => {
    const cur = activeChatRef.current;
    const runId = cur?.linked_run?.run.id;
    if (!runId || !cur) return;
    await api.pauseRun(runId);
    await refreshActiveChat(cur.thread.id);
  }, [refreshActiveChat]);

  const handleFailoverRun = useCallback(async () => {
    const cur = activeChatRef.current;
    const runId = cur?.linked_run?.run.id;
    if (!runId || !cur) return;
    await api.forceFailover(runId);
    setFailoverPulseKey((k) => k + 1);
    await Promise.all([refreshActiveChat(cur.thread.id), refreshProviders()]);
  }, [refreshActiveChat, refreshProviders]);

  const handleRefreshDiff = useCallback(async () => {
    const runId = activeChatRef.current?.linked_run?.run.id;
    if (!runId) return;
    const diff = await api.getDiff(runId);
    setDiffSummary(diff);
  }, []);

  const handleToggleCollapse = useCallback(() => setSidebarCollapsed((c) => !c), []);
  const handleOpenAddProject = useCallback(() => setAddProjectModalOpen(true), []);
  const handleCloseDrawer = useCallback(() => setInspectedProviderId(null), []);
  const handleRefreshCustomizationsDefault = useCallback(
    () => refreshCustomizations(settingsRef.current.default_project_dir),
    [refreshCustomizations]
  );
  const handlePropagateAll = useCallback(() => handleRevalidate(undefined, false), [handleRevalidate]);

  const waveStatus = activeChat?.linked_run?.run.status ?? "idle";
  const wavePaused = callOverlayOpen || addProjectModalOpen || inspectedProviderId !== null;
  const inspectedProvider = useMemo(
    () => providers.find((p) => p.provider === inspectedProviderId) ?? null,
    [providers, inspectedProviderId]
  );

  return (
    <div className="relative flex h-screen w-screen overflow-hidden bg-abyss text-slate-100">
      <WaveCanvas
        status={waveStatus}
        failoverPulseKey={failoverPulseKey}
        paused={wavePaused}
      />

      <Sidebar
        collapsed={sidebarCollapsed}
        activeView={activeView}
        activeChatId={activeChat?.thread.id ?? null}
        userName={appSettings.user_name}
        projects={projects}
        discoveredProjects={discoveredProjects}
        threads={threads}
        providers={providers}
        skillsCount={customizations?.skills.length ?? 0}
        mcpsCount={customizations?.mcps.length ?? 0}
        addProjectModalOpen={addProjectModalOpen}
        onSetAddProjectModalOpen={setAddProjectModalOpen}
        onToggleCollapse={handleToggleCollapse}
        onSelectView={setActiveView}
        onNewNormalChat={handleNewNormalChat}
        onNewProjectChat={handleNewProjectChat}
        onSelectChat={handleSelectChat}
        onDeleteChat={handleDeleteChat}
        onRenameChat={handleRenameChat}
        onTogglePinChat={handleTogglePinChat}
        onSetChatColor={handleSetChatColor}
        onReorderChats={handleReorderChats}
        onAddProject={handleAddProject}
        onDeleteProject={handleDeleteProject}
        onInspectSubscription={setInspectedProviderId}
        onRefreshUsage={handleRefreshUsage}
      />

      <div className="relative z-10 flex flex-1 flex-col overflow-hidden">
        {errorBanner && (
          <div className="relative z-30 mx-6 mt-3">
            <div className="rounded-xl border border-tide-amber/35 bg-tide-amber/10 px-4 py-2.5 text-xs text-tide-amber flex items-center justify-between">
              <span>{errorBanner}</span>
              <button
                type="button"
                onClick={() => setErrorBanner(null)}
                className="underline ml-4"
              >
                fechar
              </button>
            </div>
          </div>
        )}

        {activeView === "chat" && activeChat && (
          <ChatWorkspace
            key={workspaceKey}
            snapshot={activeChat}
            isDraft={activeChat.thread.id === DRAFT_CHAT_ID}
            providers={providers}
            projects={projects}
            orchestratorSettings={settings}
            appSettings={appSettings}
            branchInfo={branchInfo}
            sseConnected={sseConnected}
            diffSummary={diffSummary}
            busySince={busyChats.get(activeChat.thread.id)}
            stopping={stoppingChats.has(activeChat.thread.id)}
            liveActivity={liveActivityByThread[activeChat.thread.id] ?? ""}
            liveTurn={liveTurnByThread[activeChat.thread.id]}
            onSendMessage={handleSendChatMessage}
            onRetryMessage={handleRetryChatMessage}
            onEditMessage={updateMessage}
            onReviewPlan={updateMessage}
            onStopChat={handleStopChat}
            onEnsureThread={handleEnsureThreadId}
            onRefreshAfterVoiceTurn={handleRefreshAfterVoiceTurn}
            onUpdateAppSettings={handleSaveAppSettings}
            onUpdateThread={handleUpdateChat}
            onSelectProjectOnChat={handleSelectProjectOnChat}
            onSelectBranchOnChat={handleSelectBranchOnChat}
            onCreateWorktreeOnChat={handleCreateWorktreeOnChat}
            onOpenAddProject={handleOpenAddProject}
            onInspectSubscription={setInspectedProviderId}
            onApproveRun={handleApproveRun}
            onAdjustRun={handleAdjustRun}
            onResumeFlaw={handleResumeFlaw}
            onPauseRun={handlePauseRun}
            onResumeRun={handleResumeRun}
            onFailoverRun={handleFailoverRun}
            onRefreshDiff={handleRefreshDiff}
            onCallOpenChange={setCallOverlayOpen}
          />
        )}

        <Suspense fallback={null}>
          {activeView === "orchestrator_settings" && (
            <OrchestratorSettingsView
              providers={providers}
              settings={settings}
              onUpdateSettings={handleUpdateSettings}
              onReorder={handleReorder}
              onInspectSubscription={setInspectedProviderId}
            />
          )}

          {activeView === "customizations" && (
            <CustomizationsView
              overview={customizations}
              projectDir={settings.default_project_dir}
              onRefresh={handleRefreshCustomizationsDefault}
              onPropagateAll={handlePropagateAll}
            />
          )}

          {activeView === "settings" && (
            <SettingsView
              settings={appSettings}
              providers={providers}
              onSaveSettings={handleSaveAppSettings}
            />
          )}
        </Suspense>
      </div>

      <SubscriptionDrawer
        provider={inspectedProvider}
        activeMode={settings.mode}
        activeProfile={inspectedProvider ? profileForMode(inspectedProvider, settings.mode, settings.model_profiles) : undefined}
        onClose={handleCloseDrawer}
        onRevalidate={handleRevalidate}
        onRefreshUsage={handleRefreshUsage}
        onUnlock={handleUnlock}
      />
    </div>
  );
}
