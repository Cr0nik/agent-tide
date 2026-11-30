import { useCallback, useEffect, useRef, useState } from "react";
import { api, subscribeTideEvents } from "./api";
import { CheckpointFlow } from "./components/CheckpointFlow";
import { CommandBar } from "./components/CommandBar";
import { CritiqueDrawer } from "./components/CritiqueDrawer";
import { TideRail } from "./components/TideRail";
import { WaveCanvas } from "./components/WaveCanvas";
import type { GitDiffSummary, ProviderInfo, RunSnapshot, TideEvent } from "./types";

export default function App() {
  const [providers, setProviders] = useState<ProviderInfo[]>([]);
  const [sseConnected, setSseConnected] = useState(false);
  const [mode, setMode] = useState<"eco" | "standard">("eco");
  const [crossReview, setCrossReview] = useState(true);
  const [dryRun, setDryRun] = useState(true);
  const [projectDir, setProjectDir] = useState("");
  const [snapshot, setSnapshot] = useState<RunSnapshot | null>(null);
  const [diffSummary, setDiffSummary] = useState<GitDiffSummary | null>(null);
  const [busy, setBusy] = useState(false);
  const [errorBanner, setErrorBanner] = useState<string | null>(null);
  const [failoverPulseKey, setFailoverPulseKey] = useState(0);

  const activeRunIdRef = useRef<string | null>(null);
  activeRunIdRef.current = snapshot?.run.id ?? null;

  const loadInitial = useCallback(async () => {
    try {
      const [health, prov] = await Promise.all([api.health(), api.getProviders(false)]);
      setProjectDir((prev) => prev || health.default_project_dir);
      setProviders(prov.providers);

      const { runs } = await api.listRuns();
      if (runs.length > 0 && !activeRunIdRef.current) {
        const latest = await api.getRun(runs[0].id);
        setSnapshot(latest);
      }
    } catch (err) {
      setErrorBanner(
        err instanceof Error ? err.message : "Falha ao conectar ao backend na porta 8420."
      );
    }
  }, []);

  const refreshRun = useCallback(async (runId: string) => {
    try {
      const fresh = await api.getRun(runId);
      setSnapshot(fresh);
    } catch {
      // transient refresh ignore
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
          evt.event_type === "run.completed" ||
          evt.event_type === "run.approved"
        ) {
          void refreshProviders();
        }
        const targetId = evt.run_id || activeRunIdRef.current;
        if (targetId && (!activeRunIdRef.current || targetId === activeRunIdRef.current)) {
          void refreshRun(targetId);
        }
      },
      (connected) => setSseConnected(connected)
    );
    return unsub;
  }, [refreshProviders, refreshRun]);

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
  };

  const handleUnlock = async (provider: string) => {
    const res = await api.unlockProvider(provider);
    setProviders(res.providers);
  };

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
      await refreshProviders();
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

  const runStatus = snapshot?.run.status ?? "idle";

  return (
    <div className="relative flex min-h-screen flex-col bg-abyss text-slate-100">
      <WaveCanvas status={runStatus} failoverPulseKey={failoverPulseKey} />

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

      {errorBanner && (
        <div className="relative z-20 mx-auto mt-4 w-full max-w-[1440px] px-6">
          <div className="rounded-xl border border-tide-amber/35 bg-tide-amber/10 px-4 py-3 text-xs text-tide-amber flex items-center justify-between">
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

      {/* Main 2-column Calm Workspace */}
      <main className="relative z-10 mx-auto grid w-full max-w-[1440px] flex-1 grid-cols-1 gap-6 px-6 py-6 lg:grid-cols-12">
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
  );
}
