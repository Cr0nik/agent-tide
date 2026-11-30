import type { GitDiffSummary, ProviderInfo, Run, RunSnapshot, TideEvent } from "./types";

const API_BASE = "/api";

async function req<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(`${API_BASE}${path}`, {
    headers: { "Content-Type": "application/json", ...(init?.headers ?? {}) },
    ...init,
  });
  if (!res.ok) {
    const text = await res.text();
    throw new Error(text || `HTTP ${res.status}`);
  }
  return res.json() as Promise<T>;
}

export const api = {
  health: () =>
    req<{ ok: boolean; wal_mode: string; default_project_dir: string }>("/health"),

  getProviders: (refresh = false) =>
    req<{ order: string[]; providers: ProviderInfo[] }>(
      `/providers?refresh=${refresh ? "true" : "false"}`
    ),

  setProviderOrder: (order: string[]) =>
    req<{ order: string[]; providers: ProviderInfo[] }>("/providers/order", {
      method: "PUT",
      body: JSON.stringify({ order }),
    }),

  revalidateProviders: (payload: {
    provider?: string;
    workspace_dir?: string;
    fix_gemini_oauth?: boolean;
  }) =>
    req<{ providers: ProviderInfo[]; rules: unknown; stack: unknown }>(
      "/providers/revalidate",
      {
        method: "POST",
        body: JSON.stringify(payload),
      }
    ),

  unlockProvider: (provider: string) =>
    req<{ providers: ProviderInfo[] }>(`/providers/${provider}/unlock`, {
      method: "POST",
    }),

  listRuns: () => req<{ runs: Run[] }>("/runs"),

  createRun: (payload: {
    goal: string;
    project_dir: string;
    mode: "eco" | "standard";
    cross_review: boolean;
    dry_run: boolean;
    provider_order: string[];
  }) =>
    req<RunSnapshot>("/runs", {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  getRun: (runId: string) => req<RunSnapshot>(`/runs/${runId}`),

  planRun: (runId: string) =>
    req<RunSnapshot>(`/runs/${runId}/plan`, { method: "POST" }),

  adjustPlan: (runId: string, feedback: string) =>
    req<RunSnapshot>(`/runs/${runId}/adjust`, {
      method: "POST",
      body: JSON.stringify({ feedback }),
    }),

  approveRun: (runId: string, adjustmentNote = "") =>
    req<RunSnapshot>(`/runs/${runId}/approve`, {
      method: "POST",
      body: JSON.stringify({ adjustment_note: adjustmentNote }),
    }),

  pauseRun: (runId: string) =>
    req<RunSnapshot>(`/runs/${runId}/pause`, { method: "POST" }),

  resumeFlaw: (
    runId: string,
    resolutionNote: string,
    action: "continue" | "replan" = "continue"
  ) =>
    req<RunSnapshot>(`/runs/${runId}/resume-flaw`, {
      method: "POST",
      body: JSON.stringify({ resolution_note: resolutionNote, action }),
    }),

  forceFailover: (runId: string) =>
    req<RunSnapshot>(`/runs/${runId}/failover`, { method: "POST" }),

  getDiff: (runId: string) => req<GitDiffSummary>(`/runs/${runId}/diff`),
};

export function subscribeTideEvents(
  onEvent: (evt: TideEvent) => void,
  onConnectionChange: (connected: boolean) => void
): () => void {
  const es = new EventSource(`${API_BASE}/events/stream`);

  es.onopen = () => onConnectionChange(true);
  es.onerror = () => onConnectionChange(false);

  const eventTypes = [
    "connected",
    "providers.reordered",
    "providers.revalidated",
    "provider.unlocked",
    "run.created",
    "run.planning_started",
    "critique_gate.passed",
    "critique_gate.rejected",
    "cross_review.started",
    "cross_review.completed",
    "cross_review.skipped",
    "run.awaiting_approval",
    "run.approved",
    "run.paused",
    "run.paused_flaw",
    "run.premise_flaw_flagged",
    "run.flaw_resolved",
    "run.completed",
    "run.failed",
    "checkpoint.started",
    "checkpoint.saved",
    "checkpoint.completed",
    "checkpoint.failed",
    "checkpoint.escalated",
    "checkpoint.log",
    "decision.logged",
    "tide.failover",
    "tide.failover_exhausted",
  ];

  for (const type of eventTypes) {
    es.addEventListener(type, (msg) => {
      if (type === "connected") {
        onConnectionChange(true);
        return;
      }
      try {
        const parsed = JSON.parse((msg as MessageEvent).data) as TideEvent;
        onEvent(parsed);
      } catch {
        // ignore keepalive / non-json
      }
    });
  }

  return () => {
    es.close();
    onConnectionChange(false);
  };
}
