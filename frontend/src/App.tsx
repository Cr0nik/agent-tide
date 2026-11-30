import { useCallback, useEffect, useRef, useState } from "react";
import { api, subscribeTideEvents } from "./api";
import { ChatWorkspace } from "./components/ChatWorkspace";
import { CustomizationsView } from "./components/CustomizationsView";
import { OrchestratorSettingsView } from "./components/OrchestratorSettingsView";
import { Sidebar, type ActiveView } from "./components/Sidebar";
import { SubscriptionDrawer } from "./components/SubscriptionDrawer";
import { WaveCanvas } from "./components/WaveCanvas";
import type {
  BranchInfo,
  ChatSnapshot,
  ChatThread,
  CustomizationsOverview,
  GitDiffSummary,
  OrchestratorSettings,
  ProviderInfo,
  TideEvent,
} from "./types";

const DEFAULT_SETTINGS: OrchestratorSettings = {
  mode: "power",
  cross_review: true,
  dry_run: true,
  default_project_dir: "",
  provider_order: ["gemini", "claude", "codex"],
};

export default function App() {
  const [sidebarCollapsed, setSidebarCollapsed] = useState(false);
  const [activeView, setActiveView] = useState<ActiveView>("chat");

  const [providers, setProviders] = useState<ProviderInfo[]>([]);
  const [settings, setSettings] = useState<OrchestratorSettings>(DEFAULT_SETTINGS);
  const [sseConnected, setSseConnected] = useState(false);

  const [threads, setThreads] = useState<ChatThread[]>([]);
  const [activeChat, setActiveChat] = useState<ChatSnapshot | null>(null);
  const [diffSummary, setDiffSummary] = useState<GitDiffSummary | null>(null);
  const [branchInfo, setBranchInfo] = useState<BranchInfo | null>(null);
  const [customizations, setCustomizations] = useState<CustomizationsOverview | null>(null);
  const [inspectedProviderId, setInspectedProviderId] = useState<string | null>(null);

  const [busy, setBusy] = useState(false);
  const [errorBanner, setErrorBanner] = useState<string | null>(null);
  const [failoverPulseKey, setFailoverPulseKey] = useState(0);

  const activeChatIdRef = useRef<string | null>(null);
  activeChatIdRef.current = activeChat?.thread.id ?? null;

  const refreshBranches = useCallback(async (dir: string) => {
    if (!dir) return;
    try {
      const b = await api.getBranches(dir);
      setBranchInfo(b);
    } catch {
      setBranchInfo(null);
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
      setActiveChat(snap);
    } catch {
      // ignore
    }
  }, []);

  const refreshProviders = useCallback(async () => {
    try {
      const prov = await api.getProviders(false);
      setProviders(prov.providers);
    } catch {
      // ignore
    }
  }, []);

  const loadInitial = useCallback(async () => {
    try {
      const [health, prov, orchCfg, chatsRes] = await Promise.all([
        api.health(),
        api.getProviders(false),
        api.getOrchestratorSettings(),
        api.listChats(),
      ]);
      const dir = orchCfg.default_project_dir || health.default_project_dir;
      setProviders(prov.providers);
      setSettings({ ...orchCfg, default_project_dir: dir });
      setThreads(chatsRes.threads);

      if (chatsRes.threads.length > 0) {
        const first = await api.getChat(chatsRes.threads[0].id);
        setActiveChat(first);
      } else {
        const created = await api.createChat({
          kind: "normal",
          provider: prov.providers[0]?.provider ?? "gemini",
          dry_run: orchCfg.dry_run,
          orchestrator_enabled: false,
        });
        setActiveChat(created);
        setThreads([created.thread]);
      }

      void refreshBranches(dir);
      void refreshCustomizations(dir);
    } catch (err) {
      setErrorBanner(
        err instanceof Error ? err.message : "Falha ao conectar ao backend na porta 8420."
      );
    }
  }, [refreshBranches, refreshCustomizations]);

  useEffect(() => {
    void loadInitial();
  }, [loadInitial]);

  useEffect(() => {
    const unsub = subscribeTideEvents(
      (evt: TideEvent) => {
        if (evt.event_type === "tide.failover") {
          setFailoverPulseKey((k) => k + 1);
          void refreshProviders();
        }
        if (
          evt.event_type.startsWith("provider") ||
          evt.event_type.startsWith("checkpoint.") ||
          evt.event_type.startsWith("chat.") ||
          evt.event_type === "run.completed" ||
          evt.event_type === "run.approved"
        ) {
          void refreshProviders();
        }
        if (evt.event_type.startsWith("chat.")) {
          void refreshChats();
        }
        if (activeChatIdRef.current) {
          void refreshActiveChat(activeChatIdRef.current);
        }
      },
      (connected) => setSseConnected(connected)
    );
    return unsub;
  }, [refreshActiveChat, refreshChats, refreshProviders]);

  // ---- Global Orchestrator Settings & Providers ----
  const handleUpdateSettings = async (patch: Partial<OrchestratorSettings>) => {
    const updated = await api.updateOrchestratorSettings(patch);
    setSettings(updated);
    if (patch.default_project_dir) {
      void refreshBranches(patch.default_project_dir);
    }
  };

  const handleReorder = async (nextOrder: string[]) => {
    setProviders((prev) => {
      const map = new Map(prev.map((p) => [p.provider, p]));
      return nextOrder.map((id) => map.get(id)).filter(Boolean) as ProviderInfo[];
    });
    const res = await api.setProviderOrder(nextOrder);
    setProviders(res.providers);
  };

  const handleRevalidate = async (provider?: string, fixGeminiOAuth = false) => {
    setErrorBanner(null);
    const res = await api.revalidateProviders({
      provider,
      workspace_dir: settings.default_project_dir || undefined,
      fix_gemini_oauth: fixGeminiOAuth,
    });
    setProviders(res.providers);
    await refreshCustomizations(settings.default_project_dir);
  };

  const handleUnlock = async (provider: string) => {
    const res = await api.unlockProvider(provider);
    setProviders(res.providers);
  };

  // ---- Chat & Branch Actions ----
  const handleNewChat = async (kind: "normal" | "project_branch", branchName?: string) => {
    setErrorBanner(null);
    const created = await api.createChat({
      kind,
      project_dir: kind === "project_branch" ? settings.default_project_dir : "",
      branch_name:
        kind === "project_branch" ? branchName || branchInfo?.current_branch || "main" : "",
      provider: providers[0]?.provider ?? "gemini",
      dry_run: settings.dry_run,
      orchestrator_enabled: false,
    });
    setActiveChat(created);
    setActiveView("chat");
    await refreshChats();
  };

  const handleSelectChat = async (threadId: string) => {
    const snap = await api.getChat(threadId);
    setActiveChat(snap);
    setActiveView("chat");
  };

  const handleDeleteChat = async (threadId: string) => {
    await api.deleteChat(threadId);
    const nextList = threads.filter((t) => t.id !== threadId);
    setThreads(nextList);
    if (activeChat?.thread.id === threadId) {
      if (nextList.length > 0) {
        const nextSnap = await api.getChat(nextList[0].id);
        setActiveChat(nextSnap);
      } else {
        await handleNewChat("normal");
      }
    }
  };

  const handleTogglePinChat = async (thread: ChatThread) => {
    await api.updateChat(thread.id, { pinned: !thread.pinned });
    await refreshChats();
  };

  const handleUpdateChat = async (patch: {
    provider?: string;
    model?: string;
    effort?: string;
    branch_name?: string;
    dry_run?: boolean;
    orchestrator_enabled?: boolean;
  }) => {
    if (!activeChat) return;
    const updated = await api.updateChat(activeChat.thread.id, patch);
    setActiveChat(updated);
    await refreshChats();
  };

  const handleSendChatMessage = async (content: string) => {
    if (!activeChat) return;
    setBusy(true);
    setErrorBanner(null);
    try {
      const updated = await api.sendChatMessage(activeChat.thread.id, {
        content,
        provider: activeChat.thread.provider,
        model: activeChat.thread.model,
        effort: activeChat.thread.effort,
        dry_run: activeChat.thread.dry_run,
        orchestrator_enabled: activeChat.thread.orchestrator_enabled,
      });
      setActiveChat(updated);
      await Promise.all([refreshChats(), refreshProviders()]);
    } catch (err) {
      setErrorBanner(err instanceof Error ? err.message : "Erro ao enviar mensagem.");
    } finally {
      setBusy(false);
    }
  };

  const handleSwitchBranch = async (branchName: string, createNew = false) => {
    if (!settings.default_project_dir) return;
    setErrorBanner(null);
    try {
      const res = await api.switchBranch({
        project_dir: settings.default_project_dir,
        branch_name: branchName,
        create_new: createNew,
      });
      setBranchInfo(res);
    } catch (err) {
      setErrorBanner(err instanceof Error ? err.message : "Erro ao alternar branch.");
    }
  };

  // ---- Inline Orchestrated Run Actions ----
  const activeRunId = activeChat?.linked_run?.run.id;

  const handleApproveRun = async (note: string) => {
    if (!activeRunId || !activeChat) return;
    setBusy(true);
    try {
      await api.approveRun(activeRunId, note);
      await refreshActiveChat(activeChat.thread.id);
    } finally {
      setBusy(false);
    }
  };

  const handleAdjustRun = async (feedback: string) => {
    if (!activeRunId || !activeChat) return;
    setBusy(true);
    try {
      await api.adjustPlan(activeRunId, feedback);
      await refreshActiveChat(activeChat.thread.id);
    } finally {
      setBusy(false);
    }
  };

  const handleResumeFlaw = async (note: string, action: "continue" | "replan") => {
    if (!activeRunId || !activeChat) return;
    setBusy(true);
    try {
      await api.resumeFlaw(activeRunId, note, action);
      await refreshActiveChat(activeChat.thread.id);
    } finally {
      setBusy(false);
    }
  };

  const handlePauseRun = async () => {
    if (!activeRunId || !activeChat) return;
    await api.pauseRun(activeRunId);
    await refreshActiveChat(activeChat.thread.id);
  };

  const handleFailoverRun = async () => {
    if (!activeRunId || !activeChat) return;
    await api.forceFailover(activeRunId);
    setFailoverPulseKey((k) => k + 1);
    await Promise.all([refreshActiveChat(activeChat.thread.id), refreshProviders()]);
  };

  const handleRefreshDiff = async () => {
    if (!activeRunId) return;
    const diff = await api.getDiff(activeRunId);
    setDiffSummary(diff);
  };

  const waveStatus = activeChat?.linked_run?.run.status ?? "idle";
  const inspectedProvider =
    providers.find((p) => p.provider === inspectedProviderId) ?? null;

  return (
    <div className="relative flex h-screen w-screen overflow-hidden bg-abyss text-slate-100">
      <WaveCanvas status={waveStatus} failoverPulseKey={failoverPulseKey} />

      <Sidebar
        collapsed={sidebarCollapsed}
        activeView={activeView}
        activeChatId={activeChat?.thread.id ?? null}
        threads={threads}
        providers={providers}
        branchInfo={branchInfo}
        skillsCount={customizations?.skills.length ?? 0}
        mcpsCount={customizations?.mcps.length ?? 0}
        onToggleCollapse={() => setSidebarCollapsed((c) => !c)}
        onSelectView={setActiveView}
        onNewNormalChat={() => handleNewChat("normal")}
        onNewProjectBranchChat={(b) => handleNewChat("project_branch", b)}
        onSelectChat={handleSelectChat}
        onDeleteChat={handleDeleteChat}
        onTogglePinChat={handleTogglePinChat}
        onSwitchBranch={handleSwitchBranch}
        onInspectSubscription={setInspectedProviderId}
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
            orchestratorSettings={settings}
            branchInfo={branchInfo}
            sseConnected={sseConnected}
            diffSummary={diffSummary}
            busy={busy}
            onSendMessage={handleSendChatMessage}
            onUpdateThread={handleUpdateChat}
            onOpenOrchestratorSettings={() => setActiveView("orchestrator_settings")}
            onInspectSubscription={setInspectedProviderId}
            onApproveRun={handleApproveRun}
            onAdjustRun={handleAdjustRun}
            onResumeFlaw={handleResumeFlaw}
            onPauseRun={handlePauseRun}
            onFailoverRun={handleFailoverRun}
            onRefreshDiff={handleRefreshDiff}
          />
        )}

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
            onRefresh={() => refreshCustomizations(settings.default_project_dir)}
            onPropagateAll={() => handleRevalidate(undefined, false)}
          />
        )}
      </div>

      <SubscriptionDrawer
        provider={inspectedProvider}
        activeMode={settings.mode}
        onClose={() => setInspectedProviderId(null)}
        onRevalidate={handleRevalidate}
        onUnlock={handleUnlock}
      />
    </div>
  );
}
