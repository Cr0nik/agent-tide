"""Subscription cooldown manager backed by SQLite with real reset-time support."""

from __future__ import annotations

import re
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

COOLDOWN_RESET_BUFFER_SECONDS = 15
TRANSIENT_RATE_LIMIT_COOLDOWN_SECONDS = 60
COOLDOWN_RECONCILE_GRACE_SECONDS = 60
QUOTA_EXHAUSTED_THRESHOLD_PCT = 1.0
QUOTA_NEAR_EXHAUSTED_THRESHOLD_PCT = 5.0
MAX_PARSED_RESET_SECONDS = 7 * 24 * 3600

_ISO_TS_RE = re.compile(
    r"\b(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?:Z|[+-]\d{2}:?\d{2}))\b"
)
_REL_CUE_RE = re.compile(
    r"(?:try\s+again\s+in|retry(?:[\s_-]+after|\s+in)|resets?\s+in|refresh(?:es)?\s+in"
    r"|available\s+in|wait(?:\s+for)?)\s*[:=]?\s*"
    r"((?:\d+\s*(?:days?|d|hours?|hrs?|hr|h|minutes?|mins?|min|m|seconds?|secs?|sec|s)(?:\s*,?\s*(?:and\s+)?)?)+)",
    re.IGNORECASE,
)
_DURATION_PART_RE = re.compile(
    r"(\d+)\s*(days?|d|hours?|hrs?|hr|h|minutes?|mins?|min|m|seconds?|secs?|sec|s)\b",
    re.IGNORECASE,
)
_CLOCK_CUE_RE = re.compile(
    r"(?:try\s+again\s+at|resets?(?:\s+at)?|available\s+at|until)\s+"
    r"(\d{1,2})(?::(\d{2}))?\s*(am|pm)?(?:\s*(UTC|GMT|Z))?\b",
    re.IGNORECASE,
)
_TRANSIENT_ONLY_RE = re.compile(
    r"overloaded_error|temporarily\s+overloaded|service\s+unavailable|"
    r"requests?\s+per\s+minute|tokens?\s+per\s+minute|\b(?:rpm|tpm)\b",
    re.IGNORECASE,
)
_HARD_QUOTA_RE = re.compile(
    r"usage[\s_-]*limit|quota[\s_-]*exceeded|weekly[\s_-]*limit|session[\s_-]*limit|"
    r"5[\s-]*hour|five[\s-]*hour|you(?:['’]ve| have)\s+(?:hit|reached)\s+your",
    re.IGNORECASE,
)


def parse_iso_utc(raw: str | datetime | None) -> datetime | None:
    if isinstance(raw, datetime):
        return raw.astimezone(timezone.utc) if raw.tzinfo else raw.replace(tzinfo=timezone.utc)
    if not isinstance(raw, str) or not raw.strip():
        return None
    text = raw.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        return None
    return dt.astimezone(timezone.utc) if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def is_manual_cooldown(reason: str) -> bool:
    return (reason or "").strip().lower().startswith("failover manual")


def is_transient_rate_limit_reason(reason: str) -> bool:
    """True when the error signals transient server overload/RPM rather than quota exhaustion."""
    text = reason or ""
    if not text:
        return False
    return bool(_TRANSIENT_ONLY_RE.search(text)) and not bool(_HARD_QUOTA_RE.search(text))


def parse_rate_limit_reset_at(
    reason: str, *, now: datetime | None = None
) -> datetime | None:
    """Extract an explicit reset timestamp or relative wait duration from CLI error text."""
    text = (reason or "").strip()
    if not text:
        return None
    ref = parse_iso_utc(now) if now is not None else datetime.now(timezone.utc)
    assert ref is not None

    # 1. Explicit ISO-8601 timestamp with timezone
    for match in _ISO_TS_RE.finditer(text):
        dt = parse_iso_utc(match.group(1))
        if dt is not None:
            delta = (dt - ref).total_seconds()
            if 1 <= delta <= MAX_PARSED_RESET_SECONDS:
                return dt

    # 2. Explicit relative duration (e.g. "try again in 14 minutes", "retry after 90s")
    rel_match = _REL_CUE_RE.search(text)
    if rel_match:
        total_seconds = 0
        for num_s, unit in _DURATION_PART_RE.findall(rel_match.group(1)):
            val = int(num_s)
            u = unit.lower()
            if u.startswith("d"):
                total_seconds += val * 86400
            elif u.startswith("h"):
                total_seconds += val * 3600
            elif u.startswith("m"):
                total_seconds += val * 60
            elif u.startswith("s"):
                total_seconds += val
        if 1 <= total_seconds <= MAX_PARSED_RESET_SECONDS:
            return ref + timedelta(seconds=total_seconds)

    # 3. Explicit clock time (e.g. "try again at 9:36 PM", "resets at 22:00 UTC")
    clk_match = _CLOCK_CUE_RE.search(text)
    if clk_match:
        hour = int(clk_match.group(1))
        minute = int(clk_match.group(2) or 0)
        ampm = (clk_match.group(3) or "").lower()
        tz_tag = (clk_match.group(4) or "").upper()
        if minute > 59:
            return None
        if ampm:
            if not (1 <= hour <= 12):
                return None
            if ampm == "pm" and hour != 12:
                hour += 12
            elif ampm == "am" and hour == 12:
                hour = 0
        elif hour > 23 or (clk_match.group(2) is None and not tz_tag):
            # Reject bare numbers without minutes or am/pm (e.g. "until 5")
            return None

        target_tz = timezone.utc if tz_tag in {"UTC", "GMT", "Z"} else datetime.now().astimezone().tzinfo
        local_ref = ref.astimezone(target_tz)
        candidate = local_ref.replace(hour=hour, minute=minute, second=0, microsecond=0)
        if candidate <= local_ref:
            candidate += timedelta(days=1)
            delta = (candidate - local_ref).total_seconds()
            if 60 <= delta <= 6 * 3600:
                return candidate.astimezone(timezone.utc)
            return None
        delta = (candidate - local_ref).total_seconds()
        if 1 <= delta <= 24 * 3600:
            return candidate.astimezone(timezone.utc)

    return None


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
                "last_checked_at": None,
                "updated_at": None,
            }

        status = row["status"]
        cooldown_until = row.get("cooldown_until")
        remaining = 0

        if status == "cooldown" and cooldown_until:
            until_dt = parse_iso_utc(cooldown_until)
            if until_dt is not None:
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

        return {
            "provider": provider,
            "status": status,
            "cooldown_until": cooldown_until,
            "remaining_seconds": remaining,
            "reason": row.get("reason") or "",
            "last_checked_at": row.get("last_checked_at"),
            "updated_at": row.get("updated_at"),
        }

    def trigger_cooldown(
        self,
        provider: str,
        reason: str = "Rate limit / cota da assinatura atingida",
        hours: int | None = None,
        *,
        until: str | datetime | None = None,
        seconds: int | None = None,
    ) -> dict[str, Any]:
        now = datetime.now(timezone.utc)
        until_dt = parse_iso_utc(until) if until is not None else None
        if until_dt is not None and until_dt > now:
            target_until = until_dt
        elif seconds is not None:
            target_until = now + timedelta(seconds=max(1, int(seconds)))
        else:
            duration = timedelta(hours=hours if hours is not None else self.cooldown_hours)
            target_until = now + duration
        self.store.upsert_provider_cooldown(
            provider, status="cooldown", cooldown_until=target_until.isoformat(), reason=reason
        )
        return self.get_state(provider)

    def tighten_cooldown(
        self, provider: str, until: str | datetime
    ) -> dict[str, Any]:
        """Shorten an existing cooldown to an earlier verified reset timestamp."""
        existing = self.get_state(provider)
        if existing["status"] != "cooldown" or not existing.get("cooldown_until"):
            return existing
        current_dt = parse_iso_utc(existing["cooldown_until"])
        new_dt = parse_iso_utc(until)
        now = datetime.now(timezone.utc)
        if current_dt is None or new_dt is None:
            return existing
        if new_dt <= now:
            return self.unlock(provider)
        if (current_dt - new_dt).total_seconds() > 15:
            self.store.update_provider_cooldown_until(provider, new_dt.isoformat())
            return self.get_state(provider)
        return existing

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
