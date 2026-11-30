"""5-hour subscription cooldown manager backed by SQLite."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

from backend.db.store import StateStore, utc_now

VALID_STATUSES = {
    "ready",
    "active",
    "cooldown",
    "needs_login",
    "not_installed",
    "disabled",
}


class CooldownManager:
    def __init__(self, store: StateStore, cooldown_hours: int = 5) -> None:
        self.store = store
        self.cooldown_hours = cooldown_hours

    def get_state(self, provider: str) -> dict[str, Any]:
        row = self.store.get_provider_cooldown(provider)
        if not row:
            return {
                "provider": provider,
                "status": "ready",
                "cooldown_until": None,
                "remaining_seconds": 0,
                "reason": "",
            }

        status = row["status"]
        cooldown_until = row.get("cooldown_until")
        remaining = 0

        if status == "cooldown" and cooldown_until:
            try:
                until_dt = datetime.fromisoformat(cooldown_until)
                now = datetime.now(timezone.utc)
                delta = int((until_dt - now).total_seconds())
                if delta <= 0:
                    # Cooldown window expired naturally
                    row = self.store.upsert_provider_cooldown(
                        provider, status="ready", cooldown_until=None, reason=""
                    )
                    status = "ready"
                    cooldown_until = None
                    remaining = 0
                else:
                    remaining = delta
            except Exception:
                remaining = 0

        return {
            "provider": provider,
            "status": status,
            "cooldown_until": cooldown_until,
            "remaining_seconds": remaining,
            "reason": row.get("reason") or "",
            "last_checked_at": row.get("last_checked_at"),
        }

    def trigger_cooldown(
        self, provider: str, reason: str = "Rate limit / cota da assinatura atingida", hours: int | None = None
    ) -> dict[str, Any]:
        duration = timedelta(hours=hours if hours is not None else self.cooldown_hours)
        until = (datetime.now(timezone.utc) + duration).isoformat()
        self.store.upsert_provider_cooldown(
            provider, status="cooldown", cooldown_until=until, reason=reason
        )
        return self.get_state(provider)

    def unlock(self, provider: str) -> dict[str, Any]:
        self.store.upsert_provider_cooldown(
            provider, status="ready", cooldown_until=None, reason=""
        )
        return self.get_state(provider)

    def set_status(self, provider: str, status: str, reason: str = "") -> dict[str, Any]:
        if status not in VALID_STATUSES:
            raise ValueError(f"Status inválido: {status}")
        existing = self.get_state(provider)
        # Preserve active cooldown unless explicitly unlocked or disabled/not_installed
        if existing["status"] == "cooldown" and status in {"ready", "active"} and existing["remaining_seconds"] > 0:
            return existing
        cooldown_until = existing["cooldown_until"] if status == "cooldown" else None
        self.store.upsert_provider_cooldown(
            provider,
            status=status,
            cooldown_until=cooldown_until,
            reason=reason,
            last_checked_at=utc_now(),
        )
        return self.get_state(provider)

    def is_available(self, provider: str) -> bool:
        state = self.get_state(provider)
        return state["status"] in {"ready", "active"}
