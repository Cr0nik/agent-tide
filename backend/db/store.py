"""SQLite WAL state store for Agent Tide."""

from __future__ import annotations

import hashlib
import json
import shutil
import sqlite3
import uuid
from contextlib import contextmanager
from copy import deepcopy
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

from backend.paths import get_db_path

SCHEMA_PATH = Path(__file__).resolve().parent / "schema.sql"


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def normalize_error_hash(error_summary: str) -> str:
    cleaned = " ".join(error_summary.strip().lower().split())
    return hashlib.sha256(cleaned.encode("utf-8")).hexdigest()[:16]


class StateStore:
    """Thread-safe SQLite WAL persistence layer."""

    def __init__(self, db_path: Path | str | None = None) -> None:
        self.db_path = Path(db_path) if db_path else get_db_path()
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.init_db()

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(str(self.db_path), timeout=15.0, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode = WAL;")
        conn.execute("PRAGMA foreign_keys = ON;")
        conn.execute("PRAGMA busy_timeout = 5000;")
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def init_db(self) -> None:
        schema_sql = SCHEMA_PATH.read_text(encoding="utf-8")
        with self.connect() as conn:
            conn.executescript(schema_sql)
            if not any(row["name"] == "chat_thread_id" for row in conn.execute("PRAGMA table_info(runs)")):
                conn.execute("ALTER TABLE runs ADD COLUMN chat_thread_id TEXT NOT NULL DEFAULT ''")
            # Safe idempotent migration for existing DBs
            cols = {
                row["name"]
                for row in conn.execute("PRAGMA table_info(chat_threads)").fetchall()
            }
            if "orchestrator_enabled" not in cols:
                conn.execute(
                    "ALTER TABLE chat_threads ADD COLUMN orchestrator_enabled INTEGER NOT NULL DEFAULT 0"
                )
            if "orchestrator_mode" not in cols:
                conn.execute(
                    "ALTER TABLE chat_threads ADD COLUMN orchestrator_mode TEXT NOT NULL DEFAULT ''"
                )
            if "cli_session_id" not in cols:
                conn.execute(
                    "ALTER TABLE chat_threads ADD COLUMN cli_session_id TEXT DEFAULT ''"
                )
            if "plan_mode" not in cols:
                conn.execute(
                    "ALTER TABLE chat_threads ADD COLUMN plan_mode INTEGER NOT NULL DEFAULT 0"
                )
            if "worktree_path" not in cols:
                conn.execute(
                    "ALTER TABLE chat_threads ADD COLUMN worktree_path TEXT NOT NULL DEFAULT ''"
                )
            if "color" not in cols:
                conn.execute(
                    "ALTER TABLE chat_threads ADD COLUMN color TEXT NOT NULL DEFAULT ''"
                )
            if "sort_order" not in cols:
                conn.execute(
                    "ALTER TABLE chat_threads ADD COLUMN sort_order INTEGER NOT NULL DEFAULT 0"
                )
            if "web_search_enabled" not in cols:
                conn.execute(
                    "ALTER TABLE chat_threads ADD COLUMN web_search_enabled INTEGER NOT NULL DEFAULT 1"
                )
            if "browser_enabled" not in cols:
                conn.execute(
                    "ALTER TABLE chat_threads ADD COLUMN browser_enabled INTEGER NOT NULL DEFAULT 1"
                )
            if "permission_mode" not in cols:
                conn.execute(
                    "ALTER TABLE chat_threads ADD COLUMN permission_mode TEXT NOT NULL DEFAULT 'turbo'"
                )
            if "service_tier" not in cols:
                conn.execute(
                    "ALTER TABLE chat_threads ADD COLUMN service_tier TEXT NOT NULL DEFAULT ''"
                )

    def get_journal_mode(self) -> str:
        with self.connect() as conn:
            row = conn.execute("PRAGMA journal_mode;").fetchone()
            return str(row[0]).lower() if row else ""

    # ---- Runs ----
    def create_run(
        self,
        *,
        goal: str,
        project_dir: str,
        title: str | None = None,
        mode: str = "eco",
        cross_review: bool = True,
        dry_run: bool = False,
        provider_order: list[str] | None = None,
        run_id: str | None = None,
        chat_thread_id: str = "",
    ) -> dict[str, Any]:
        rid = run_id or f"run-{uuid.uuid4().hex[:10]}"
        now = utc_now()
        order = provider_order or ["gemini", "claude", "codex"]
        clean_title = (title or goal.strip().splitlines()[0][:72]).strip() or "Nova Tarefa"
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO runs (
                    id, title, goal, project_dir, chat_thread_id, mode, cross_review, dry_run,
                    provider_order, active_provider, status, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'idle', ?, ?)
                """,
                (
                    rid,
                    clean_title,
                    goal,
                    project_dir,
                    chat_thread_id,
                    mode,
                    1 if cross_review else 0,
                    1 if dry_run else 0,
                    json.dumps(order),
                    order[0] if order else None,
                    now,
                    now,
                ),
            )
        return self.get_run(rid)  # type: ignore[return-value]

    def get_run(self, run_id: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM runs WHERE id = ?", (run_id,)).fetchone()
            return self._row_to_run(row) if row else None

    def list_runs(self, limit: int = 25) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM runs ORDER BY created_at DESC LIMIT ?", (limit,)
            ).fetchall()
            return [self._row_to_run(r) for r in rows]

    def update_run(self, run_id: str, **fields: Any) -> dict[str, Any] | None:
        if not fields:
            return self.get_run(run_id)
        allowed = {
            "title",
            "goal",
            "project_dir",
            "mode",
            "cross_review",
            "dry_run",
            "provider_order",
            "active_provider",
            "status",
            "plan_markdown",
            "plan_summary",
            "last_error",
        }
        updates: list[str] = []
        values: list[Any] = []
        for k, v in fields.items():
            if k not in allowed:
                continue
            if k == "provider_order" and isinstance(v, list):
                v = json.dumps(v)
            elif k in {"cross_review", "dry_run"}:
                v = 1 if v else 0
            updates.append(f"{k} = ?")
            values.append(v)
        updates.append("updated_at = ?")
        values.append(utc_now())
        values.append(run_id)
        with self.connect() as conn:
            conn.execute(f"UPDATE runs SET {', '.join(updates)} WHERE id = ?", values)
        return self.get_run(run_id)

    @staticmethod
    def _row_to_run(row: sqlite3.Row) -> dict[str, Any]:
        d = dict(row)
        d["cross_review"] = bool(d["cross_review"])
        d["dry_run"] = bool(d["dry_run"])
        try:
            d["provider_order"] = json.loads(d["provider_order"])
        except Exception:
            d["provider_order"] = ["gemini", "claude", "codex"]
        return d

    # ---- Checkpoints ----
    def create_checkpoints(
        self, run_id: str, items: list[dict[str, Any]]
    ) -> list[dict[str, Any]]:
        now = utc_now()
        created: list[dict[str, Any]] = []
        with self.connect() as conn:
            conn.execute("DELETE FROM checkpoints WHERE run_id = ?", (run_id,))
            for idx, item in enumerate(items, start=1):
                cid = item.get("id") or f"cp-{uuid.uuid4().hex[:8]}"
                conn.execute(
                    """
                    INSERT INTO checkpoints (
                        id, run_id, seq, title, description, acceptance_criteria,
                        status, model_tier, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, 'pending', ?, ?)
                    """,
                    (
                        cid,
                        run_id,
                        item.get("seq", idx),
                        item["title"],
                        item.get("description", ""),
                        item.get("acceptance_criteria", ""),
                        item.get("model_tier", "executor_eco"),
                        now,
                    ),
                )
                created.append(cid)
        return self.list_checkpoints(run_id)

    def get_checkpoint(self, checkpoint_id: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM checkpoints WHERE id = ?", (checkpoint_id,)
            ).fetchone()
            return self._row_to_checkpoint(row) if row else None

    def list_checkpoints(self, run_id: str) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM checkpoints WHERE run_id = ? ORDER BY seq ASC", (run_id,)
            ).fetchall()
            return [self._row_to_checkpoint(r) for r in rows]

    def update_checkpoint(self, checkpoint_id: str, **fields: Any) -> dict[str, Any] | None:
        allowed = {
            "title",
            "description",
            "acceptance_criteria",
            "status",
            "provider",
            "model_tier",
            "model_name",
            "attempts",
            "same_error_count",
            "last_error",
            "last_error_hash",
            "summary",
            "files_changed",
            "commit_sha",
            "stash_ref",
            "started_at",
            "completed_at",
        }
        updates: list[str] = []
        values: list[Any] = []
        for k, v in fields.items():
            if k not in allowed:
                continue
            if k == "files_changed" and isinstance(v, list):
                v = json.dumps(v)
            updates.append(f"{k} = ?")
            values.append(v)
        if not updates:
            return self.get_checkpoint(checkpoint_id)
        updates.append("updated_at = ?")
        values.append(utc_now())
        values.append(checkpoint_id)
        with self.connect() as conn:
            conn.execute(
                f"UPDATE checkpoints SET {', '.join(updates)} WHERE id = ?", values
            )
        return self.get_checkpoint(checkpoint_id)

    @staticmethod
    def _row_to_checkpoint(row: sqlite3.Row) -> dict[str, Any]:
        d = dict(row)
        try:
            d["files_changed"] = json.loads(d["files_changed"])
        except Exception:
            d["files_changed"] = []
        return d

    # ---- Decisions ----
    def add_decision(
        self, run_id: str, provider: str, topic: str, rationale: str
    ) -> dict[str, Any]:
        did = f"dec-{uuid.uuid4().hex[:8]}"
        now = utc_now()
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO decisions (id, run_id, provider, topic, rationale, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (did, run_id, provider, topic, rationale, now),
            )
            row = conn.execute("SELECT * FROM decisions WHERE id = ?", (did,)).fetchone()
        return dict(row)  # type: ignore[arg-type]

    def list_decisions(self, run_id: str) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM decisions WHERE run_id = ? ORDER BY created_at ASC",
                (run_id,),
            ).fetchall()
            return [dict(r) for r in rows]

    # ---- Critiques ----
    def add_critique(
        self,
        *,
        run_id: str,
        source_stage: str,
        provider: str,
        kind: str,
        content: str,
        checkpoint_id: str | None = None,
        status: str = "open",
    ) -> dict[str, Any]:
        cid = f"crt-{uuid.uuid4().hex[:8]}"
        now = utc_now()
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO critiques (
                    id, run_id, checkpoint_id, source_stage, provider,
                    kind, content, status, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    cid,
                    run_id,
                    checkpoint_id,
                    source_stage,
                    provider,
                    kind,
                    content,
                    status,
                    now,
                    now,
                ),
            )
            row = conn.execute("SELECT * FROM critiques WHERE id = ?", (cid,)).fetchone()
        return dict(row)  # type: ignore[arg-type]

    def clear_plan_critiques(self, run_id: str) -> None:
        with self.connect() as conn:
            conn.execute(
                "DELETE FROM critiques WHERE run_id = ? AND source_stage IN ('planner', 'cross_review')",
                (run_id,),
            )

    def list_critiques(
        self, run_id: str, *, kind: str | None = None, status: str | None = None
    ) -> list[dict[str, Any]]:
        query = "SELECT * FROM critiques WHERE run_id = ?"
        params: list[Any] = [run_id]
        if kind:
            query += " AND kind = ?"
            params.append(kind)
        if status:
            query += " AND status = ?"
            params.append(status)
        query += " ORDER BY created_at ASC"
        with self.connect() as conn:
            rows = conn.execute(query, params).fetchall()
            return [dict(r) for r in rows]

    def update_critique_status(self, critique_id: str, status: str) -> dict[str, Any] | None:
        now = utc_now()
        with self.connect() as conn:
            conn.execute(
                "UPDATE critiques SET status = ?, updated_at = ? WHERE id = ?",
                (status, now, critique_id),
            )
            row = conn.execute(
                "SELECT * FROM critiques WHERE id = ?", (critique_id,)
            ).fetchone()
        return dict(row) if row else None

    # ---- Provider Cooldowns ----
    def upsert_provider_cooldown(
        self,
        provider: str,
        *,
        status: str,
        cooldown_until: str | None = None,
        reason: str = "",
        last_checked_at: str | None = None,
    ) -> dict[str, Any]:
        now = utc_now()
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO provider_cooldowns (
                    provider, status, cooldown_until, reason, last_checked_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(provider) DO UPDATE SET
                    status = excluded.status,
                    cooldown_until = excluded.cooldown_until,
                    reason = excluded.reason,
                    last_checked_at = COALESCE(excluded.last_checked_at, provider_cooldowns.last_checked_at),
                    updated_at = excluded.updated_at
                """,
                (provider, status, cooldown_until, reason, last_checked_at or now, now),
            )
            row = conn.execute(
                "SELECT * FROM provider_cooldowns WHERE provider = ?", (provider,)
            ).fetchone()
        return dict(row)  # type: ignore[arg-type]

    def get_provider_cooldown(self, provider: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM provider_cooldowns WHERE provider = ?", (provider,)
            ).fetchone()
            return dict(row) if row else None

    def update_provider_cooldown_until(
        self, provider: str, cooldown_until: str
    ) -> dict[str, Any] | None:
        with self.connect() as conn:
            conn.execute(
                """
                UPDATE provider_cooldowns
                SET cooldown_until = ?, last_checked_at = ?
                WHERE provider = ? AND status = 'cooldown'
                """,
                (cooldown_until, utc_now(), provider),
            )
            row = conn.execute(
                "SELECT * FROM provider_cooldowns WHERE provider = ?", (provider,)
            ).fetchone()
            return dict(row) if row else None

    def list_provider_cooldowns(self) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM provider_cooldowns ORDER BY provider ASC"
            ).fetchall()
            return [dict(r) for r in rows]

    # ---- Events ----
    def append_event(
        self,
        event_type: str,
        *,
        run_id: str | None = None,
        provider: str = "",
        checkpoint_id: str = "",
        payload: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        now = utc_now()
        with self.connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO events (run_id, event_type, provider, checkpoint_id, payload, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    run_id,
                    event_type,
                    provider,
                    checkpoint_id,
                    json.dumps(payload or {}, ensure_ascii=False),
                    now,
                ),
            )
            eid = cur.lastrowid
            row = conn.execute("SELECT * FROM events WHERE id = ?", (eid,)).fetchone()
        return self._row_to_event(row)  # type: ignore[arg-type]

    def list_events(
        self, run_id: str | None = None, *, after_id: int = 0, limit: int = 100
    ) -> list[dict[str, Any]]:
        with self.connect() as conn:
            if run_id:
                rows = conn.execute(
                    "SELECT * FROM events WHERE run_id = ? AND id > ? ORDER BY id ASC LIMIT ?",
                    (run_id, after_id, limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM events WHERE id > ? ORDER BY id ASC LIMIT ?",
                    (after_id, limit),
                ).fetchall()
            return [self._row_to_event(r) for r in rows]

    @staticmethod
    def _row_to_event(row: sqlite3.Row) -> dict[str, Any]:
        d = dict(row)
        try:
            d["payload"] = json.loads(d["payload"])
        except Exception:
            d["payload"] = {}
        return d

    # ---- Full snapshot for UI ----
    def get_run_snapshot(self, run_id: str) -> dict[str, Any] | None:
        run = self.get_run(run_id)
        if not run:
            return None
        return {
            "run": run,
            "checkpoints": self.list_checkpoints(run_id),
            "decisions": self.list_decisions(run_id),
            "critiques": self.list_critiques(run_id),
            "events": self.list_events(run_id, limit=200),
        }

    # ---- Projects ----
    def add_project(self, path: str, name: str | None = None) -> dict[str, Any]:
        resolved = str(Path(path).expanduser().resolve())
        clean_name = (name or Path(resolved).name).strip() or "project"
        now = utc_now()
        pid = f"proj-{uuid.uuid4().hex[:8]}"
        with self.connect() as conn:
            existing = conn.execute(
                "SELECT * FROM projects WHERE path = ?", (resolved,)
            ).fetchone()
            if existing:
                conn.execute(
                    "UPDATE projects SET last_opened_at = ? WHERE id = ?",
                    (now, existing["id"]),
                )
                row = conn.execute(
                    "SELECT * FROM projects WHERE id = ?", (existing["id"],)
                ).fetchone()
                return dict(row)  # type: ignore[arg-type]
            conn.execute(
                """
                INSERT INTO projects (id, name, path, created_at, last_opened_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (pid, clean_name, resolved, now, now),
            )
            row = conn.execute("SELECT * FROM projects WHERE id = ?", (pid,)).fetchone()
        return dict(row)  # type: ignore[arg-type]

    def list_projects(self) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM projects ORDER BY last_opened_at DESC, name ASC"
            ).fetchall()
            return [dict(r) for r in rows]

    def delete_project(self, project_id: str) -> bool:
        with self.connect() as conn:
            cur = conn.execute("DELETE FROM projects WHERE id = ?", (project_id,))
            return cur.rowcount > 0

    # ---- Chat Threads & Messages (Normal Chats + Project-by-Branch Chats) ----
    def create_chat_thread(
        self,
        *,
        title: str | None = None,
        kind: str = "normal",
        project_dir: str = "",
        branch_name: str = "",
        worktree_path: str = "",
        provider: str = "gemini",
        model: str = "",
        effort: str = "",
        dry_run: bool = True,
        plan_mode: bool = False,
        orchestrator_enabled: bool = False,
        permission_mode: str = "turbo",
        web_search_enabled: bool = True,
        browser_enabled: bool = True,
    ) -> dict[str, Any]:
        tid = f"chat-{uuid.uuid4().hex[:10]}"
        now = utc_now()
        perm = (permission_mode or "turbo").strip().lower()
        if perm not in {"review", "default", "auto", "turbo"}:
            perm = "turbo"
        clean_title = (title or "").strip()[:80]
        with self.connect() as conn:
            min_row = conn.execute(
                "SELECT COALESCE(MIN(sort_order), 0) AS min_ord FROM chat_threads"
            ).fetchone()
            next_order = int(min_row["min_ord"]) - 10 if min_row else 0
            conn.execute(
                """
                INSERT INTO chat_threads (
                    id, title, kind, project_dir, branch_name, worktree_path,
                    provider, model, effort, dry_run, plan_mode, orchestrator_enabled,
                    permission_mode, web_search_enabled, browser_enabled,
                    cli_session_id, linked_run_id, pinned, color, sort_order, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '', '', 0, '', ?, ?, ?)
                """,
                (
                    tid,
                    clean_title,
                    kind,
                    project_dir,
                    branch_name,
                    worktree_path,
                    provider,
                    model,
                    effort,
                    1 if dry_run else 0,
                    1 if plan_mode else 0,
                    1 if orchestrator_enabled else 0,
                    perm,
                    1 if web_search_enabled else 0,
                    1 if browser_enabled else 0,
                    next_order,
                    now,
                    now,
                ),
            )
        return self.get_chat_thread(tid)  # type: ignore[return-value]

    def get_chat_thread(self, thread_id: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM chat_threads WHERE id = ?", (thread_id,)
            ).fetchone()
            return self._row_to_thread(row) if row else None

    def list_chat_threads(self, limit: int = 60) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                """
                SELECT t.*, (SELECT COUNT(*) FROM chat_messages m WHERE m.thread_id = t.id) AS message_count
                FROM chat_threads t
                ORDER BY t.pinned DESC, t.sort_order ASC, t.updated_at DESC
                LIMIT ?
                """,
                (limit,),
            ).fetchall()
            return [self._row_to_thread(r) for r in rows]

    def update_chat_thread(self, thread_id: str, **fields: Any) -> dict[str, Any] | None:
        allowed = {
            "title",
            "kind",
            "project_dir",
            "branch_name",
            "worktree_path",
            "provider",
            "model",
            "effort",
            "service_tier",
            "dry_run",
            "plan_mode",
            "orchestrator_enabled",
            "orchestrator_mode",
            "permission_mode",
            "web_search_enabled",
            "browser_enabled",
            "cli_session_id",
            "linked_run_id",
            "pinned",
            "color",
            "sort_order",
        }
        updates: list[str] = []
        values: list[Any] = []
        if fields.get("cli_session_id") is None:
            session_fields = [(key, fields[key]) for key in ("provider", "model", "project_dir", "worktree_path", "branch_name", "permission_mode") if fields.get(key) is not None]
            if session_fields:
                changed = " OR ".join(f"{key} <> ?" for key, _ in session_fields)
                updates.append(f"cli_session_id = CASE WHEN {changed} THEN '' ELSE cli_session_id END")
                values.extend(value for _, value in session_fields)
        for k, v in fields.items():
            if k not in allowed or v is None:
                continue
            if k in {
                "dry_run",
                "pinned",
                "orchestrator_enabled",
                "plan_mode",
                "web_search_enabled",
                "browser_enabled",
            }:
                v = 1 if v else 0
            elif k == "title":
                v = str(v).strip()[:80] or "Nova Conversa"
            elif k == "color":
                v = str(v).strip().lower()[:24]
            elif k == "permission_mode":
                v = str(v).strip().lower()
                if v not in {"review", "default", "auto", "turbo"}:
                    continue
            updates.append(f"{k} = ?")
            values.append(v)
        if not updates:
            return self.get_chat_thread(thread_id)
        # Only bump updated_at for non-cosmetic changes so renaming/coloring/reordering doesn't scramble timestamps
        cosmetic_only = set(k for k, v in fields.items() if k in allowed and v is not None).issubset(
            {"title", "pinned", "color", "sort_order"}
        )
        if not cosmetic_only:
            updates.append("updated_at = ?")
            values.append(utc_now())
        values.append(thread_id)
        with self.connect() as conn:
            conn.execute(
                f"UPDATE chat_threads SET {', '.join(updates)} WHERE id = ?", values
            )
        return self.get_chat_thread(thread_id)

    def reorder_chat_threads(self, thread_ids: list[str]) -> list[dict[str, Any]]:
        if not thread_ids:
            return self.list_chat_threads()
        with self.connect() as conn:
            for idx, tid in enumerate(thread_ids):
                conn.execute(
                    "UPDATE chat_threads SET sort_order = ? WHERE id = ?",
                    (idx * 10, tid),
                )
        return self.list_chat_threads()

    def delete_chat_thread(self, thread_id: str) -> bool:
        with self.connect() as conn:
            cur = conn.execute("DELETE FROM chat_threads WHERE id = ?", (thread_id,))
            deleted = cur.rowcount > 0
        if deleted:
            att_dir = self.db_path.parent / "attachments" / thread_id
            if att_dir.exists():
                shutil.rmtree(att_dir, ignore_errors=True)
        return deleted

    # ---- Chat Attachments ----
    def add_chat_attachment(
        self,
        *,
        attachment_id: str,
        thread_id: str,
        original_name: str,
        stored_path: str,
        mime_type: str,
        size_bytes: int,
        is_image: bool,
    ) -> dict[str, Any]:
        now = utc_now()
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO chat_attachments (
                    id, thread_id, message_id, original_name, stored_path,
                    mime_type, size_bytes, is_image, created_at
                ) VALUES (?, ?, '', ?, ?, ?, ?, ?, ?)
                """,
                (
                    attachment_id,
                    thread_id,
                    original_name,
                    stored_path,
                    mime_type,
                    int(size_bytes),
                    1 if is_image else 0,
                    now,
                ),
            )
            row = conn.execute(
                "SELECT * FROM chat_attachments WHERE id = ?", (attachment_id,)
            ).fetchone()
        return self._row_to_attachment(row)  # type: ignore[arg-type]

    def get_chat_attachment(self, attachment_id: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM chat_attachments WHERE id = ?", (attachment_id,)
            ).fetchone()
            return self._row_to_attachment(row) if row else None

    def list_chat_attachments(
        self,
        thread_id: str,
        *,
        attachment_ids: list[str] | None = None,
    ) -> list[dict[str, Any]]:
        with self.connect() as conn:
            if attachment_ids is not None:
                if not attachment_ids:
                    return []
                placeholders = ",".join("?" for _ in attachment_ids)
                rows = conn.execute(
                    f"""
                    SELECT * FROM chat_attachments
                    WHERE thread_id = ? AND id IN ({placeholders})
                    ORDER BY created_at ASC
                    """,
                    [thread_id, *attachment_ids],
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM chat_attachments WHERE thread_id = ? ORDER BY created_at ASC",
                    (thread_id,),
                ).fetchall()
            return [self._row_to_attachment(r) for r in rows]

    def bind_attachments_to_message(
        self, thread_id: str, attachment_ids: list[str], message_id: str
    ) -> None:
        if not attachment_ids:
            return
        placeholders = ",".join("?" for _ in attachment_ids)
        with self.connect() as conn:
            conn.execute(
                f"""
                UPDATE chat_attachments
                SET message_id = ?
                WHERE thread_id = ? AND id IN ({placeholders})
                """,
                [message_id, thread_id, *attachment_ids],
            )

    def delete_chat_attachment(self, thread_id: str, attachment_id: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM chat_attachments WHERE id = ? AND thread_id = ?",
                (attachment_id, thread_id),
            ).fetchone()
            if not row:
                return None
            conn.execute(
                "DELETE FROM chat_attachments WHERE id = ? AND thread_id = ?",
                (attachment_id, thread_id),
            )
            return self._row_to_attachment(row)

    def add_chat_message(
        self,
        *,
        thread_id: str,
        role: str,
        content: str,
        provider: str = "",
        model: str = "",
        effort: str = "",
        metadata: dict[str, Any] | None = None,
        message_id: str | None = None,
    ) -> dict[str, Any]:
        mid = message_id or f"msg-{uuid.uuid4().hex[:10]}"
        now = utc_now()
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO chat_messages (
                    id, thread_id, role, content, provider, model, effort, metadata, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET content=excluded.content, provider=excluded.provider,
                    model=excluded.model, effort=excluded.effort, metadata=excluded.metadata
                """,
                (
                    mid,
                    thread_id,
                    role,
                    content,
                    provider,
                    model,
                    effort,
                    json.dumps(metadata or {}, ensure_ascii=False),
                    now,
                ),
            )
            conn.execute(
                "UPDATE chat_threads SET updated_at = ? WHERE id = ?", (now, thread_id)
            )
            row = conn.execute(
                "SELECT * FROM chat_messages WHERE id = ?", (mid,)
            ).fetchone()
        return self._row_to_message(row)  # type: ignore[arg-type]

    def rewind_chat(self, thread_id: str, message_id: str, content: str, *, restart_plan: bool) -> None:
        with self.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            target = conn.execute(
                "SELECT rowid, created_at FROM chat_messages WHERE thread_id=? AND id=? AND role='user'",
                (thread_id, message_id),
            ).fetchone()
            if not target:
                raise ValueError("Mensagem enviada não encontrada.")
            run = conn.execute(
                "SELECT r.id, r.status FROM runs r JOIN chat_threads t ON t.linked_run_id=r.id WHERE t.id=?",
                (thread_id,),
            ).fetchone()
            if run and run["status"] in {"planning", "critique_gate", "cross_review", "executing", "failover"}:
                raise ValueError("Pause o Orquestrador antes de editar a conversa.")
            later = "SELECT id FROM chat_messages WHERE thread_id=? AND (created_at, rowid) > (?, ?)"
            args = (thread_id, target["created_at"], target["rowid"])
            if run and (restart_plan or conn.execute(
                f"SELECT 1 FROM chat_messages WHERE id IN ({later}) AND json_extract(metadata,'$.orchestrated_run_id')=? LIMIT 1",
                (*args, run["id"]),
            ).fetchone()):
                conn.execute("UPDATE runs SET chat_thread_id='' WHERE id=?", (run["id"],))
                conn.execute("UPDATE chat_threads SET linked_run_id='' WHERE id=?", (thread_id,))
            conn.execute(f"DELETE FROM chat_attachments WHERE thread_id=? AND message_id IN ({later})", (thread_id, *args))
            conn.execute(f"DELETE FROM chat_messages WHERE id IN ({later})", args)
            conn.execute("UPDATE chat_messages SET content=? WHERE id=?", (content, message_id))
            conn.execute("UPDATE chat_threads SET cli_session_id='', updated_at=? WHERE id=?",
                         (utc_now(), thread_id))

    def list_chat_messages(self, thread_id: str, limit: int = 200) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM chat_messages WHERE thread_id = ? ORDER BY created_at DESC, rowid DESC LIMIT ?",
                (thread_id, limit),
            ).fetchall()
            return [self._row_to_message(r) for r in reversed(rows)]

    def get_chat_snapshot(self, thread_id: str) -> dict[str, Any] | None:
        thread = self.get_chat_thread(thread_id)
        if not thread:
            return None
        return {
            "thread": thread,
            "messages": self.list_chat_messages(thread_id),
        }

    @staticmethod
    def _row_to_thread(row: sqlite3.Row) -> dict[str, Any]:
        d = dict(row)
        d["dry_run"] = bool(d["dry_run"])
        d["pinned"] = bool(d["pinned"])
        d["plan_mode"] = bool(d.get("plan_mode", 0))
        d["orchestrator_enabled"] = bool(d.get("orchestrator_enabled", 0))
        perm = str(d.get("permission_mode") or "turbo").strip().lower()
        d["permission_mode"] = perm if perm in {"review", "default", "auto", "turbo"} else "turbo"
        d["web_search_enabled"] = bool(d.get("web_search_enabled", 1))
        d["browser_enabled"] = bool(d.get("browser_enabled", 1))
        d["worktree_path"] = d.get("worktree_path") or ""
        d["color"] = d.get("color") or ""
        d["sort_order"] = int(d.get("sort_order") or 0)
        return d

    @staticmethod
    def _row_to_attachment(row: sqlite3.Row) -> dict[str, Any]:
        d = dict(row)
        d["is_image"] = bool(d.get("is_image", 0))
        d["size_bytes"] = int(d.get("size_bytes") or 0)
        d["message_id"] = d.get("message_id") or ""
        return d

    @staticmethod
    def _row_to_message(row: sqlite3.Row) -> dict[str, Any]:
        d = dict(row)
        try:
            d["metadata"] = json.loads(d["metadata"])
        except Exception:
            d["metadata"] = {}
        # Older chats persisted the empty CLI response as a successful assistant turn.
        if (d["role"] == "assistant" and d["content"] == "(sem saída textual)"
                and d["metadata"].get("dry_run") is False and not d["metadata"].get("artifacts")
                and not d["metadata"].get("open_tab")):
            d["metadata"]["error"] = True
            d["content"] = f"⚠️ {d['provider']} encerrou a execução sem enviar uma resposta."
        return d

    # ---- Persistent Local User Profile & App Settings (never committed to Git) ----
    DEFAULT_APP_SETTINGS: dict[str, Any] = {
        "user_name": "",
        "user_role": "",
        "user_context": "",
        "voice_engine_mode": "browser",
        "voice_preset_id": "jarvis_pt",
        "voice_pronunciation": "Javis",
        "voice_custom_greeting": "",
        "voice_cinematic_dsp": True,
        "chat_width": "wide",
        "composer_height": 116,
        "default_dry_run": False,
        "chat_default_models": {},
    }

    def get_app_settings(self) -> dict[str, Any]:
        with self.connect() as conn:
            return self._read_app_settings(conn)

    def _read_app_settings(self, conn: sqlite3.Connection) -> dict[str, Any]:
        merged = deepcopy(self.DEFAULT_APP_SETTINGS)
        row = conn.execute(
            "SELECT value FROM app_settings WHERE key = 'user_settings'"
        ).fetchone()
        if row:
            try:
                saved = json.loads(row["value"])
                if isinstance(saved, dict):
                    for k in self.DEFAULT_APP_SETTINGS:
                        if k in saved and saved[k] is not None:
                            merged[k] = saved[k]
            except Exception:
                pass
        return merged

    def update_app_settings(self, patch: dict[str, Any]) -> dict[str, Any]:
        with self.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            current = self._read_app_settings(conn)
            for k, v in patch.items():
                if k in self.DEFAULT_APP_SETTINGS and v is not None:
                    current[k] = v
            conn.execute(
                """
                INSERT INTO app_settings (key, value, updated_at)
                VALUES ('user_settings', ?, ?)
                ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at
                """,
                (json.dumps(current, ensure_ascii=False), utc_now()),
            )
        return current
