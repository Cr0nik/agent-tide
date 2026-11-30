"""Core Handoff MCP tool implementations backed by SQLite WAL StateStore."""

from __future__ import annotations

from typing import Any

from backend.db.store import StateStore, normalize_error_hash, utc_now


class HandoffToolbox:
    """Implements the 5 minimal-context multi-agent Handoff MCP tools."""

    ESCALATION_THRESHOLD = 2

    def __init__(self, store: StateStore) -> None:
        self.store = store

    def read_state(self, run_id: str) -> dict[str, Any]:
        """Return minimal handoff payload: goal, current checkpoint, last summary,
        active decisions, open [NÃO VERIFICADO] items, and changed files."""
        run = self.store.get_run(run_id)
        if not run:
            return {"error": f"run_id '{run_id}' não encontrado"}

        checkpoints = self.store.list_checkpoints(run_id)
        current_cp: dict[str, Any] | None = None
        last_summary = run.get("plan_summary") or ""
        files_changed: list[str] = []

        for cp in checkpoints:
            for f in cp.get("files_changed", []):
                if f not in files_changed:
                    files_changed.append(f)
            if cp["status"] == "completed" and cp.get("summary"):
                last_summary = cp["summary"]
            if current_cp is None and cp["status"] in {
                "running",
                "escalated",
                "stashed",
                "paused_flaw",
                "pending",
                "failed",
            }:
                current_cp = {
                    "id": cp["id"],
                    "seq": cp["seq"],
                    "title": cp["title"],
                    "description": cp["description"],
                    "acceptance_criteria": cp["acceptance_criteria"],
                    "status": cp["status"],
                    "attempts": cp["attempts"],
                    "same_error_count": cp["same_error_count"],
                    "model_tier": cp["model_tier"],
                    "last_error": cp["last_error"],
                }

        decisions = [
            {
                "provider": d["provider"],
                "topic": d["topic"],
                "rationale": d["rationale"],
            }
            for d in self.store.list_decisions(run_id)
        ]

        open_critiques = self.store.list_critiques(run_id, status="open")
        open_unverified = [
            {"id": c["id"], "provider": c["provider"], "content": c["content"]}
            for c in open_critiques
            if c["kind"] == "unverified"
        ]
        open_flaws = [
            {
                "id": c["id"],
                "provider": c["provider"],
                "kind": c["kind"],
                "content": c["content"],
            }
            for c in open_critiques
            if c["kind"] in {"premise_flaw", "objection"}
        ]

        return {
            "run_id": run["id"],
            "status": run["status"],
            "goal": run["goal"],
            "active_provider": run["active_provider"],
            "current_checkpoint": current_cp,
            "last_summary": last_summary,
            "active_decisions": decisions,
            "open_unverified": open_unverified,
            "open_flaws": open_flaws,
            "files_changed": files_changed,
        }

    def save_checkpoint(
        self,
        checkpoint_id: str,
        summary: str,
        files_changed: list[str] | None = None,
    ) -> dict[str, Any]:
        """Validate basic criteria and close a checkpoint cleanly."""
        cp = self.store.get_checkpoint(checkpoint_id)
        if not cp:
            return {"ok": False, "error": f"checkpoint_id '{checkpoint_id}' não encontrado"}

        clean_summary = (summary or "").strip()
        if len(clean_summary) < 8:
            return {
                "ok": False,
                "error": "Resumo insuficiente: forneça um resumo verificável do que foi concluído e validado.",
            }

        changed = [str(f).strip() for f in (files_changed or []) if str(f).strip()]
        updated = self.store.update_checkpoint(
            checkpoint_id,
            status="completed",
            summary=clean_summary,
            files_changed=changed,
            completed_at=utc_now(),
        )
        self.store.append_event(
            "checkpoint.saved",
            run_id=cp["run_id"],
            provider=cp.get("provider") or "",
            checkpoint_id=checkpoint_id,
            payload={"summary": clean_summary, "files_changed": changed},
        )
        remaining = [
            c
            for c in self.store.list_checkpoints(cp["run_id"])
            if c["status"] != "completed"
        ]
        return {
            "ok": True,
            "checkpoint": updated,
            "remaining_checkpoints": len(remaining),
            "next_checkpoint_id": remaining[0]["id"] if remaining else None,
        }

    def log_decision(
        self, run_id: str, provider: str, topic: str, rationale: str
    ) -> dict[str, Any]:
        """Persist an architectural/implementation decision for cross-provider continuity."""
        run = self.store.get_run(run_id)
        if not run:
            return {"ok": False, "error": f"run_id '{run_id}' não encontrado"}
        dec = self.store.add_decision(
            run_id=run_id,
            provider=(provider or "unknown").strip(),
            topic=(topic or "").strip(),
            rationale=(rationale or "").strip(),
        )
        self.store.append_event(
            "decision.logged",
            run_id=run_id,
            provider=dec["provider"],
            payload={"topic": dec["topic"], "rationale": dec["rationale"]},
        )
        return {"ok": True, "decision": dec}

    def record_failure(self, checkpoint_id: str, error_summary: str) -> dict[str, Any]:
        """Increment failure attempts and signal automatic escalation after 2 identical errors."""
        cp = self.store.get_checkpoint(checkpoint_id)
        if not cp:
            return {"ok": False, "error": f"checkpoint_id '{checkpoint_id}' não encontrado"}

        clean_err = (error_summary or "Erro não especificado").strip()
        err_hash = normalize_error_hash(clean_err)
        attempts = int(cp["attempts"]) + 1
        if cp.get("last_error_hash") == err_hash:
            same_error_count = int(cp["same_error_count"]) + 1
        else:
            same_error_count = 1

        should_escalate = same_error_count >= self.ESCALATION_THRESHOLD
        new_status = "escalated" if should_escalate else "failed"
        new_tier = "escalation" if should_escalate else cp.get("model_tier", "executor_eco")

        updated = self.store.update_checkpoint(
            checkpoint_id,
            attempts=attempts,
            same_error_count=same_error_count,
            last_error=clean_err,
            last_error_hash=err_hash,
            status=new_status,
            model_tier=new_tier,
        )
        self.store.append_event(
            "checkpoint.escalated" if should_escalate else "checkpoint.failed",
            run_id=cp["run_id"],
            provider=cp.get("provider") or "",
            checkpoint_id=checkpoint_id,
            payload={
                "attempts": attempts,
                "same_error_count": same_error_count,
                "should_escalate": should_escalate,
                "error_summary": clean_err,
            },
        )
        return {
            "ok": True,
            "checkpoint_id": checkpoint_id,
            "attempts": attempts,
            "same_error_count": same_error_count,
            "should_escalate": should_escalate,
            "model_tier": new_tier,
            "checkpoint": updated,
        }

    def flag_premise_flaw(
        self,
        run_id: str,
        checkpoint_id: str,
        finding: str,
        unverified_items: list[str] | None = None,
        provider: str = "executor",
    ) -> dict[str, Any]:
        """Interrupt execution and report a broken premise or contradiction found in code."""
        run = self.store.get_run(run_id)
        if not run:
            return {"ok": False, "error": f"run_id '{run_id}' não encontrado"}

        flaw = self.store.add_critique(
            run_id=run_id,
            checkpoint_id=checkpoint_id or None,
            source_stage="executor_flaw",
            provider=provider,
            kind="premise_flaw",
            content=(finding or "").strip(),
            status="open",
        )

        recorded_unverified: list[dict[str, Any]] = []
        for item in unverified_items or []:
            text = str(item).strip()
            if text:
                recorded_unverified.append(
                    self.store.add_critique(
                        run_id=run_id,
                        checkpoint_id=checkpoint_id or None,
                        source_stage="executor_flaw",
                        provider=provider,
                        kind="unverified",
                        content=text,
                        status="open",
                    )
                )

        if checkpoint_id and self.store.get_checkpoint(checkpoint_id):
            self.store.update_checkpoint(
                checkpoint_id, status="paused_flaw", last_error=finding.strip()
            )
        self.store.update_run(run_id, status="paused_flaw", last_error=finding.strip())
        self.store.append_event(
            "run.premise_flaw_flagged",
            run_id=run_id,
            provider=provider,
            checkpoint_id=checkpoint_id or "",
            payload={
                "finding": finding.strip(),
                "unverified_items": [u["content"] for u in recorded_unverified],
                "critique_id": flaw["id"],
            },
        )
        return {
            "ok": True,
            "paused": True,
            "run_status": "paused_flaw",
            "critique_id": flaw["id"],
            "unverified_recorded": len(recorded_unverified),
        }
