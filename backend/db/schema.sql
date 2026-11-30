-- Agent Tide SQLite Schema (WAL Mode)
PRAGMA journal_mode = WAL;
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS runs (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    goal TEXT NOT NULL,
    project_dir TEXT NOT NULL,
    chat_thread_id TEXT NOT NULL DEFAULT '',
    mode TEXT NOT NULL DEFAULT 'eco',            -- eco | standard
    cross_review INTEGER NOT NULL DEFAULT 1,     -- 0 | 1
    dry_run INTEGER NOT NULL DEFAULT 0,          -- 0 | 1
    provider_order TEXT NOT NULL DEFAULT '["gemini","claude","codex"]',
    active_provider TEXT,
    status TEXT NOT NULL DEFAULT 'idle',         -- idle | planning | critique_gate | cross_review | awaiting_approval | executing | paused_flaw | failover | paused | completed | failed
    plan_markdown TEXT DEFAULT '',
    plan_summary TEXT DEFAULT '',
    last_error TEXT DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS checkpoints (
    id TEXT PRIMARY KEY,
    run_id TEXT NOT NULL,
    seq INTEGER NOT NULL,
    title TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    acceptance_criteria TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'pending',      -- pending | running | completed | failed | escalated | paused_flaw | stashed
    provider TEXT,
    model_tier TEXT DEFAULT 'executor_eco',      -- planner | executor_eco | executor_standard | escalation
    model_name TEXT DEFAULT '',
    attempts INTEGER NOT NULL DEFAULT 0,
    same_error_count INTEGER NOT NULL DEFAULT 0,
    last_error TEXT DEFAULT '',
    last_error_hash TEXT DEFAULT '',
    summary TEXT DEFAULT '',
    files_changed TEXT NOT NULL DEFAULT '[]',
    commit_sha TEXT DEFAULT '',
    stash_ref TEXT DEFAULT '',
    started_at TEXT,
    completed_at TEXT,
    updated_at TEXT NOT NULL,
    FOREIGN KEY (run_id) REFERENCES runs(id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_checkpoints_run_seq ON checkpoints(run_id, seq);

CREATE TABLE IF NOT EXISTS decisions (
    id TEXT PRIMARY KEY,
    run_id TEXT NOT NULL,
    provider TEXT NOT NULL,
    topic TEXT NOT NULL,
    rationale TEXT NOT NULL,
    created_at TEXT NOT NULL,
    FOREIGN KEY (run_id) REFERENCES runs(id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_decisions_run ON decisions(run_id, created_at);

CREATE TABLE IF NOT EXISTS critiques (
    id TEXT PRIMARY KEY,
    run_id TEXT NOT NULL,
    checkpoint_id TEXT,
    source_stage TEXT NOT NULL,                  -- planner | cross_review | executor_flaw
    provider TEXT NOT NULL,
    kind TEXT NOT NULL,                          -- risk | tradeoff | unverified | objection | premise_flaw
    content TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'open',         -- open | verified | resolved | dismissed
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    FOREIGN KEY (run_id) REFERENCES runs(id) ON DELETE CASCADE,
    FOREIGN KEY (checkpoint_id) REFERENCES checkpoints(id) ON DELETE SET NULL
);

CREATE INDEX IF NOT EXISTS idx_critiques_run_kind ON critiques(run_id, kind, status);

CREATE TABLE IF NOT EXISTS provider_cooldowns (
    provider TEXT PRIMARY KEY,
    status TEXT NOT NULL DEFAULT 'ready',        -- ready | active | cooldown | needs_login | not_installed | disabled
    cooldown_until TEXT,
    reason TEXT DEFAULT '',
    last_checked_at TEXT,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id TEXT,
    event_type TEXT NOT NULL,
    provider TEXT DEFAULT '',
    checkpoint_id TEXT DEFAULT '',
    payload TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_events_run_id ON events(run_id, id);

CREATE TABLE IF NOT EXISTS projects (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    path TEXT NOT NULL UNIQUE,
    created_at TEXT NOT NULL,
    last_opened_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS chat_threads (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    kind TEXT NOT NULL DEFAULT 'normal',          -- normal | project_branch
    project_dir TEXT NOT NULL DEFAULT '',
    branch_name TEXT NOT NULL DEFAULT '',
    worktree_path TEXT NOT NULL DEFAULT '',
    provider TEXT NOT NULL DEFAULT 'gemini',
    model TEXT NOT NULL DEFAULT '',
    effort TEXT NOT NULL DEFAULT '',
    service_tier TEXT NOT NULL DEFAULT '',
    dry_run INTEGER NOT NULL DEFAULT 1,
    plan_mode INTEGER NOT NULL DEFAULT 0,
    orchestrator_enabled INTEGER NOT NULL DEFAULT 0,
    orchestrator_mode TEXT NOT NULL DEFAULT '',
    permission_mode TEXT NOT NULL DEFAULT 'turbo',
    web_search_enabled INTEGER NOT NULL DEFAULT 1,
    browser_enabled INTEGER NOT NULL DEFAULT 1,
    cli_session_id TEXT DEFAULT '',
    linked_run_id TEXT DEFAULT '',
    pinned INTEGER NOT NULL DEFAULT 0,
    color TEXT NOT NULL DEFAULT '',
    sort_order INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_chat_threads_updated ON chat_threads(pinned DESC, sort_order ASC, updated_at DESC);

CREATE TABLE IF NOT EXISTS chat_messages (
    id TEXT PRIMARY KEY,
    thread_id TEXT NOT NULL,
    role TEXT NOT NULL,                           -- user | assistant | system
    content TEXT NOT NULL,
    provider TEXT NOT NULL DEFAULT '',
    model TEXT NOT NULL DEFAULT '',
    effort TEXT NOT NULL DEFAULT '',
    metadata TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL,
    FOREIGN KEY (thread_id) REFERENCES chat_threads(id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_chat_messages_thread ON chat_messages(thread_id, created_at ASC);

CREATE TABLE IF NOT EXISTS chat_attachments (
    id TEXT PRIMARY KEY,
    thread_id TEXT NOT NULL,
    message_id TEXT NOT NULL DEFAULT '',
    original_name TEXT NOT NULL,
    stored_path TEXT NOT NULL,
    mime_type TEXT NOT NULL DEFAULT 'application/octet-stream',
    size_bytes INTEGER NOT NULL DEFAULT 0,
    is_image INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    FOREIGN KEY (thread_id) REFERENCES chat_threads(id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_chat_attachments_thread ON chat_attachments(thread_id, created_at ASC);

CREATE TABLE IF NOT EXISTS app_settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
