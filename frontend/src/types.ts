export type ProviderStatus =
  | "ready"
  | "active"
  | "cooldown"
  | "needs_login"
  | "not_installed"
  | "disabled";

export type EconomyItemStatus = "active" | "pending" | "unsupported_native";

export type ExecutionMode = "eco" | "standard" | "power";

export interface EconomyChecklist {
  rules: EconomyItemStatus;
  skills: EconomyItemStatus;
  handoff_mcp: EconomyItemStatus;
  browser_mcp: EconomyItemStatus;
  context_mode: EconomyItemStatus;
  codegraph: EconomyItemStatus;
  rtk: EconomyItemStatus;
}

export interface ModelOption {
  id: string;
  label: string;
  default_effort?: string;
  supported_efforts?: string[];
  effort_models?: Record<string, string>;
  service_tiers?: { id: string; label: string; description?: string }[];
  default_service_tier?: string | null;
}

export interface ProfileChoice {
  model: string;
  effort: string;
}

export type ProfileRole = "planner" | "executor" | "escalation";
export type ProfileSpec = Record<ProfileRole, ProfileChoice>;
export type ModelProfiles = Record<string, Partial<Record<ExecutionMode, Partial<ProfileSpec>>>>;

export type QuotaStatus =
  | "fresh"
  | "stale"
  | "unavailable"
  | "auth_required"
  | "rate_limited"
  | "error";

export type QuotaAuthStatus = "usable" | "expired_refreshable" | "unusable";

export interface QuotaPace {
  status: "ahead" | "on_pace" | "behind" | "unknown";
  reason?: string;
  time_remaining_percent?: number;
  elapsed_percent?: number;
  reserve_percent_points?: number;
  burn_multiple?: number;
  projected_exhausted_at?: string;
  projection_confidence?: "early" | "established";
  cycle_basis?: "starts_at_resets_at" | "window_seconds";
  cycle_seconds?: number;
}

export interface QuotaWindow {
  id: string;
  label: string;
  group?: "primary" | "secondary" | "model" | "credits";
  kind: "session" | "weekly" | "monthly" | "model" | "credits" | "unknown";
  percent_used?: number;
  percent_remaining?: number;
  resets_at?: string | null;
  reset_text?: string | null;
  window_seconds?: number;
  spent_usd?: number | null;
  limit_usd?: number | null;
  used_credits?: number;
  limit_credits?: number;
  remaining_credits?: number;
  credit_unit?: string;
  pace?: QuotaPace;
}

export interface EffectiveRunway {
  status: "exhausted_now" | "projected_exhaustion" | "through_reset" | "unknown";
  usable_runway_seconds?: number;
  projected_exhausted_at?: string;
  limiting_window_id?: string;
  projection_confidence?: "early" | "established";
  unmeasurable_window_ids?: string[];
}

export interface EffectivePaceSummary {
  status: "ahead" | "on_pace" | "behind" | "mixed" | "unknown";
  ahead_window_ids?: string[];
  behind_window_ids?: string[];
  on_pace_window_ids?: string[];
  unknown_window_ids?: string[];
  worst_reserve_percent_points?: number;
  worst_reserve_window_id?: string;
}

export interface BoundConflict {
  exhausted_window_ids: string[];
  live_window_ids: string[];
}

export interface EffectiveAvailability {
  scope: string;
  status: "known" | "unknown";
  effective_percent_remaining?: number;
  bounded_by: string[];
  limiting_window_ids?: string[];
  bound_conflict?: BoundConflict;
  pace?: EffectivePaceSummary;
  runway?: EffectiveRunway;
}

export interface ProviderQuotaSnapshot {
  provider: string;
  status: QuotaStatus;
  stale: boolean;
  source: string;
  auth_status?: QuotaAuthStatus | null;
  plan?: string | null;
  refreshed_at?: string | null;
  error?: string | null;
  retry_after?: string | null;
  remedy_command?: string | null;
  reused?: boolean;
  primary_percent_remaining?: number | null;
  primary_percent_used?: number | null;
  primary_limiting_window_id?: string | null;
  primary_resets_at?: string | null;
  primary_runway?: EffectiveRunway | null;
  primary_pace?: EffectivePaceSummary | null;
  windows: QuotaWindow[];
  effective_availability?: EffectiveAvailability[];
  credits?: {
    remaining?: number | null;
    unlimited?: boolean | null;
    unit?: string;
  } | null;
  sources_tried?: string[];
}

export interface ProviderUsage {
  official_quota_verified: boolean;
  quota?: ProviderQuotaSnapshot;
}

export interface OrchestratorSettings {
  mode: ExecutionMode;
  cross_review: boolean;
  dry_run: boolean;
  default_project_dir: string;
  provider_order: string[];
  model_profiles: ModelProfiles;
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
    executor_power?: string;
    executor_standard: string;
    executor_eco: string;
    escalation: string;
  };
  efforts?: Record<string, string>;
  profiles?: Record<ExecutionMode, ProfileSpec>;
  available_models?: ModelOption[];
  supported_efforts?: string[];
  cooldown_until: string | null;
  remaining_seconds: number;
  cooldown_reason: string;
  usage?: ProviderUsage;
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
  mode: ExecutionMode;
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

// ---- Projects, Direct Chats, Branches & Customizations ----
export interface ProjectItem {
  id: string;
  name: string;
  path: string;
  created_at?: string;
  last_opened_at?: string;
}

export interface ChatAttachment {
  id: string;
  thread_id: string;
  original_name: string;
  mime_type: string;
  size_bytes: number;
  is_image: boolean;
  url: string;
  created_at?: string;
}

export type ChatPermissionMode = "review" | "default" | "auto" | "turbo";

export interface ChatThread {
  id: string;
  title: string;
  kind: "normal" | "project_branch";
  project_dir: string;
  branch_name: string;
  worktree_path: string;
  provider: string;
  model: string;
  effort: string;
  service_tier?: string;
  dry_run: boolean;
  plan_mode: boolean;
  orchestrator_enabled: boolean;
  orchestrator_mode?: ExecutionMode | "";
  permission_mode?: ChatPermissionMode;
  web_search_enabled?: boolean;
  browser_enabled?: boolean;
  linked_run_id: string;
  pinned: boolean;
  color?: string;
  sort_order?: number;
  message_count?: number;
  created_at: string;
  updated_at: string;
}

export type PlanReviewAction = "approve" | "save" | "reject";

export interface ChatMessage {
  id: string;
  thread_id: string;
  role: "user" | "assistant" | "system";
  content: string;
  provider: string;
  model: string;
  effort: string;
  metadata: Record<string, unknown>;
  created_at: string;
}

export interface ChatSnapshot {
  thread: ChatThread;
  messages: ChatMessage[];
  linked_run?: RunSnapshot | null;
}

export interface BranchInfo {
  is_git_repo: boolean;
  project_name: string;
  project_dir?: string;
  current_branch: string;
  branches: string[];
  dirty: boolean;
}

export interface SkillItem {
  id: string;
  name: string;
  folder: string;
  source: string;
  surfaces?: string[];
  is_economy_core?: boolean;
  description: string;
  path: string;
}

export interface McpItem {
  name: string;
  surfaces: string[];
  command: string;
  args_preview: string;
  is_economy_core: boolean;
}

export type VoiceEngineMode = "browser" | "cpu" | "gpu";
export type ChatWidthMode = "comfortable" | "wide" | "full";

export interface AppUserSettings {
  user_name: string;
  user_role: string;
  user_context: string;
  voice_engine_mode: VoiceEngineMode;
  voice_preset_id: string;
  voice_pronunciation: string;
  voice_custom_greeting: string;
  voice_cinematic_dsp: boolean;
  chat_width: ChatWidthMode;
  composer_height: number;
  default_dry_run: boolean;
  chat_default_models: Record<string, string>;
}

export interface CustomizationsOverview {
  skills: SkillItem[];
  mcps: McpItem[];
  rules_and_hooks: {
    master_rules_hash: string;
    master_rules_markdown: string;
    targets: Record<string, { path: string; synced: boolean; status: string; hash?: string }>;
    hooks: Array<{ surface: string; name: string; events: string }>;
  };
}
