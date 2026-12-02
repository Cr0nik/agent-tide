import type {
  AppUserSettings,
  BranchInfo,
  ChatAttachment,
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
  Run,
  RunSnapshot,
  TideEvent,
} from "./types";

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
    req<{
      ok: boolean;
      wal_mode: string;
      default_project_dir: string;
      default_branch: string;
    }>("/health"),

  getProviders: (refresh = false) =>
    req<{ order: string[]; providers: ProviderInfo[] }>(
      `/providers?refresh=${refresh ? "true" : "false"}`
    ),

  refreshUsage: (provider?: string) =>
    req<{ order: string[]; providers: ProviderInfo[] }>(
      provider
        ? `/usage/refresh?provider=${encodeURIComponent(provider)}`
        : "/usage/refresh",
      { method: "POST" }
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
    install_missing?: boolean;
  }) =>
    req<{ providers: ProviderInfo[]; rules: unknown; skills?: unknown; stack: unknown; tools?: unknown }>(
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

  getOrchestratorSettings: () =>
    req<OrchestratorSettings>("/settings/orchestrator"),

  updateOrchestratorSettings: (payload: Partial<OrchestratorSettings>) =>
    req<OrchestratorSettings>("/settings/orchestrator", {
      method: "PUT",
      body: JSON.stringify(payload),
    }),

  // ---- Orchestrated Runs ----
  listRuns: () => req<{ runs: Run[] }>("/runs"),

  createRun: (payload: {
    goal: string;
    project_dir: string;
    mode: ExecutionMode;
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

  resumeRun: (runId: string, userNote = "") =>
    req<RunSnapshot>(`/runs/${runId}/resume`, {
      method: "POST",
      body: JSON.stringify({ user_note: userNote }),
    }),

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

  // ---- Direct Chats & Project-by-Branch ----
  listChats: () => req<{ threads: ChatThread[] }>("/chats"),

  createChat: (payload: {
    title?: string;
    kind: "normal" | "project_branch";
    project_dir?: string;
    branch_name?: string;
    worktree_path?: string;
    provider?: string;
    model?: string;
    effort?: string;
    dry_run?: boolean;
    plan_mode?: boolean;
    orchestrator_enabled?: boolean;
    permission_mode?: ChatPermissionMode;
    web_search_enabled?: boolean;
    browser_enabled?: boolean;
  }) =>
    req<ChatSnapshot>("/chats", {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  getChat: (threadId: string) => req<ChatSnapshot>(`/chats/${threadId}`),

  updateChat: (
    threadId: string,
    payload: {
      title?: string;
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
      orchestrator_mode?: ExecutionMode | "";
      permission_mode?: ChatPermissionMode;
      web_search_enabled?: boolean;
      browser_enabled?: boolean;
      pinned?: boolean;
      color?: string;
      sort_order?: number;
    }
  ) =>
    req<ChatSnapshot>(`/chats/${threadId}`, {
      method: "PATCH",
      body: JSON.stringify(payload),
    }),

  reorderChats: (threadIds: string[]) =>
    req<{ threads: ChatThread[] }>("/chats/reorder", {
      method: "POST",
      body: JSON.stringify({ thread_ids: threadIds }),
    }),

  deleteChat: (threadId: string) =>
    req<{ ok: boolean }>(`/chats/${threadId}`, { method: "DELETE" }),

  uploadChatAttachments: async (
    threadId: string,
    files: File[]
  ): Promise<{ attachments: ChatAttachment[] }> => {
    const form = new FormData();
    for (const f of files) {
      form.append("files", f, f.name);
    }
    const res = await fetch(`${API_BASE}/chats/${threadId}/attachments`, {
      method: "POST",
      body: form,
    });
    if (!res.ok) {
      const text = await res.text();
      throw new Error(text || `HTTP ${res.status}`);
    }
    return res.json() as Promise<{ attachments: ChatAttachment[] }>;
  },

  deleteChatAttachment: (threadId: string, attachmentId: string) =>
    req<{ ok: boolean }>(`/chats/${threadId}/attachments/${attachmentId}`, {
      method: "DELETE",
    }),

  sendChatMessage: (
    threadId: string,
    payload: {
      content: string;
      attachment_ids?: string[];
      preparation_ms?: number;
      provider?: string;
      model?: string;
      effort?: string;
      dry_run?: boolean;
      plan_mode?: boolean;
      orchestrator_enabled?: boolean;
      permission_mode?: ChatPermissionMode;
      web_search_enabled?: boolean;
      browser_enabled?: boolean;
    }
  ) =>
    req<ChatSnapshot>(`/chats/${threadId}/messages`, {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  reviewChatPlan: (threadId: string, messageId: string, action: PlanReviewAction, content?: string) =>
    req<ChatSnapshot>(`/chats/${threadId}/messages/${messageId}/review`, {
      method: "POST", body: JSON.stringify({ action, content }),
    }),

  retryChatMessage: (threadId: string, messageId: string) =>
    req<ChatSnapshot>(`/chats/${threadId}/messages/${messageId}/retry`, { method: "POST" }),

  editChatMessage: (threadId: string, messageId: string, content: string) =>
    req<ChatSnapshot>(`/chats/${threadId}/messages/${messageId}`, {
      method: "PATCH", body: JSON.stringify({ content }),
    }),

  stopChat: (threadId: string) =>
    req<ChatSnapshot>(`/chats/${threadId}/stop`, { method: "POST" }),

  promoteChat: (
    threadId: string,
    payload: { mode?: ExecutionMode; cross_review: boolean; dry_run: boolean }
  ) =>
    req<RunSnapshot>(`/chats/${threadId}/promote`, {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  // ---- Projects, Branches & Worktrees ----
  listProjects: () =>
    req<{ projects: ProjectItem[]; discovered: Array<{ name: string; path: string }> }>(
      "/projects"
    ),

  addProject: (path: string, name?: string) =>
    req<{ project: ProjectItem; projects: ProjectItem[] }>("/projects", {
      method: "POST",
      body: JSON.stringify({ path, name }),
    }),

  deleteProject: (projectId: string) =>
    req<{ ok: boolean; projects: ProjectItem[] }>(`/projects/${projectId}`, {
      method: "DELETE",
    }),

  getBranches: (projectDir: string) =>
    req<BranchInfo>(`/projects/branches?project_dir=${encodeURIComponent(projectDir)}`),

  switchBranch: (payload: {
    project_dir: string;
    branch_name: string;
    create_new?: boolean;
  }) =>
    req<BranchInfo & { ok: boolean }>("/projects/branches/switch", {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  createWorktree: (payload: { project_dir: string; branch_name: string }) =>
    req<BranchInfo & { ok: boolean; worktree_path: string; branch_name: string }>(
      "/projects/worktree",
      {
        method: "POST",
        body: JSON.stringify(payload),
      }
    ),

  getCustomizations: (projectDir?: string) =>
    req<CustomizationsOverview>(
      projectDir
        ? `/customizations/overview?project_dir=${encodeURIComponent(projectDir)}`
        : "/customizations/overview"
    ),

  getSkillDetail: (path: string, projectDir?: string) =>
    req<{ name: string; description: string; path: string; content: string }>(
      `/customizations/skill?path=${encodeURIComponent(path)}${
        projectDir ? `&project_dir=${encodeURIComponent(projectDir)}` : ""
      }`
    ),

  // ---- Persistent Local User Profile & App Settings ----
  getAppSettings: () => req<AppUserSettings>("/settings/app"),

  updateAppSettings: (patch: Partial<AppUserSettings>) =>
    req<AppUserSettings>("/settings/app", {
      method: "PUT",
      body: JSON.stringify(patch),
    }),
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
    "run.resumed",
    "run.progress",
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
    "chat.created",
    "chat.updated",
    "chat.progress",
    "chat.stopped",
    "chat.message_created",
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
        // ignore keepalive
      }
    });
  }

  return () => {
    es.close();
    onConnectionChange(false);
  };
}
