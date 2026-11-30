import { lazy, Suspense, useCallback, useEffect, useMemo, useRef, useState } from "react";
import { api, subscribeTideEvents } from "./api";
import { ChatWorkspace } from "./components/ChatWorkspace";
import { Sidebar, type ActiveView } from "./components/Sidebar";
import { SubscriptionDrawer } from "./components/SubscriptionDrawer";
import { WaveCanvas } from "./components/WaveCanvas";
import { profileForMode } from "./modelOptions";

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
  ChatSnapshot,
  ChatThread,
  CustomizationsOverview,
  GitDiffSummary,
  OrchestratorSettings,
  ProjectItem,
  ProviderInfo,
  TideEvent,
} from "./types";

const DEFAULT_SETTINGS: OrchestratorSettings = {
  mode: "power",
  cross_review: true,
  dry_run: true,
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
};

export default function App() {
  const [sidebarCollapsed, setSidebarCollapsed] = useState(false);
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
  const [diffSummary, setDiffSummary] = useState<GitDiffSummary | null>(null);
  const [branchInfo, setBranchInfo] = useState<BranchInfo | null>(null);
  const [customizations, setCustomizations] = useState<CustomizationsOverview | null>(null);
  const [inspectedProviderId, setInspectedProviderId] = useState<string | null>(null);

  const [busy, setBusy] = useState(false);
  const [errorBanner, setErrorBanner] = useState<string | null>(null);
  const [failoverPulseKey, setFailoverPulseKey] = useState(0);
  const [callOverlayOpen, setCallOverlayOpen] = useState(false);

  const activeChatRef = useRef<ChatSnapshot | null>(null);
  const pendingChatUpdate = useRef<Promise<ChatSnapshot> | null>(null);
  const pendingSettingsUpdate = useRef<Promise<unknown>>(Promise.resolve());
  activeChatRef.current = activeChat;
  const activeChatIdRef = useRef<string | null>(null);
  activeChatIdRef.current = activeChat?.thread.id ?? null;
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
    try {
      const snap = await api.getChat(threadId);
      // Guard against stale async fetch overwriting a newly opened conversation
      if (activeChatIdRef.current === threadId) {
        setActiveChat(snap);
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

      if (chatsRes.threads.length > 0) {
        const first = await api.getChat(chatsRes.threads[0].id);
        setActiveChat(first);
        if (first.thread.project_dir) {
          void refreshBranches(first.thread.project_dir);
        }
      } else {
        const created = await api.createChat({
          kind: "normal",
          provider: prov.providers[0]?.provider ?? "gemini",
          dry_run: userCfg.default_dry_run,
          plan_mode: false,
          orchestrator_enabled: false,
          web_search_enabled: true,
          browser_enabled: true,
        });
        setActiveChat(created);
        setThreads([created.thread]);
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
      if (document.visibilityState === "visible" && Date.now() - lastQuotaPollRef.current > 15_000) {
        void refreshProviders();
      }
    };
    document.addEventListener("visibilitychange", onVisibility);
    return () => {
      window.clearInterval(id);
      document.removeEventListener("visibilitychange", onVisibility);
    };
  }, [refreshProviders]);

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
      pendingChatId = threadId;
      if (activeChatTimer !== null) return;
      activeChatTimer = window.setTimeout(() => {
        activeChatTimer = null;
        const targetId = pendingChatId;
        pendingChatId = null;
        if (targetId && activeChatIdRef.current === targetId) {
          void refreshActiveChat(targetId);
        }
      }, 160);
    };

    const unsub = subscribeTideEvents(
      (evt: TideEvent) => {
        if (evt.event_type === "tide.failover") {
          setFailoverPulseKey((k) => k + 1);
          scheduleProviders(true);
        } else if (
          evt.event_type === "run.completed" ||
          evt.event_type === "run.approved" ||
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
          const evtThreadId =
            typeof evt.payload?.thread_id === "string" ? evt.payload.thread_id : "";
          if (
            evt.event_type !== "chat.created" &&
            activeChatIdRef.current &&
            (!evtThreadId || evtThreadId === activeChatIdRef.current)
          ) {
            scheduleActiveChat(activeChatIdRef.current);
          }
          return;
        }
        if (activeChatIdRef.current) {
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
      setSettings(await request);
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
    setAppSettings((prev) => ({ ...prev, ...patch }));
    try {
      const saved = await api.updateAppSettings(patch);
      setAppSettings({ ...DEFAULT_APP_SETTINGS, ...saved });
    } catch (err) {
      setErrorBanner(
        err instanceof Error ? err.message : "Erro ao salvar configurações."
      );
    }
  }, []);

  // ---- Chat & Branch / Worktree Actions ----
  const handleNewNormalChat = useCallback(async () => {
    setErrorBanner(null);
    const created = await api.createChat({
      kind: "normal",
      provider: providersRef.current[0]?.provider ?? "gemini",
      dry_run: appSettingsRef.current.default_dry_run,
      plan_mode: false,
      orchestrator_enabled: false,
      web_search_enabled: true,
      browser_enabled: true,
    });
    activeChatIdRef.current = created.thread.id;
    setActiveChat(created);
    setActiveView("chat");
    setThreads((prev) => [
      ...prev.filter((t) => t.pinned),
      created.thread,
      ...prev.filter((t) => !t.pinned && t.id !== created.thread.id),
    ]);
    await refreshChats();
  }, [refreshChats]);

  const handleNewProjectChat = useCallback(
    async (projectPath: string) => {
      setErrorBanner(null);
      let curBranch = "main";
      try {
        const b = await api.getBranches(projectPath);
        setBranchInfo(b);
        if (b.current_branch) curBranch = b.current_branch;
      } catch {
        // non-git folder ok
      }
      const created = await api.createChat({
        kind: "project_branch",
        project_dir: projectPath,
        branch_name: curBranch,
        provider: providersRef.current[0]?.provider ?? "gemini",
        dry_run: appSettingsRef.current.default_dry_run,
        plan_mode: false,
        orchestrator_enabled: false,
        web_search_enabled: true,
        browser_enabled: true,
      });
      activeChatIdRef.current = created.thread.id;
      setActiveChat(created);
      setActiveView("chat");
      setThreads((prev) => [
        ...prev.filter((t) => t.pinned),
        created.thread,
        ...prev.filter((t) => !t.pinned && t.id !== created.thread.id),
      ]);
      await refreshChats();
    },
    [refreshChats]
  );

  const handleSelectChat = useCallback(async (threadId: string) => {
    activeChatIdRef.current = threadId;
    const snap = await api.getChat(threadId);
    if (activeChatIdRef.current === threadId) {
      setActiveChat(snap);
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
        if (nextList.length > 0) {
          const nextSnap = await api.getChat(nextList[0].id);
          setActiveChat(nextSnap);
        } else {
          await handleNewNormalChat();
        }
      }
    },
    [handleNewNormalChat]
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
      permission_mode?: ChatPermissionMode;
      web_search_enabled?: boolean;
      browser_enabled?: boolean;
    }) => {
      const cur = activeChatRef.current;
      if (!cur) return;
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

  const handleSendChatMessage = useCallback(
    async (content: string, attachmentIds: string[] = []): Promise<string | null> => {
      const cur = activeChatRef.current;
      if (!cur) return null;
      setBusy(true);
      setErrorBanner(null);
      try {
        const saved = await pendingChatUpdate.current;
        const thread = saved?.thread.id === cur.thread.id ? saved.thread : cur.thread;
        const updated = await api.sendChatMessage(thread.id, {
          content,
          attachment_ids: attachmentIds,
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
        setActiveChat(updated);
        await Promise.all([refreshChats(), refreshProviders()]);
        const lastAssistant = [...updated.messages]
          .reverse()
          .find((m) => m.role === "assistant");
        return lastAssistant?.content ?? null;
      } catch (err) {
        setErrorBanner(err instanceof Error ? err.message : "Erro ao enviar mensagem.");
        return null;
      } finally {
        setBusy(false);
      }
    },
    [refreshChats, refreshProviders]
  );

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
      setBusy(true);
      try {
        await api.approveRun(runId, note);
        await refreshActiveChat(cur.thread.id);
      } finally {
        setBusy(false);
      }
    },
    [refreshActiveChat]
  );

  const handleAdjustRun = useCallback(
    async (feedback: string) => {
      const cur = activeChatRef.current;
      const runId = cur?.linked_run?.run.id;
      if (!runId || !cur) return;
      setBusy(true);
      try {
        await api.adjustPlan(runId, feedback);
        await refreshActiveChat(cur.thread.id);
      } finally {
        setBusy(false);
      }
    },
    [refreshActiveChat]
  );

  const handleResumeFlaw = useCallback(
    async (note: string, action: "continue" | "replan") => {
      const cur = activeChatRef.current;
      const runId = cur?.linked_run?.run.id;
      if (!runId || !cur) return;
      setBusy(true);
      try {
        await api.resumeFlaw(runId, note, action);
        await refreshActiveChat(cur.thread.id);
      } finally {
        setBusy(false);
      }
    },
    [refreshActiveChat]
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
  const handleOpenOrchestratorSettings = useCallback(
    () => setActiveView("orchestrator_settings"),
    []
  );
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
            snapshot={activeChat}
            providers={providers}
            projects={projects}
            orchestratorSettings={settings}
            appSettings={appSettings}
            branchInfo={branchInfo}
            sseConnected={sseConnected}
            diffSummary={diffSummary}
            busy={busy}
            onSendMessage={handleSendChatMessage}
            onRefreshAfterVoiceTurn={handleRefreshAfterVoiceTurn}
            onUpdateAppSettings={handleSaveAppSettings}
            onUpdateThread={handleUpdateChat}
            onSelectProjectOnChat={handleSelectProjectOnChat}
            onSelectBranchOnChat={handleSelectBranchOnChat}
            onCreateWorktreeOnChat={handleCreateWorktreeOnChat}
            onOpenAddProject={handleOpenAddProject}
            onOpenOrchestratorSettings={handleOpenOrchestratorSettings}
            onInspectSubscription={setInspectedProviderId}
            onApproveRun={handleApproveRun}
            onAdjustRun={handleAdjustRun}
            onResumeFlaw={handleResumeFlaw}
            onPauseRun={handlePauseRun}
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
