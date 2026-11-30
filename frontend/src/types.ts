export type ProviderStatus =
  | "ready"
  | "active"
  | "cooldown"
  | "needs_login"
  | "not_installed"
  | "disabled";

export type EconomyItemStatus = "active" | "pending" | "unsupported_native";

export interface EconomyChecklist {
  rules: EconomyItemStatus;
  handoff_mcp: EconomyItemStatus;
  context_mode: EconomyItemStatus;
  codegraph: EconomyItemStatus;
  rtk: EconomyItemStatus;
}

export interface ProviderInfo {
  provider: string;
  display_name: string;
  subscription_label: string;
  installed: boolean;
  authenticated: boolean;
  status: ProviderStatus;
  reason: string;
  executable: string | null;
  install_command: string;
  login_command: string;
  login_notes: string;
  economy: EconomyChecklist;
  models: {
    planner: string;
    executor_standard: string;
    executor_eco: string;
    escalation: string;
  };
  cooldown_until: string | null;
  remaining_seconds: number;
  cooldown_reason: string;
}

export type RunStatus =
  | "idle"
  | "planning"
  | "critique_gate"
  | "cross_review"
  | "awaiting_approval"
  | "executing"
  | "paused_flaw"
  | "failover"
  | "paused"
  | "completed"
  | "failed";

export interface Run {
  id: string;
  title: string;
  goal: string;
  project_dir: string;
  mode: "eco" | "standard";
  cross_review: boolean;
  dry_run: boolean;
  provider_order: string[];
  active_provider: string | null;
  status: RunStatus;
  plan_markdown: string;
  plan_summary: string;
  last_error: string;
  created_at: string;
  updated_at: string;
}

export interface Checkpoint {
  id: string;
  run_id: string;
  seq: number;
  title: string;
  description: string;
  acceptance_criteria: string;
  status:
    | "pending"
    | "running"
    | "completed"
    | "failed"
    | "escalated"
    | "paused_flaw"
    | "stashed";
  provider: string | null;
  model_tier: string;
  model_name: string;
  attempts: number;
  same_error_count: number;
  last_error: string;
  summary: string;
  files_changed: string[];
  commit_sha: string;
  stash_ref: string;
}

export interface Decision {
  id: string;
  run_id: string;
  provider: string;
  topic: string;
  rationale: string;
  created_at: string;
}

export interface Critique {
  id: string;
  run_id: string;
  checkpoint_id: string | null;
  source_stage: string;
  provider: string;
  kind: "risk" | "tradeoff" | "unverified" | "objection" | "premise_flaw";
  content: string;
  status: "open" | "verified" | "resolved" | "dismissed";
  created_at: string;
}

export interface TideEvent {
  id: number;
  run_id: string | null;
  event_type: string;
  provider: string;
  checkpoint_id: string;
  payload: Record<string, unknown>;
  created_at: string;
}

export interface RunSnapshot {
  run: Run;
  checkpoints: Checkpoint[];
  decisions: Decision[];
  critiques: Critique[];
  events: TideEvent[];
}

export interface GitDiffSummary {
  is_git_repo: boolean;
  status: string;
  stat: string;
  diff: string;
  truncated?: boolean;
  stashes: string[];
}
