"""SQLite WAL state store for Agent Tide."""

from __future__ import annotations

import hashlib
import json
import sqlite3
import uuid
from contextlib import contextmanager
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
    ) -> dict[str, Any]:
        rid = run_id or f"run-{uuid.uuid4().hex[:10]}"
        now = utc_now()
        order = provider_order or ["gemini", "claude", "codex"]
        clean_title = (title or goal.strip().splitlines()[0][:72]).strip() or "Nova Tarefa"
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO runs (
                    id, title, goal, project_dir, mode, cross_review, dry_run,
                    provider_order, active_provider, status, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'idle', ?, ?)
                """,
                (
                    rid,
                    clean_title,
                    goal,
                    project_dir,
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
