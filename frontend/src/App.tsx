import { useCallback, useEffect, useRef, useState } from "react";
import { api, subscribeTideEvents } from "./api";
import { ChatWorkspace } from "./components/ChatWorkspace";
import { CheckpointFlow } from "./components/CheckpointFlow";
import { CommandBar } from "./components/CommandBar";
import { CritiqueDrawer } from "./components/CritiqueDrawer";
import { CustomizationsView } from "./components/CustomizationsView";
import { Sidebar, type ActiveView } from "./components/Sidebar";
import { TideRail } from "./components/TideRail";
import { WaveCanvas } from "./components/WaveCanvas";
import type {
  BranchInfo,
  ChatSnapshot,
  ChatThread,
  CustomizationsOverview,
  ExecutionMode,
  GitDiffSummary,
  ProviderInfo,
  Run,
  RunSnapshot,
  TideEvent,
} from "./types";

export default function App() {
  const [sidebarCollapsed, setSidebarCollapsed] = useState(false);
  const [activeView, setActiveView] = useState<ActiveView>("orchestrator");

  const [providers, setProviders] = useState<ProviderInfo[]>([]);
  const [sseConnected, setSseConnected] = useState(false);
  const [mode, setMode] = useState<ExecutionMode>("power");
  const [crossReview, setCrossReview] = useState(true);
  const [dryRun, setDryRun] = useState(true);
  const [projectDir, setProjectDir] = useState("");

  const [runsList, setRunsList] = useState<Run[]>([]);
  const [snapshot, setSnapshot] = useState<RunSnapshot | null>(null);
  const [diffSummary, setDiffSummary] = useState<GitDiffSummary | null>(null);

  const [threads, setThreads] = useState<ChatThread[]>([]);
  const [activeChat, setActiveChat] = useState<ChatSnapshot | null>(null);
  const [branchInfo, setBranchInfo] = useState<BranchInfo | null>(null);
  const [customizations, setCustomizations] = useState<CustomizationsOverview | null>(null);

  const [busy, setBusy] = useState(false);
  const [errorBanner, setErrorBanner] = useState<string | null>(null);
  const [failoverPulseKey, setFailoverPulseKey] = useState(0);

  const activeRunIdRef = useRef<string | null>(null);
  activeRunIdRef.current = snapshot?.run.id ?? null;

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

  const refreshRuns = useCallback(async () => {
    try {
      const { runs } = await api.listRuns();
      setRunsList(runs);
      return runs;
    } catch {
      return [];
    }
  }, []);

  const refreshRun = useCallback(async (runId: string) => {
    try {
      const fresh = await api.getRun(runId);
      setSnapshot(fresh);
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
      const [health, prov, chatsRes, runsRes] = await Promise.all([
        api.health(),
        api.getProviders(false),
        api.listChats(),
        api.listRuns(),
      ]);
      const dir = health.default_project_dir;
      setProjectDir((prev) => prev || dir);
      setProviders(prov.providers);
      setThreads(chatsRes.threads);
      setRunsList(runsRes.runs);
      if (runsRes.runs.length > 0 && !activeRunIdRef.current) {
        const latest = await api.getRun(runsRes.runs[0].id);
        setSnapshot(latest);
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
    if (!projectDir) return;
    const t = setTimeout(() => {
      void refreshBranches(projectDir);
    }, 350);
    return () => clearTimeout(t);
  }, [projectDir, refreshBranches]);

  useEffect(() => {
    const unsub = subscribeTideEvents(
      (evt: TideEvent) => {
        if (evt.event_type === "tide.failover") {
          setFailoverPulseKey((k) => k + 1);
          void refreshProviders();
        }
        if (
          evt.event_type.startsWith("provider") ||
          evt.event_type === "run.completed" ||
          evt.event_type === "run.approved"
        ) {
          void refreshProviders();
        }
        if (evt.event_type.startsWith("run.")) {
          void refreshRuns();
        }
        if (evt.event_type.startsWith("chat.")) {
          void refreshChats();
        }
        const targetId = evt.run_id || activeRunIdRef.current;
        if (targetId && (!activeRunIdRef.current || targetId === activeRunIdRef.current)) {
          void refreshRun(targetId);
        }
      },
      (connected) => setSseConnected(connected)
    );
    return unsub;
  }, [refreshChats, refreshProviders, refreshRun, refreshRuns]);

  // ---- Provider actions ----
  const handleReorder = async (nextOrder: string[]) => {
    setProviders((prev) => {
      const map = new Map(prev.map((p) => [p.provider, p]));
      return nextOrder.map((id) => map.get(id)).filter(Boolean) as ProviderInfo[];
    });
    try {
      const res = await api.setProviderOrder(nextOrder);
      setProviders(res.providers);
    } catch (err) {
      setErrorBanner(err instanceof Error ? err.message : "Erro ao reordenar provedores");
    }
  };

  const handleRevalidate = async (provider?: string, fixGeminiOAuth = false) => {
    setErrorBanner(null);
    const res = await api.revalidateProviders({
      provider,
      workspace_dir: projectDir || undefined,
      fix_gemini_oauth: fixGeminiOAuth,
    });
    setProviders(res.providers);
    await refreshCustomizations(projectDir);
  };

  const handleUnlock = async (provider: string) => {
    const res = await api.unlockProvider(provider);
    setProviders(res.providers);
  };

  // ---- Orchestrator Run actions ----
  const handleStartPlan = async (goal: string) => {
    setBusy(true);
    setErrorBanner(null);
    try {
      const created = await api.createRun({
        goal,
        project_dir: projectDir || ".",
        mode,
        cross_review: crossReview,
        dry_run: dryRun,
        provider_order: providers.map((p) => p.provider),
      });
      setSnapshot(created);
      const planned = await api.planRun(created.run.id);
      setSnapshot(planned);
      await Promise.all([refreshProviders(), refreshRuns()]);
    } catch (err) {
      setErrorBanner(err instanceof Error ? err.message : "Erro ao planejar tarefa.");
    } finally {
      setBusy(false);
    }
  };

  const handleApprove = async (note: string) => {
    if (!snapshot) return;
    setBusy(true);
    setErrorBanner(null);
    try {
      const updated = await api.approveRun(snapshot.run.id, note);
      setSnapshot(updated);
    } catch (err) {
      setErrorBanner(err instanceof Error ? err.message : "Erro ao iniciar execução.");
    } finally {
      setBusy(false);
    }
  };

  const handleAdjust = async (feedback: string) => {
    if (!snapshot) return;
    setBusy(true);
    setErrorBanner(null);
    try {
      const updated = await api.adjustPlan(snapshot.run.id, feedback);
      setSnapshot(updated);
    } catch (err) {
      setErrorBanner(err instanceof Error ? err.message : "Erro ao ajustar plano.");
    } finally {
      setBusy(false);
    }
  };

  const handleResumeFlaw = async (note: string, action: "continue" | "replan") => {
    if (!snapshot) return;
    setBusy(true);
    setErrorBanner(null);
    try {
      const updated = await api.resumeFlaw(snapshot.run.id, note, action);
      setSnapshot(updated);
    } catch (err) {
      setErrorBanner(err instanceof Error ? err.message : "Erro ao retomar após objeção.");
    } finally {
      setBusy(false);
    }
  };

  const handlePause = async () => {
    if (!snapshot) return;
    const updated = await api.pauseRun(snapshot.run.id);
    setSnapshot(updated);
  };

  const handleFailover = async () => {
    if (!snapshot) return;
    const updated = await api.forceFailover(snapshot.run.id);
    setSnapshot(updated);
    setFailoverPulseKey((k) => k + 1);
    await refreshProviders();
  };

  const handleRefreshDiff = async () => {
    if (!snapshot) return;
    const diff = await api.getDiff(snapshot.run.id);
    setDiffSummary(diff);
  };

  const handleSelectRun = async (runId: string) => {
    const snap = await api.getRun(runId);
    setSnapshot(snap);
    setActiveView("orchestrator");
  };

  // ---- Direct Chat & Branch actions ----
  const handleNewChat = async (kind: "normal" | "project_branch", branchName?: string) => {
    setErrorBanner(null);
    const defaultProv = providers[0]?.provider ?? "gemini";
    const created = await api.createChat({
      kind,
      project_dir: kind === "project_branch" ? projectDir : "",
      branch_name: kind === "project_branch" ? branchName || branchInfo?.current_branch || "main" : "",
      provider: defaultProv,
      dry_run: dryRun,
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
    if (activeChat?.thread.id === threadId) {
      setActiveChat(null);
      setActiveView("orchestrator");
    }
    await refreshChats();
  };

  const handleTogglePinChat = async (thread: ChatThread) => {
    await api.updateChat(thread.id, { pinned: !thread.pinned });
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
      });
      setActiveChat(updated);
      await refreshChats();
    } catch (err) {
      setErrorBanner(err instanceof Error ? err.message : "Erro ao enviar mensagem.");
    } finally {
      setBusy(false);
    }
  };

  const handleUpdateChat = async (patch: {
    provider?: string;
    model?: string;
    effort?: string;
    branch_name?: string;
    dry_run?: boolean;
  }) => {
    if (!activeChat) return;
    const updated = await api.updateChat(activeChat.thread.id, patch);
    setActiveChat(updated);
    await refreshChats();
  };

  const handlePromoteChat = async () => {
    if (!activeChat) return;
    setBusy(true);
    setErrorBanner(null);
    try {
      const runSnap = await api.promoteChat(activeChat.thread.id, {
        mode,
        cross_review: crossReview,
        dry_run: activeChat.thread.dry_run,
      });
      setSnapshot(runSnap);
      setActiveView("orchestrator");
      await Promise.all([refreshRuns(), refreshProviders()]);
    } catch (err) {
      setErrorBanner(err instanceof Error ? err.message : "Erro ao promover conversa para Run.");
    } finally {
      setBusy(false);
    }
  };

  const handleSwitchBranch = async (branchName: string, createNew = false) => {
    if (!projectDir) return;
    setErrorBanner(null);
    try {
      const res = await api.switchBranch({
        project_dir: projectDir,
        branch_name: branchName,
        create_new: createNew,
      });
      setBranchInfo(res);
    } catch (err) {
      setErrorBanner(err instanceof Error ? err.message : "Erro ao alternar branch.");
    }
  };

  const runStatus = snapshot?.run.status ?? "idle";

  return (
    <div className="relative flex h-screen w-screen overflow-hidden bg-abyss text-slate-100">
      <WaveCanvas status={runStatus} failoverPulseKey={failoverPulseKey} />

      <Sidebar
        collapsed={sidebarCollapsed}
        activeView={activeView}
        activeChatId={activeChat?.thread.id ?? null}
        activeRunId={snapshot?.run.id ?? null}
        threads={threads}
        runs={runsList}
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
        onSelectRun={handleSelectRun}
        onSwitchBranch={handleSwitchBranch}
      />

      {/* Right Main Area */}
      <div className="relative z-10 flex flex-1 flex-col overflow-hidden">
        {errorBanner && (
          <div className="relative z-30 mx-6 mt-4">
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

        {activeView === "orchestrator" && (
          <div className="flex flex-1 flex-col overflow-y-auto">
            <TideRail
              providers={providers}
              sseConnected={sseConnected}
              runStatus={runStatus}
              mode={mode}
              crossReview={crossReview}
              dryRun={dryRun}
              projectDir={projectDir}
              onModeChange={setMode}
              onCrossReviewChange={setCrossReview}
              onDryRunChange={setDryRun}
              onProjectDirChange={setProjectDir}
              onReorder={handleReorder}
              onRevalidate={handleRevalidate}
              onUnlock={handleUnlock}
            />

            <main className="mx-auto grid w-full max-w-[1440px] flex-1 grid-cols-1 gap-6 px-6 py-6 lg:grid-cols-12">
              <div className="lg:col-span-5">
                <CheckpointFlow
                  run={snapshot?.run ?? null}
                  checkpoints={snapshot?.checkpoints ?? []}
                />
              </div>
              <div className="lg:col-span-7">
                <CritiqueDrawer
                  run={snapshot?.run ?? null}
                  critiques={snapshot?.critiques ?? []}
                  decisions={snapshot?.decisions ?? []}
                  events={snapshot?.events ?? []}
                  diffSummary={diffSummary}
                  busy={busy}
                  onApprove={handleApprove}
                  onAdjust={handleAdjust}
                  onResumeFlaw={handleResumeFlaw}
                  onRefreshDiff={handleRefreshDiff}
                />
              </div>
            </main>

            <CommandBar
              run={snapshot?.run ?? null}
              busy={busy}
              onStartPlan={handleStartPlan}
              onPause={handlePause}
              onFailover={handleFailover}
            />
          </div>
        )}

        {activeView === "chat" && activeChat && (
          <ChatWorkspace
            snapshot={activeChat}
            providers={providers}
            branchInfo={branchInfo}
            orchestratorMode={mode}
            busy={busy}
            onSendMessage={handleSendChatMessage}
            onUpdateThread={handleUpdateChat}
            onPromoteToRun={handlePromoteChat}
          />
        )}

        {activeView === "customizations" && (
          <CustomizationsView
            overview={customizations}
            projectDir={projectDir}
            onRefresh={() => refreshCustomizations(projectDir)}
            onPropagateAll={() => handleRevalidate(undefined, false)}
          />
        )}
      </div>
    </div>
  );
}
