"""Real subscription quota probing for Gemini (Antigravity), Claude, and Codex (ChatGPT).

Ported from the verified, read-only probe contracts, payload normalizers, pace/runway
mathematics, effective-availability semantics, and context-scoped caching discipline of
`quota-axi` (https://github.com/kunchenguid/quota-axi).

Security & subscription invariants:
- Strictly read-only: never exchanges or mutates vendor refresh tokens (which rotate on use).
- Zero API keys: never sends `ANTHROPIC_API_KEY`, `OPENAI_API_KEY`, or `GEMINI_API_KEY`.
- Zero secrets on disk: `quota_cache.json` stores only normalized, non-secret quota windows
  and opaque SHA-256 context identifiers (never tokens, raw HTTP bodies, or account emails).
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Any, Callable

import httpx

from backend.orchestrator.adapters.base import build_sanitized_env
from backend.paths import get_quota_cache_path, get_user_home
from backend.scripts.register_stack import (
    resolve_agy_executable,
    resolve_codex_executable,
    resolve_executable,
)

FIVE_HOURS_SECONDS = 5 * 3600
SEVEN_DAYS_SECONDS = 7 * 24 * 3600
DEFAULT_FRESH_TTL_SECONDS = 60.0
TRANSIENT_FAILURE_TTL_SECONDS = 10.0

PACE_ON_PACE_DEADBAND_PP = 1.0
PACE_EARLY_ELAPSED_PCT = 10.0
UNOPENED_FUTURE_SKEW_SECONDS = 5 * 60

CLAUDE_USAGE_URL = "https://api.anthropic.com/api/oauth/usage"
CLAUDE_PROFILE_URL = "https://api.anthropic.com/api/oauth/profile"
CLAUDE_OAUTH_BETA = "oauth-2025-04-20"
CLAUDE_USER_AGENT = "claude-code/2.1.202"

CODEX_USAGE_ENDPOINTS = (
    "https://chatgpt.com/backend-api/wham/usage",
    "https://chatgpt.com/backend-api/codex/usage",
)

AGY_QUOTA_SUMMARY_PATH = (
    "/exa.language_server_pb.LanguageServerService/RetrieveUserQuotaSummary"
)
AGY_USER_STATUS_PATH = "/exa.language_server_pb.LanguageServerService/GetUserStatus"
AGY_MODEL_CONFIGS_PATH = (
    "/exa.language_server_pb.LanguageServerService/GetCommandModelConfigs"
)
AGY_UNLEASH_PATH = "/exa.language_server_pb.LanguageServerService/GetUnleashData"


# ---------------------------------------------------------------------------
# Time, numeric & redaction helpers
# ---------------------------------------------------------------------------


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def _parse_iso(value: str | None) -> datetime | None:
    if not value or not isinstance(value, str):
        return None
    raw = value.strip()
    if not raw:
        return None
    if raw.endswith("Z"):
        raw = raw[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(raw)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except Exception:
        return None


def _parse_epoch_or_iso(value: Any) -> str | None:
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        if value <= 86400:
            # Protobuf zero timestamp (1970-01-01) means untriggered cycle, not expired reset.
            return None
        try:
            # Detect millisecond timestamps (> year 2286 in seconds)
            ts = value / 1000.0 if value > 10_000_000_000 else float(value)
            return _iso(datetime.fromtimestamp(ts, tz=timezone.utc))
        except Exception:
            return None
    if isinstance(value, str) and value.strip():
        dt = _parse_iso(value)
        if dt is None:
            return None
        if dt.timestamp() <= 86400:
            return None
        return _iso(dt)
    return None


def _parse_retry_after(header_value: str | None, now: datetime | None = None) -> str | None:
    if not header_value or not header_value.strip():
        return None
    ref = now or _utc_now()
    raw = header_value.strip()
    try:
        secs = float(raw)
        if secs >= 0:
            return _iso(ref + timedelta(seconds=secs))
    except ValueError:
        pass
    try:
        dt = parsedate_to_datetime(raw)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return _iso(dt)
    except Exception:
        return None


def _num(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        if value != value or value in (float("inf"), float("-inf")):
            return None
        return float(value)
    if isinstance(value, str) and value.strip():
        try:
            v = float(value.strip())
            if v != v or v in (float("inf"), float("-inf")):
                return None
            return v
        except ValueError:
            return None
    return None


def _str(value: Any) -> str | None:
    if isinstance(value, str) and value.strip():
        return value.strip()
    return None


def _clamp_pct(value: float) -> float:
    return round(min(100.0, max(0.0, float(value))), 1)


def _slugify(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", value.strip().lower()).strip("_")


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:24]


def _redact_secret(message: str, secret: str | None) -> str:
    if not secret or len(secret) < 6:
        return message
    return message.replace(secret, "[REDACTED]")


def _decode_jwt_payload(token: str | None) -> dict[str, Any] | None:
    if not token or "." not in token:
        return None
    parts = token.split(".")
    if len(parts) < 2:
        return None
    payload = parts[1].replace("-", "+").replace("_", "/")
    padding = (-len(payload)) % 4
    try:
        raw = base64.b64decode(payload + ("=" * padding))
        data = json.loads(raw.decode("utf-8"))
        return data if isinstance(data, dict) else None
    except Exception:
        return None


def _is_expired_jwt(payload: dict[str, Any] | None, now: datetime | None = None) -> bool:
    if not payload:
        return False
    exp = _num(payload.get("exp"))
    if exp is None:
        return False
    ref = (now or _utc_now()).timestamp()
    return exp <= ref


def _with_remaining(window: dict[str, Any]) -> dict[str, Any]:
    used = _num(window.get("percent_used"))
    rem = _num(window.get("percent_remaining"))
    if used is not None and rem is None:
        window["percent_used"] = _clamp_pct(used)
        window["percent_remaining"] = _clamp_pct(100.0 - window["percent_used"])
    elif rem is not None and used is None:
        window["percent_remaining"] = _clamp_pct(rem)
        window["percent_used"] = _clamp_pct(100.0 - window["percent_remaining"])
    elif used is not None and rem is not None:
        window["percent_used"] = _clamp_pct(used)
        window["percent_remaining"] = _clamp_pct(rem)
    return window


# ---------------------------------------------------------------------------
# Pace, Runway & Semantics (ported from quota-axi/src/pace.ts & interpretation.ts)
# ---------------------------------------------------------------------------


def compute_window_pace(
    window: dict[str, Any],
    generated_at: datetime,
    *,
    stale: bool = False,
) -> dict[str, Any]:
    if stale:
        return {"status": "unknown", "reason": "stale"}

    rem = _num(window.get("percent_remaining"))
    used = _num(window.get("percent_used"))
    if rem is None and used is not None:
        rem = _clamp_pct(100.0 - used)
    if used is None and rem is not None:
        used = _clamp_pct(100.0 - rem)
    if rem is None or used is None:
        return {"status": "unknown", "reason": "missing_usage"}

    resets_dt = _parse_iso(window.get("resets_at"))
    window_seconds = _num(window.get("window_seconds"))
    starts_dt = _parse_iso(window.get("starts_at"))

    if resets_dt is None:
        return {"status": "unknown", "reason": "missing_cycle"}

    if starts_dt is not None:
        cycle_seconds = (resets_dt - starts_dt).total_seconds()
        cycle_basis = "starts_at_resets_at"
    elif window_seconds is not None and window_seconds > 0:
        cycle_seconds = float(window_seconds)
        starts_dt = resets_dt - timedelta(seconds=cycle_seconds)
        cycle_basis = "window_seconds"
    else:
        return {"status": "unknown", "reason": "missing_cycle"}

    if cycle_seconds <= 0:
        return {"status": "unknown", "reason": "invalid_cycle"}

    remaining_s = (resets_dt - generated_at).total_seconds()
    if remaining_s <= 0:
        return {"status": "unknown", "reason": "expired_reset"}

    elapsed_s = (generated_at - starts_dt).total_seconds()
    if elapsed_s < 0:
        return {"status": "unknown", "reason": "future_cycle_start"}

    time_remaining_pct = (100.0 * remaining_s) / cycle_seconds
    elapsed_pct = (100.0 * elapsed_s) / cycle_seconds
    reserve_pp = rem - time_remaining_pct

    if reserve_pp < -PACE_ON_PACE_DEADBAND_PP:
        status = "ahead"
    elif reserve_pp > PACE_ON_PACE_DEADBAND_PP:
        status = "behind"
    else:
        status = "on_pace"

    pace: dict[str, Any] = {
        "status": status,
        "time_remaining_percent": round(time_remaining_pct, 2),
        "elapsed_percent": round(elapsed_pct, 2),
        "reserve_percent_points": round(reserve_pp, 2),
        "cycle_basis": cycle_basis,
        "cycle_seconds": int(round(cycle_seconds)),
    }

    if elapsed_pct > 0:
        pace["burn_multiple"] = round(used / elapsed_pct, 2)

    if used > 0 and elapsed_s > 0 and rem >= 0:
        burn_per_sec = used / elapsed_s
        if burn_per_sec > 0:
            sec_to_exhaust = rem / burn_per_sec
            # Cap extreme projections to 10 years to avoid overflow
            if sec_to_exhaust <= 10 * 365 * 86400:
                projected = generated_at + timedelta(seconds=sec_to_exhaust)
                pace["projected_exhausted_at"] = _iso(projected)
                pace["projection_confidence"] = (
                    "early" if elapsed_pct < PACE_EARLY_ELAPSED_PCT else "established"
                )
    return pace


def compute_effective_runway(
    windows: list[dict[str, Any]],
    generated_at: datetime,
) -> dict[str, Any]:
    for w in windows:
        rem = _num(w.get("percent_remaining"))
        if rem is not None and rem <= 0:
            return {
                "status": "exhausted_now",
                "usable_runway_seconds": 0,
                "limiting_window_id": w["id"],
                "projected_exhausted_at": _iso(generated_at),
            }

    if not windows or all(not w.get("resets_at") for w in windows):
        return {
            "status": "unknown",
            "unmeasurable_window_ids": [w["id"] for w in windows],
        }

    unmeasurable: list[str] = []
    projections: list[tuple[dict[str, Any], datetime]] = []
    lowest_confidence = "established"

    for w in windows:
        rem = _num(w.get("percent_remaining"))
        used = _num(w.get("percent_used"))
        pace = w.get("pace") or {}
        resets_dt = _parse_iso(w.get("resets_at"))

        if resets_dt is None:
            # Untriggered zero-use window (100% remaining, no active countdown yet) does not block.
            if rem is not None and rem >= 100.0 and (used is None or used <= 0.0):
                continue
            unmeasurable.append(w["id"])
            continue

        if (
            rem is None
            or rem < 0
            or rem > 100
            or pace.get("status") == "unknown"
            or resets_dt <= generated_at
        ):
            # Tolerate unopened future cycle on zero-use window within 5m skew
            if (
                rem is not None
                and rem >= 100.0
                and (used is None or used <= 0.0)
                and pace.get("reason") == "future_cycle_start"
                and _num(w.get("window_seconds")) is not None
                and (resets_dt - generated_at).total_seconds()
                <= float(w["window_seconds"]) + UNOPENED_FUTURE_SKEW_SECONDS
            ):
                continue
            unmeasurable.append(w["id"])
            continue

        if rem >= 100.0 and (used is None or used <= 0.0):
            if (_num(pace.get("elapsed_percent")) or 0.0) < PACE_EARLY_ELAPSED_PCT:
                lowest_confidence = "early"
            continue

        exhaust_dt = _parse_iso(pace.get("projected_exhausted_at"))
        conf = pace.get("projection_confidence")
        if exhaust_dt is None or exhaust_dt <= generated_at or not conf:
            unmeasurable.append(w["id"])
            continue
        if conf == "early":
            lowest_confidence = "early"
        if exhaust_dt < resets_dt:
            projections.append((w, exhaust_dt))

    if unmeasurable:
        return {"status": "unknown", "unmeasurable_window_ids": unmeasurable}

    if not projections:
        return {
            "status": "through_reset",
            "projection_confidence": lowest_confidence,
        }

    limiting_win, earliest_dt = min(projections, key=lambda pair: pair[1])
    runway_s = max(0, int(round((earliest_dt - generated_at).total_seconds())))
    return {
        "status": "projected_exhaustion",
        "usable_runway_seconds": runway_s,
        "projected_exhausted_at": _iso(earliest_dt),
        "limiting_window_id": limiting_win["id"],
        "projection_confidence": (limiting_win.get("pace") or {}).get("projection_confidence"),
    }


def summarize_effective_pace(windows: list[dict[str, Any]]) -> dict[str, Any]:
    ahead: list[str] = []
    behind: list[str] = []
    on_pace: list[str] = []
    unknown: list[str] = []
    worst_reserve: float | None = None
    worst_id: str | None = None

    for w in windows:
        pace = w.get("pace") or {}
        st = pace.get("status")
        if st == "ahead":
            ahead.append(w["id"])
        elif st == "behind":
            behind.append(w["id"])
        elif st == "on_pace":
            on_pace.append(w["id"])
        else:
            unknown.append(w["id"])

        reserve = _num(pace.get("reserve_percent_points"))
        if reserve is not None and (worst_reserve is None or reserve < worst_reserve):
            worst_reserve = reserve
            worst_id = w["id"]

    present_buckets = sum(1 for arr in (ahead, behind, on_pace) if arr)
    if present_buckets == 0:
        status = "unknown"
    elif present_buckets > 1:
        status = "mixed"
    elif ahead:
        status = "ahead"
    elif behind:
        status = "behind"
    else:
        status = "on_pace"

    out: dict[str, Any] = {"status": status}
    if ahead:
        out["ahead_window_ids"] = ahead
    if behind:
        out["behind_window_ids"] = behind
    if on_pace:
        out["on_pace_window_ids"] = on_pace
    if unknown:
        out["unknown_window_ids"] = unknown
    if worst_reserve is not None and worst_id is not None:
        out["worst_reserve_percent_points"] = round(worst_reserve, 2)
        out["worst_reserve_window_id"] = worst_id
    return out


def _detect_bound_conflict(
    windows: list[dict[str, Any]],
    own_windows: list[dict[str, Any]] | None,
) -> dict[str, Any] | None:
    if not own_windows:
        return None
    if not all((_num(w.get("percent_remaining")) or 0.0) > 0 for w in own_windows):
        return None
    own_ids = {w["id"] for w in own_windows}
    exhausted = [
        w["id"]
        for w in windows
        if w["id"] not in own_ids and _num(w.get("percent_remaining")) == 0.0
    ]
    if not exhausted:
        return None
    return {
        "exhausted_window_ids": exhausted,
        "live_window_ids": [w["id"] for w in own_windows],
    }


def _build_availability(
    scope: str,
    windows: list[dict[str, Any]],
    generated_at: datetime,
    *,
    own_windows: list[dict[str, Any]] | None = None,
    stale: bool = False,
) -> dict[str, Any]:
    bounded_by = [w["id"] for w in windows]
    if stale:
        return {
            "scope": scope,
            "status": "unknown",
            "bounded_by": bounded_by,
            "pace": {"status": "unknown", "unknown_window_ids": bounded_by},
            "runway": {"status": "unknown", "unmeasurable_window_ids": bounded_by},
        }

    pace = summarize_effective_pace(windows)
    conflict = _detect_bound_conflict(windows, own_windows)
    if conflict:
        unmeasurable = conflict["exhausted_window_ids"] + conflict["live_window_ids"]
        return {
            "scope": scope,
            "status": "unknown",
            "bounded_by": bounded_by,
            "bound_conflict": conflict,
            "pace": pace,
            "runway": {"status": "unknown", "unmeasurable_window_ids": unmeasurable},
        }

    rems = [_num(w.get("percent_remaining")) for w in windows]
    if not rems or any(r is None for r in rems):
        return {
            "scope": scope,
            "status": "unknown",
            "bounded_by": bounded_by,
            "pace": pace,
            "runway": compute_effective_runway(windows, generated_at),
        }

    eff_rem = min(r for r in rems if r is not None)
    limiting_ids = [
        w["id"] for w in windows if _num(w.get("percent_remaining")) == eff_rem
    ]
    return {
        "scope": scope,
        "status": "known",
        "effective_percent_remaining": _clamp_pct(eff_rem),
        "bounded_by": bounded_by,
        "limiting_window_ids": limiting_ids,
        "pace": pace,
        "runway": compute_effective_runway(windows, generated_at),
    }


def apply_quota_semantics(
    provider: str,
    snapshot: dict[str, Any],
    generated_at: datetime | None = None,
) -> dict[str, Any]:
    """Attach dynamic pace, effective availability, runway, and primary headline fields."""
    now = generated_at or _utc_now()
    out = json.loads(json.dumps(snapshot))
    windows: list[dict[str, Any]] = list(out.get("windows") or [])

    # Antigravity stale check: any valid (non-epoch-0) reset timestamp in the past marks stale.
    if provider == "gemini" and windows and not out.get("stale"):
        for w in windows:
            r_dt = _parse_iso(w.get("resets_at"))
            if r_dt is not None and r_dt <= now:
                out["stale"] = True
                out["status"] = "stale"
                break

    stale = bool(out.get("stale"))
    for w in windows:
        w["pace"] = compute_window_pace(w, now, stale=stale)

    effective: list[dict[str, Any]] = []
    primary_scope = "all_models"

    if provider == "gemini":
        primary_scope = "gemini"
        gemini_wins = [w for w in windows if w["id"] in {"gemini_5h", "gemini_weekly"}]
        claude_gpt_wins = [
            w for w in windows if w["id"] in {"claude_gpt_5h", "claude_gpt_weekly"}
        ]
        if gemini_wins:
            effective.append(_build_availability("gemini", gemini_wins, now, stale=stale))
        if claude_gpt_wins:
            effective.append(
                _build_availability("claude_gpt", claude_gpt_wins, now, stale=stale)
            )
    elif provider == "claude":
        account = [w for w in windows if w["id"] in {"five_hour", "seven_day"}]
        models = [w for w in windows if w.get("kind") == "model"]
        if account:
            effective.append(_build_availability("all_models", account, now, stale=stale))
        for m in models:
            effective.append(
                _build_availability(m["id"], account + [m], now, stale=stale)
            )
    elif provider == "codex":
        spend = [w for w in windows if w["id"] == "spend_control"]
        account = (
            spend
            if len(spend) == len(windows) and spend
            else [
                w
                for w in windows
                if re.match(r"^(?:five_hour|weekly)(?:_\d+)?$", w["id"])
                or w["id"].startswith("window:")
            ]
        )
        code_review = [
            w
            for w in windows
            if w["id"].startswith(("code_review_five_hour", "code_review_weekly", "code_review_window:"))
        ]
        model_groups: dict[str, list[dict[str, Any]]] = {}
        for w in windows:
            if w.get("kind") == "model":
                scope = re.sub(r"_\d+$", "", w["id"])
                scope = re.sub(r":(?:5h|7d|window:[^:]+)$", "", scope)
                model_groups.setdefault(scope, []).append(w)

        if account:
            effective.append(_build_availability("all_models", account, now, stale=stale))
        if code_review:
            effective.append(
                _build_availability("code_review", code_review, now, stale=stale)
            )
        for scope, mwins in model_groups.items():
            effective.append(
                _build_availability(
                    scope,
                    account + mwins,
                    now,
                    own_windows=mwins,
                    stale=stale,
                )
            )

    out["windows"] = windows
    out["effective_availability"] = effective

    # Compute primary headline fields for compact sidebar/cards
    primary_avail = next(
        (ea for ea in effective if ea["scope"] == primary_scope),
        effective[0] if effective else None,
    )
    primary_windows = [
        w
        for w in windows
        if (primary_avail and w["id"] in primary_avail.get("bounded_by", []))
        or (not primary_avail and w.get("group") == "primary")
    ]

    eff_rem: float | None = None
    limiting_id: str | None = None
    if primary_avail and primary_avail.get("effective_percent_remaining") is not None:
        eff_rem = float(primary_avail["effective_percent_remaining"])
        lids = primary_avail.get("limiting_window_ids") or []
        limiting_id = lids[0] if lids else None
    elif primary_windows:
        # Even if stale, expose the last-known limiting window remaining % for display
        scored = [
            (w["id"], _num(w.get("percent_remaining")))
            for w in primary_windows
            if _num(w.get("percent_remaining")) is not None
        ]
        if scored:
            limiting_id, eff_rem = min(scored, key=lambda item: item[1])  # type: ignore[arg-type]

    limiting_win = next((w for w in windows if w["id"] == limiting_id), None)
    session_win = next((w for w in primary_windows if w.get("kind") == "session"), None)
    primary_resets_at = (
        (limiting_win or {}).get("resets_at")
        or (session_win or {}).get("resets_at")
        or next((w.get("resets_at") for w in primary_windows if w.get("resets_at")), None)
    )

    out["primary_percent_remaining"] = _clamp_pct(eff_rem) if eff_rem is not None else None
    out["primary_percent_used"] = (
        _clamp_pct(100.0 - eff_rem) if eff_rem is not None else None
    )
    out["primary_limiting_window_id"] = limiting_id
    out["primary_resets_at"] = primary_resets_at
    out["primary_runway"] = (primary_avail or {}).get("runway")
    out["primary_pace"] = (primary_avail or {}).get("pace")
    return out


# ---------------------------------------------------------------------------
# Normalizers for all 3 providers (exact parity with quota-axi)
# ---------------------------------------------------------------------------


def _agy_window_group(group_name: str, bucket_id: str) -> tuple[str, str, int, str]:
    norm = f"{group_name} {bucket_id}".lower()
    if "gemini" in norm and "argon" in norm:
        return ("gemini_argon", "Gemini Argon", 2, "model")
    if "gemini" in norm:
        return ("gemini", "Gemini", 0, "primary")
    if any(k in norm for k in ("claude", "gpt", "3p")):
        return ("claude_gpt", "Claude/GPT (AGY)", 1, "secondary")
    return (_slugify(group_name) or "quota", group_name, 2, "secondary")


def _agy_window_kind(bucket: dict[str, Any]) -> tuple[str, str, str, int, int | None]:
    raw = [
        _str(bucket.get(k))
        for k in ("window", "bucketId", "bucket_id", "displayName", "name", "id")
    ]
    candidates = [v.lower() for v in raw if v]
    for v in candidates:
        if re.match(r"^(?:(?:gemini|3p|third-party)[-_])?(?:5h|5-hour|five[ _-]hour)(?: limit)?$", v):
            return ("5h", "5h", "session", 0, FIVE_HOURS_SECONDS)
    for v in candidates:
        if re.match(r"^(?:(?:gemini|3p|third-party)[-_])?weekly(?: limit)?$", v):
            return ("weekly", "Semanal", "weekly", 1, SEVEN_DAYS_SECONDS)
    return ("unknown", "Cota", "unknown", 2, None)


def _agy_remaining_fraction(data: dict[str, Any]) -> float | None:
    for key in ("remainingFraction", "remaining_fraction"):
        v = _num(data.get(key))
        if v is not None:
            return min(1.0, max(0.0, v))
    rem = data.get("remaining")
    v = _num(rem)
    if v is not None:
        return min(1.0, max(0.0, v))
    if isinstance(rem, dict):
        for key in ("remainingFraction", "remaining_fraction"):
            v = _num(rem.get(key))
            if v is not None:
                return min(1.0, max(0.0, v))
        if _str(rem.get("case")) in {"remainingFraction", "remaining_fraction"}:
            v = _num(rem.get("value"))
            if v is not None:
                return min(1.0, max(0.0, v))
    return None


def normalize_agy_quota_summary(raw: Any) -> dict[str, Any] | None:
    if not isinstance(raw, dict):
        return None
    payload = raw.get("response") or raw.get("summary") or (raw if isinstance(raw.get("groups"), list) else None)
    if not isinstance(payload, dict):
        return None
    groups = payload.get("groups")
    if not isinstance(groups, list):
        return None

    ranked: list[tuple[int, int, dict[str, Any]]] = []
    for group in groups:
        if not isinstance(group, dict):
            continue
        group_name = _str(group.get("displayName")) or _str(group.get("name")) or "Quota"
        buckets = group.get("buckets")
        if not isinstance(buckets, list):
            continue
        for bucket in buckets:
            if not isinstance(bucket, dict):
                continue
            if bucket.get("disabled") is True:
                continue
            bucket_id = (
                _str(bucket.get("bucketId"))
                or _str(bucket.get("bucket_id"))
                or _str(bucket.get("id"))
            )
            if not bucket_id:
                continue
            grp_id, grp_label, grp_rank, grp_tier = _agy_window_group(group_name, bucket_id)
            kind_id, kind_label, kind_type, kind_rank, win_sec = _agy_window_kind(bucket)
            resets_at = _parse_epoch_or_iso(bucket.get("resetTime")) or _parse_epoch_or_iso(
                bucket.get("reset_time")
            )
            reset_text = _str(bucket.get("description"))
            frac = _agy_remaining_fraction(bucket)

            win: dict[str, Any] = {
                "id": f"{grp_id}_{kind_id}",
                "label": f"{grp_label} · {kind_label}",
                "group": grp_tier,
                "kind": kind_type,
                "resets_at": resets_at,
                "reset_text": reset_text,
            }
            if win_sec is not None:
                win["window_seconds"] = win_sec
            if frac is not None:
                win["percent_remaining"] = _clamp_pct(frac * 100.0)
                win["percent_used"] = _clamp_pct((1.0 - frac) * 100.0)
            if win.get("percent_used") is None and not resets_at and not reset_text:
                continue
            ranked.append((grp_rank, kind_rank, win))

    if not ranked:
        return None
    ranked.sort(key=lambda item: (item[0], item[1]))
    return {
        "windows": [item[2] for item in ranked],
        "refreshed_at": _iso(_utc_now()),
    }


def normalize_agy_print_usage(raw: Any) -> dict[str, Any] | None:
    if not isinstance(raw, dict):
        return None
    command = raw.get("command")
    if not isinstance(command, dict):
        return None
    name = _str(command.get("name"))
    if name not in {"usage", "/usage", "quota", "/quota"}:
        return None
    return normalize_agy_quota_summary(command.get("data"))


def normalize_agy_user_status(raw: Any) -> dict[str, Any] | None:
    if not isinstance(raw, dict):
        return None
    status = raw.get("userStatus") if isinstance(raw.get("userStatus"), dict) else raw
    plan_status = status.get("planStatus") if isinstance(status.get("planStatus"), dict) else {}
    plan_info = plan_status.get("planInfo") if isinstance(plan_status.get("planInfo"), dict) else {}
    user_tier = status.get("userTier") if isinstance(status.get("userTier"), dict) else {}
    plan = _str(user_tier.get("name")) or _str(plan_info.get("planName"))

    cfg_data = (
        status.get("cascadeModelConfigData")
        or raw.get("cascadeModelConfigData")
        or raw
    )
    configs = cfg_data.get("clientModelConfigs") if isinstance(cfg_data, dict) else []
    windows: list[dict[str, Any]] = []
    if isinstance(configs, list):
        for cfg in configs:
            if not isinstance(cfg, dict):
                continue
            label = _str(cfg.get("label"))
            qinfo = cfg.get("quotaInfo")
            if not label or not isinstance(qinfo, dict):
                continue
            moa = cfg.get("modelOrAlias") if isinstance(cfg.get("modelOrAlias"), dict) else {}
            model_id = _str(moa.get("model")) or _str(moa.get("alias")) or _slugify(label)
            frac = _agy_remaining_fraction(qinfo)
            resets_at = _parse_epoch_or_iso(qinfo.get("resetTime")) or _parse_epoch_or_iso(
                qinfo.get("reset_time")
            )
            win: dict[str, Any] = {
                "id": f"model:{_slugify(model_id)}",
                "label": label,
                "group": "model",
                "kind": "model",
                "resets_at": resets_at,
            }
            if frac is not None:
                win["percent_remaining"] = _clamp_pct(frac * 100.0)
                win["percent_used"] = _clamp_pct((1.0 - frac) * 100.0)
            if win.get("percent_used") is not None or resets_at:
                windows.append(win)
    if not windows and not plan:
        return None
    return {
        "plan": plan,
        "windows": windows,
        "refreshed_at": _iso(_utc_now()),
    }


def _normalize_claude_window(
    raw: Any,
    win_id: str,
    label: str,
    kind: str,
    group: str,
) -> dict[str, Any] | None:
    if not isinstance(raw, dict):
        return None
    used = _num(raw.get("utilization"))
    if used is None:
        return None
    resets_at = _parse_epoch_or_iso(raw.get("resets_at")) or _parse_epoch_or_iso(
        raw.get("reset_at")
    )
    win_sec: int | None = None
    if win_id == "five_hour" or kind == "session":
        win_sec = FIVE_HOURS_SECONDS
    elif win_id in {"seven_day", "seven_day_opus"} or kind in {"weekly", "model"}:
        win_sec = SEVEN_DAYS_SECONDS
    win: dict[str, Any] = {
        "id": win_id,
        "label": label,
        "group": group,
        "kind": kind,
        "percent_used": _clamp_pct(used),
        "resets_at": resets_at,
    }
    if win_sec is not None:
        win["window_seconds"] = win_sec
    return _with_remaining(win)


def _normalize_claude_extra_usage(raw: Any) -> dict[str, Any] | None:
    if not isinstance(raw, dict) or raw.get("is_enabled") is not True:
        return None
    dec = _num(raw.get("decimal_places"))
    divisor = 10 ** int(dec if dec is not None else 2)
    used_raw = _num(raw.get("used_credits"))
    limit_raw = _num(raw.get("monthly_limit"))
    spent_usd = round(used_raw / divisor, 2) if used_raw is not None else None
    limit_usd = round(limit_raw / divisor, 2) if limit_raw is not None else None
    util = _num(raw.get("utilization"))
    if util is not None:
        pct_used: float | None = _clamp_pct(util)
    elif spent_usd is not None and limit_usd and limit_usd > 0:
        pct_used = _clamp_pct((spent_usd / limit_usd) * 100.0)
    else:
        pct_used = None
    win: dict[str, Any] = {
        "id": "extra_usage",
        "label": "Uso extra",
        "group": "credits",
        "kind": "credits",
        "spent_usd": spent_usd,
        "limit_usd": limit_usd,
    }
    if pct_used is not None:
        win["percent_used"] = pct_used
    return _with_remaining(win)


def normalize_claude_api_usage(raw: Any, plan: str | None = None) -> dict[str, Any] | None:
    if not isinstance(raw, dict):
        return None

    windows: list[dict[str, Any]] = []
    # Authoritative `limits` array (includes model-scoped limits such as Fable/Opus)
    scoped = raw.get("limits")
    if isinstance(scoped, list):
        for entry in scoped:
            if not isinstance(entry, dict):
                continue
            pct = _num(entry.get("percent"))
            if pct is None:
                continue
            resets_at = _parse_epoch_or_iso(entry.get("resets_at"))
            scope = entry.get("scope") if isinstance(entry.get("scope"), dict) else {}
            model = scope.get("model") if isinstance(scope.get("model"), dict) else {}
            model_name = _str(model.get("display_name"))
            if model_name:
                model_key = _str(model.get("id")) or _slugify(model_name)
                windows.append(
                    _with_remaining(
                        {
                            "id": f"model:{model_key}",
                            "label": f"{model_name} · Semanal",
                            "group": "model",
                            "kind": "model",
                            "percent_used": _clamp_pct(pct),
                            "resets_at": resets_at,
                            "window_seconds": SEVEN_DAYS_SECONDS,
                        }
                    )
                )
                continue
            grp = _str(entry.get("group"))
            if grp == "session":
                windows.append(
                    _with_remaining(
                        {
                            "id": "five_hour",
                            "label": "Sessão · 5h",
                            "group": "primary",
                            "kind": "session",
                            "percent_used": _clamp_pct(pct),
                            "resets_at": resets_at,
                            "window_seconds": FIVE_HOURS_SECONDS,
                        }
                    )
                )
            elif grp == "weekly":
                windows.append(
                    _with_remaining(
                        {
                            "id": "seven_day",
                            "label": "Semanal · 7d",
                            "group": "primary",
                            "kind": "weekly",
                            "percent_used": _clamp_pct(pct),
                            "resets_at": resets_at,
                            "window_seconds": SEVEN_DAYS_SECONDS,
                        }
                    )
                )
            else:
                kind_name = _str(entry.get("kind")) or "limit"
                windows.append(
                    _with_remaining(
                        {
                            "id": kind_name,
                            "label": kind_name,
                            "group": "secondary",
                            "kind": "unknown",
                            "percent_used": _clamp_pct(pct),
                            "resets_at": resets_at,
                        }
                    )
                )

    if not windows:
        for field_name, win_id, label, kind, group in (
            ("five_hour", "five_hour", "Sessão · 5h", "session", "primary"),
            ("seven_day", "seven_day", "Semanal · 7d", "weekly", "primary"),
            ("seven_day_opus", "seven_day_opus", "Opus · Semanal", "model", "model"),
        ):
            w = _normalize_claude_window(raw.get(field_name), win_id, label, kind, group)
            if w:
                windows.append(w)

    extra = _normalize_claude_extra_usage(raw.get("extra_usage"))
    if extra:
        windows.append(extra)

    if not windows:
        return None
    return {
        "plan": plan,
        "windows": windows,
        "refreshed_at": _iso(_utc_now()),
    }


def _readable_hours(window_seconds: float) -> str:
    hrs = window_seconds / 3600.0
    if hrs.is_integer():
        return f"{int(hrs)}h"
    return f"{round(hrs, 2)}h"


def _normalize_codex_window(
    raw: Any,
    *,
    fallback_id: str,
    fallback_label: str,
    fallback_kind: str,
    group: str,
    session_identity: tuple[str, str, str],
    weekly_identity: tuple[str, str, str],
    unfamiliar_prefix: str,
    model_prefix_label: str = "",
) -> dict[str, Any] | None:
    if not isinstance(raw, dict):
        return None
    used = _num(raw.get("used_percent"))
    if used is None:
        used = _num(raw.get("usedPercent"))
    if used is None:
        return None

    win_sec = _num(raw.get("limit_window_seconds"))
    if win_sec is None:
        mins = _num(raw.get("windowDurationMins"))
        if mins is not None:
            win_sec = mins * 60.0

    reset_at = _parse_epoch_or_iso(raw.get("reset_at")) or _parse_epoch_or_iso(
        raw.get("resetsAt")
    )
    if reset_at is None:
        after_s = _num(raw.get("reset_after_seconds"))
        if after_s is not None and after_s >= 0:
            reset_at = _iso(_utc_now() + timedelta(seconds=after_s))

    if win_sec is None:
        win_id, label, kind = fallback_id, fallback_label, fallback_kind
    elif int(round(win_sec)) == FIVE_HOURS_SECONDS:
        win_id, label, kind = session_identity
    elif int(round(win_sec)) == SEVEN_DAYS_SECONDS:
        win_id, label, kind = weekly_identity
    else:
        dur = _readable_hours(win_sec)
        win_id = f"{unfamiliar_prefix}:{dur}"
        label = f"{model_prefix_label}{dur}" if model_prefix_label else f"Janela {dur}"
        kind = "model" if group == "model" else "unknown"

    win: dict[str, Any] = {
        "id": win_id,
        "label": label,
        "group": group,
        "kind": kind,
        "percent_used": _clamp_pct(used),
        "resets_at": reset_at,
    }
    if win_sec is not None and win_sec > 0:
        win["window_seconds"] = int(round(win_sec))
    return _with_remaining(win)


def _codex_window_pair(
    container: Any,
    *,
    primary: tuple[str, str, str],
    secondary: tuple[str, str, str],
    group: str,
    unfamiliar_prefix: str,
    model_prefix_label: str = "",
) -> list[dict[str, Any]]:
    if not isinstance(container, dict):
        return []
    out: list[dict[str, Any]] = []
    p_raw = container.get("primary_window") or container.get("primary")
    s_raw = container.get("secondary_window") or container.get("secondary")
    pw = _normalize_codex_window(
        p_raw,
        fallback_id=primary[0],
        fallback_label=primary[1],
        fallback_kind=primary[2],
        group=group,
        session_identity=primary,
        weekly_identity=secondary,
        unfamiliar_prefix=unfamiliar_prefix,
        model_prefix_label=model_prefix_label,
    )
    if pw:
        out.append(pw)
    sw = _normalize_codex_window(
        s_raw,
        fallback_id=secondary[0],
        fallback_label=secondary[1],
        fallback_kind=secondary[2],
        group=group,
        session_identity=primary,
        weekly_identity=secondary,
        unfamiliar_prefix=unfamiliar_prefix,
        model_prefix_label=model_prefix_label,
    )
    if sw:
        out.append(sw)
    return out


def _codex_spend_control_windows(raw: Any) -> list[dict[str, Any]]:
    if not isinstance(raw, dict):
        return []
    cap = raw.get("individual_limit")
    if not isinstance(cap, dict):
        return []
    limit = _num(cap.get("limit"))
    used = _num(cap.get("used"))
    remaining = _num(cap.get("remaining"))
    usable = (
        limit is not None
        and limit > 0
        and used is not None
        and used >= 0
        and remaining is not None
        and remaining >= 0
    )
    reached = raw.get("reached") is True
    pct_used = (
        100.0
        if reached
        else (
            _clamp_pct((used / limit) * 100.0)
            if usable and used is not None and limit
            else _num(cap.get("used_percent"))
        )
    )
    pct_rem = (
        0.0
        if reached
        else (
            _clamp_pct((remaining / limit) * 100.0)
            if usable and remaining is not None and limit
            else _num(cap.get("remaining_percent"))
        )
    )
    resets_at = _parse_epoch_or_iso(cap.get("reset_at"))
    if resets_at is None:
        after_s = _num(cap.get("reset_after_seconds"))
        if after_s is not None and after_s >= 0:
            resets_at = _iso(_utc_now() + timedelta(seconds=after_s))
    win: dict[str, Any] = {
        "id": "spend_control",
        "label": "Limite de créditos workspace",
        "group": "credits",
        "kind": "credits",
        "resets_at": resets_at,
    }
    if pct_used is not None:
        win["percent_used"] = _clamp_pct(pct_used)
    if pct_rem is not None:
        win["percent_remaining"] = _clamp_pct(pct_rem)
    if usable:
        win["limit_credits"] = limit
        win["used_credits"] = used
        win["remaining_credits"] = remaining
        unit = _str(cap.get("unit"))
        if unit:
            win["credit_unit"] = unit
    return [_with_remaining(win)]


def merge_codex_account_and_limits(account: Any, limits: Any) -> dict[str, Any]:
    acc_root = account if isinstance(account, dict) else {}
    acc = acc_root.get("account") if isinstance(acc_root.get("account"), dict) else acc_root
    lim = limits if isinstance(limits, dict) else {}
    merged = dict(lim)
    merged["account_id"] = acc.get("account_id") or acc.get("accountId") or lim.get("account_id")
    merged["plan_type"] = acc.get("plan_type") or acc.get("planType") or lim.get("plan_type")
    return merged


def normalize_codex_usage(raw: Any) -> dict[str, Any] | None:
    if not isinstance(raw, dict):
        return None
    rate_limit = (
        raw.get("rate_limit")
        or raw.get("rateLimits")
        or raw.get("rate_limits")
        or raw
    )
    windows: list[dict[str, Any]] = []
    windows.extend(
        _codex_window_pair(
            rate_limit,
            primary=("five_hour", "Sessão · 5h", "session"),
            secondary=("weekly", "Semanal · 7d", "weekly"),
            group="primary",
            unfamiliar_prefix="window",
        )
    )
    windows.extend(
        _codex_window_pair(
            raw.get("code_review_rate_limit"),
            primary=("code_review_five_hour", "Code Review · 5h", "session"),
            secondary=("code_review_weekly", "Code Review · 7d", "weekly"),
            group="secondary",
            unfamiliar_prefix="code_review_window",
        )
    )

    additional = raw.get("additional_rate_limits")
    if isinstance(additional, list):
        for entry in additional:
            if not isinstance(entry, dict):
                continue
            lim_id = _str(entry.get("metered_feature")) or _str(entry.get("limit_name"))
            lim_label = _str(entry.get("limit_name")) or lim_id
            container = entry.get("rate_limit")
            if not lim_id or not lim_label or not isinstance(container, dict):
                continue
            windows.extend(
                _codex_window_pair(
                    container,
                    primary=(f"model:{lim_id}:5h", f"{lim_label} · 5h", "model"),
                    secondary=(f"model:{lim_id}:7d", f"{lim_label} · 7d", "model"),
                    group="model",
                    unfamiliar_prefix=f"model:{lim_id}:window",
                    model_prefix_label=f"{lim_label} · ",
                )
            )

    by_id = raw.get("rateLimitsByLimitId")
    if isinstance(by_id, dict):
        for lim_id, entry in by_id.items():
            if not isinstance(entry, dict):
                continue
            lim_label = _str(entry.get("limitName")) or _str(entry.get("limit_name"))
            if not lim_label:
                continue
            windows.extend(
                _codex_window_pair(
                    entry,
                    primary=(f"model:{lim_id}:5h", f"{lim_label} · 5h", "model"),
                    secondary=(f"model:{lim_id}:7d", f"{lim_label} · 7d", "model"),
                    group="model",
                    unfamiliar_prefix=f"model:{lim_id}:window",
                    model_prefix_label=f"{lim_label} · ",
                )
            )

    windows.extend(_codex_spend_control_windows(raw.get("spend_control")))

    # Deduplicate window ids deterministically
    counts: dict[str, int] = {}
    deduped: list[dict[str, Any]] = []
    for w in windows:
        wid = w["id"]
        counts[wid] = counts.get(wid, 0) + 1
        if counts[wid] > 1:
            w = dict(w, id=f"{wid}_{counts[wid]}")
        deduped.append(w)

    if not deduped:
        return None

    credits_raw = raw.get("credits")
    if not isinstance(credits_raw, dict) and isinstance(rate_limit, dict):
        credits_raw = rate_limit.get("credits")
    credits: dict[str, Any] | None = None
    if isinstance(credits_raw, dict):
        bal = _num(credits_raw.get("balance"))
        unlim = credits_raw.get("unlimited") if isinstance(credits_raw.get("unlimited"), bool) else None
        if bal is not None or unlim is not None:
            credits = {"remaining": bal, "unlimited": unlim, "unit": "credits"}

    plan = _str(raw.get("plan_type")) or _str(raw.get("planType"))
    account_id = _str(raw.get("account_id")) or _str(raw.get("accountId"))
    return {
        "plan": plan,
        "account_id": account_id,
        "windows": deduped,
        "credits": credits,
        "refreshed_at": _iso(_utc_now()),
    }


# ---------------------------------------------------------------------------
# Context-scoped non-secret disk cache
# ---------------------------------------------------------------------------


class QuotaCacheStore:
    """Thread-safe non-secret JSON cache for normalized provider quota snapshots."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self._lock = threading.Lock()

    def _read_all_unlocked(self) -> dict[str, Any]:
        if not self.path.exists():
            return {"version": 1, "providers": {}}
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            if isinstance(data, dict) and isinstance(data.get("providers"), dict):
                return data
        except Exception:
            pass
        return {"version": 1, "providers": {}}

    def _write_all_unlocked(self, data: dict[str, Any]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(f".{os.getpid()}.tmp")
        tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, self.path)

    def read(self, provider: str, *, expected_context_id: str | None = None) -> dict[str, Any] | None:
        with self._lock:
            data = self._read_all_unlocked()
            entry = (data.get("providers") or {}).get(provider)
            if not isinstance(entry, dict):
                return None
            if expected_context_id is not None:
                if entry.get("context_id") != expected_context_id:
                    return None
            return json.loads(json.dumps(entry))

    def write(
        self,
        provider: str,
        snapshot: dict[str, Any],
        *,
        context_id: str | None = None,
    ) -> None:
        # Only cache fresh snapshots with at least one window and non-cache source.
        if (
            snapshot.get("status") != "fresh"
            or snapshot.get("source") == "cache"
            or not snapshot.get("windows")
        ):
            return
        # Scrub dynamic pace/runway and any identity fields before writing to disk.
        clean_windows = [
            {k: v for k, v in w.items() if k != "pace"}
            for w in snapshot.get("windows") or []
        ]
        record: dict[str, Any] = {
            "provider": provider,
            "source": snapshot.get("source"),
            "plan": snapshot.get("plan"),
            "windows": clean_windows,
            "credits": snapshot.get("credits"),
            "refreshed_at": snapshot.get("refreshed_at"),
            "context_id": context_id,
        }
        with self._lock:
            data = self._read_all_unlocked()
            data.setdefault("providers", {})[provider] = record
            self._write_all_unlocked(data)

    def retire(self, provider: str, *, context_id: str | None = None) -> None:
        with self._lock:
            data = self._read_all_unlocked()
            provs = data.get("providers") or {}
            existing = provs.get(provider)
            if not isinstance(existing, dict):
                return
            if context_id is not None and existing.get("context_id") != context_id:
                return
            provs.pop(provider, None)
            data["providers"] = provs
            self._write_all_unlocked(data)


# ---------------------------------------------------------------------------
# QuotaService — orchestrates real quota probes for all 3 plans
# ---------------------------------------------------------------------------


class QuotaService:
    """Real subscription quota inspector for `gemini`, `claude`, and `codex`."""

    def __init__(
        self,
        *,
        home_dir: Path | None = None,
        cache_path: Path | None = None,
        fresh_ttl_seconds: float = DEFAULT_FRESH_TTL_SECONDS,
        http_get: Callable[..., httpx.Response] | None = None,
        subprocess_run: Callable[..., subprocess.CompletedProcess[str]] | None = None,
        env: dict[str, str] | None = None,
    ) -> None:
        self.home_dir = Path(home_dir) if home_dir else get_user_home()
        self.cache = QuotaCacheStore(cache_path or get_quota_cache_path())
        self.fresh_ttl_seconds = fresh_ttl_seconds
        self._http_get = http_get or httpx.get
        self._subprocess_run = subprocess_run or subprocess.run
        self._env_override = env
        self._provider_locks: dict[str, threading.Lock] = {
            "gemini": threading.Lock(),
            "claude": threading.Lock(),
            "codex": threading.Lock(),
        }
        # In-memory last-checked monotonic timestamp per provider so fast polls
        # don't re-probe failed/auth_required providers every second either.
        self._mem_cache: dict[str, tuple[float, dict[str, Any]]] = {}

    def _is_isolated_home(self) -> bool:
        try:
            return self.home_dir.resolve() != get_user_home().resolve()
        except Exception:
            return False

    def _env(self) -> dict[str, str]:
        if self._env_override is not None:
            return dict(self._env_override)
        return dict(os.environ)

    def invalidate(self, provider: str | None = None) -> None:
        if provider is None:
            self._mem_cache.clear()
        else:
            self._mem_cache.pop(provider, None)

    def get_all_quotas(
        self,
        providers: list[str],
        *,
        force_refresh: bool = False,
    ) -> dict[str, dict[str, Any]]:
        unique = [p for p in providers if p in {"gemini", "claude", "codex"}]
        if not unique:
            return {}
        if len(unique) == 1:
            p = unique[0]
            return {p: self.get_quota(p, force_refresh=force_refresh)}
        results: dict[str, dict[str, Any]] = {}
        with ThreadPoolExecutor(max_workers=len(unique)) as pool:
            futs = {
                p: pool.submit(self.get_quota, p, force_refresh=force_refresh)
                for p in unique
            }
            for p, fut in futs.items():
                try:
                    results[p] = fut.result(timeout=20)
                except Exception as exc:
                    results[p] = apply_quota_semantics(
                        p,
                        self._failure_snapshot(
                            p,
                            status="unavailable",
                            error=f"Falha ao consultar cota: {exc}",
                            sources_tried=[],
                        ),
                    )
        return results

    def get_quota(
        self,
        provider: str,
        *,
        force_refresh: bool = False,
    ) -> dict[str, Any]:
        lock = self._provider_locks.setdefault(provider, threading.Lock())
        with lock:
            now_mono = time.monotonic()
            if not force_refresh and self.fresh_ttl_seconds > 0:
                mem = self._mem_cache.get(provider)
                if mem:
                    cached_status = mem[1].get("status")
                    effective_ttl = (
                        min(TRANSIENT_FAILURE_TTL_SECONDS, self.fresh_ttl_seconds)
                        if cached_status in {"unavailable", "error"}
                        else self.fresh_ttl_seconds
                    )
                    if (now_mono - mem[0]) < effective_ttl:
                        snap = json.loads(json.dumps(mem[1]))
                        if snap.get("status") == "fresh":
                            snap["reused"] = True
                        return apply_quota_semantics(provider, snap)

            if provider == "gemini":
                raw_snap = self._fetch_gemini_quota()
            elif provider == "claude":
                raw_snap = self._fetch_claude_quota()
            elif provider == "codex":
                raw_snap = self._fetch_codex_quota()
            else:
                raw_snap = self._failure_snapshot(
                    provider, status="unavailable", error="Provedor desconhecido", sources_tried=[]
                )

            enriched = apply_quota_semantics(provider, raw_snap)
            self._mem_cache[provider] = (time.monotonic(), enriched)
            return json.loads(json.dumps(enriched))

    # ------------------------------------------------------------------
    # Shared helpers for snapshots & stale fallback
    # ------------------------------------------------------------------

    @staticmethod
    def _success_snapshot(
        provider: str,
        *,
        source: str,
        windows: list[dict[str, Any]],
        refreshed_at: str,
        sources_tried: list[str],
        plan: str | None = None,
        credits: dict[str, Any] | None = None,
        auth_status: str | None = "usable",
    ) -> dict[str, Any]:
        return {
            "provider": provider,
            "status": "fresh",
            "stale": False,
            "source": source,
            "auth_status": auth_status,
            "plan": plan,
            "refreshed_at": refreshed_at,
            "error": None,
            "retry_after": None,
            "reused": False,
            "windows": windows,
            "credits": credits,
            "sources_tried": sources_tried,
        }

    @staticmethod
    def _failure_snapshot(
        provider: str,
        *,
        status: str,
        error: str,
        sources_tried: list[str],
        source: str = "unavailable",
        auth_status: str | None = None,
        retry_after: str | None = None,
        remedy_command: str | None = None,
    ) -> dict[str, Any]:
        return {
            "provider": provider,
            "status": status,
            "stale": False,
            "source": source,
            "auth_status": auth_status,
            "plan": None,
            "refreshed_at": None,
            "error": error,
            "retry_after": retry_after,
            "remedy_command": remedy_command,
            "reused": False,
            "windows": [],
            "credits": None,
            "sources_tried": sources_tried,
        }

    def _stale_from_cache(
        self,
        provider: str,
        *,
        error: str,
        sources_tried: list[str],
        expected_context_id: str | None = None,
        auth_status: str | None = None,
        retry_after: str | None = None,
        remedy_command: str | None = None,
        max_age_seconds: int = SEVEN_DAYS_SECONDS,
    ) -> dict[str, Any] | None:
        cached = self.cache.read(provider, expected_context_id=expected_context_id)
        if not cached:
            return None
        refreshed_dt = _parse_iso(cached.get("refreshed_at"))
        now = _utc_now()
        if refreshed_dt is None or refreshed_dt > now:
            return None
        if (now - refreshed_dt).total_seconds() >= max_age_seconds:
            return None

        # Retain only windows whose reset hasn't passed yet (or resetless windows within max_age)
        servable: list[dict[str, Any]] = []
        for w in cached.get("windows") or []:
            r_dt = _parse_iso(w.get("resets_at"))
            if r_dt is not None and r_dt <= now:
                continue
            servable.append(w)
        if not servable:
            return None

        tried = list(dict.fromkeys(sources_tried + ["cache"]))
        return {
            "provider": provider,
            "status": "stale",
            "stale": True,
            "source": "cache",
            "auth_status": auth_status,
            "plan": cached.get("plan"),
            "refreshed_at": cached.get("refreshed_at"),
            "error": error,
            "retry_after": retry_after,
            "remedy_command": remedy_command,
            "reused": False,
            "windows": servable,
            "credits": cached.get("credits"),
            "sources_tried": tried,
        }

    # ------------------------------------------------------------------
    # Plan 1: Gemini / Antigravity (`agy -p /quota --output-format json`)
    # ------------------------------------------------------------------

    def _resolve_agy_binary(self) -> str | None:
        local_candidates = [
            self.home_dir / ".gemini" / "bin" / "agy.exe",
            self.home_dir / ".gemini" / "bin" / "agy",
            self.home_dir / ".gemini" / "antigravity" / "bin" / "agy.exe",
            self.home_dir / ".gemini" / "antigravity" / "bin" / "agy",
            self.home_dir / ".gemini" / "antigravity-cli" / "agy.exe",
            self.home_dir / ".gemini" / "antigravity-cli" / "agy",
            self.home_dir / ".local" / "bin" / "agy.exe",
            self.home_dir / ".local" / "bin" / "agy",
        ]
        for c in local_candidates:
            if c.exists():
                return str(c)
        if self._is_isolated_home():
            return None
        return resolve_agy_executable(self.home_dir, env=self._env())

    @staticmethod
    def _extract_json_object(raw_text: str) -> Any | None:
        try:
            return json.loads(raw_text)
        except Exception:
            pass
        # Fallback if CLI emitted update/status notices before or after the JSON payload
        for line in reversed(raw_text.splitlines()):
            s = line.strip()
            if s.startswith("{") and s.endswith("}"):
                try:
                    return json.loads(s)
                except Exception:
                    continue
        first = raw_text.find("{")
        last = raw_text.rfind("}")
        if first != -1 and last > first:
            try:
                return json.loads(raw_text[first : last + 1])
            except Exception:
                return None
        return None

    def _run_agy_quota_cli(self, agy_bin: str) -> tuple[dict[str, Any] | None, str | None]:
        """Run `agy -p /quota --output-format json` with browser-opener guard (strictly read-only)."""
        guard_dir = tempfile.mkdtemp(prefix="agent-tide-agy-guard-")
        try:
            if os.name == "nt":
                for shim in ("xdg-open.cmd", "open.cmd"):
                    (Path(guard_dir) / shim).write_text("@exit /b 1\r\n", encoding="utf-8")
            else:
                for shim in ("xdg-open", "open"):
                    p = Path(guard_dir) / shim
                    p.write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
                    p.chmod(0o700)

            env = build_sanitized_env(self._env())
            if os.name == "nt":
                env["NoDefaultCurrentDirectoryInExePath"] = "1"
            existing_path = env.get("PATH", "")
            env["PATH"] = f"{guard_dir}{os.pathsep}{existing_path}" if existing_path else guard_dir

            proc = self._subprocess_run(
                [agy_bin, "-p", "/quota", "--output-format", "json"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=20,
                env=env,
                shell=False,
            )
        except subprocess.TimeoutExpired:
            return None, "Antigravity CLI /quota expirou (timeout)"
        except FileNotFoundError:
            return None, "agy CLI não instalado"
        except Exception as exc:
            return None, f"Falha ao executar agy /quota: {exc}"
        finally:
            shutil.rmtree(guard_dir, ignore_errors=True)

        raw_text = (proc.stdout or "").strip()
        if not raw_text:
            err = (proc.stderr or "").strip()
            if re.search(r"sign.?in|login|unauth|401|403", err, re.IGNORECASE):
                return None, "Antigravity requer login Google OAuth"
            return None, err[:160] or f"agy /quota retornou código {proc.returncode}"

        parsed = self._extract_json_object(raw_text)
        if parsed is None:
            return None, "agy /quota retornou JSON inválido"

        summary = normalize_agy_print_usage(parsed)
        if not summary or not summary.get("windows"):
            return None, "Resumo de cota do Antigravity incompleto"
        return summary, None

    def _fetch_gemini_loopback_quota(self) -> tuple[dict[str, Any] | None, str | None, bool]:
        """POSIX read-only fallback probing Antigravity local language-server RPC (127.0.0.1).
        Returns (summary, error_msg, is_csrf_error).
        """
        if os.name == "nt" or self._is_isolated_home():
            return None, None, False
        uid = getattr(os, "getuid", lambda: None)()
        if uid is None:
            return None, None, False
        try:
            ps = self._subprocess_run(
                ["ps", "-u", str(uid), "-o", "pid=,command="],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=4,
                shell=False,
            )
        except Exception:
            return None, None, False

        candidates: list[tuple[int, str, str | None]] = []
        for line in (ps.stdout or "").splitlines():
            m = re.match(r"^\s*(\d+)\s+(.+)$", line)
            if not m:
                continue
            pid = int(m.group(1))
            cmd = m.group(2).strip()
            low = cmd.replace("\\", "/").lower()
            is_agy = bool(re.search(r"(?:^|/)agy(?:\s|$)", low))
            is_app = "antigravity" in low and bool(re.search(r"language[-_]server", low))
            if not (is_agy or is_app):
                continue
            csrf_m = re.search(r"(?:^|\s)--csrf_token(?:=([^\s]+)|\s+([^\s]+))", cmd)
            csrf = (csrf_m.group(1) or csrf_m.group(2)) if csrf_m else None
            candidates.append((pid, "agy" if is_agy else "app", csrf))

        if not candidates:
            return None, None, False

        last_err: str | None = None
        saw_csrf = False
        for pid, src_kind, csrf in candidates:
            try:
                lsof = self._subprocess_run(
                    ["lsof", "-nP", "-a", "-p", str(pid), "-iTCP", "-sTCP:LISTEN"],
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=2,
                    shell=False,
                )
            except Exception:
                continue
            ports = sorted(
                {
                    int(pm.group(1))
                    for pm in re.finditer(
                        r"TCP\s+(?:\[[^\]]+\]|[^:]+):(\d+)\s+\(LISTEN\)", lsof.stdout or ""
                    )
                    if 0 < int(pm.group(1)) <= 65535
                }
            )
            for port in ports:
                for scheme in ("https", "http"):
                    headers = {
                        "Accept": "application/json",
                        "Content-Type": "application/json",
                        "connect-protocol-version": "1",
                    }
                    if src_kind == "app" and csrf:
                        headers["x-codeium-csrf-token"] = csrf
                    base_url = f"{scheme}://127.0.0.1:{port}"
                    try:
                        with httpx.Client(verify=False, timeout=3.0) as client:
                            r = client.post(
                                f"{base_url}{AGY_QUOTA_SUMMARY_PATH}",
                                headers=headers,
                                json={"request": {}, "forceRefresh": False},
                            )
                            if r.status_code in {401, 403} and re.search(
                                r"CSRF\s+token", r.text or "", re.IGNORECASE
                            ):
                                saw_csrf = True
                                last_err = "Token CSRF do Antigravity indisponível; use `agy /quota`"
                                continue
                            if 200 <= r.status_code < 300:
                                summary = normalize_agy_quota_summary(r.json())
                                if summary and summary.get("windows"):
                                    return summary, None, False
                            for path in (AGY_USER_STATUS_PATH, AGY_MODEL_CONFIGS_PATH):
                                fb = client.post(
                                    f"{base_url}{path}",
                                    headers=headers,
                                    json={
                                        "metadata": {
                                            "ideName": "antigravity",
                                            "extensionName": "antigravity",
                                            "ideVersion": "unknown",
                                            "locale": "en",
                                        }
                                    },
                                )
                                if 200 <= fb.status_code < 300:
                                    parsed = normalize_agy_user_status(fb.json())
                                    if parsed and parsed.get("windows"):
                                        return parsed, None, False
                    except Exception:
                        continue
        return None, last_err, saw_csrf

    def _fetch_gemini_quota(self) -> dict[str, Any]:
        sources_tried: list[str] = []
        agy_bin = self._resolve_agy_binary()
        cli_err: str | None = None
        if agy_bin:
            sources_tried.append("cli")
            summary, err = self._run_agy_quota_cli(agy_bin)
            if summary:
                snap = self._success_snapshot(
                    "gemini",
                    source="cli",
                    windows=summary["windows"],
                    refreshed_at=summary["refreshed_at"],
                    sources_tried=sources_tried,
                    plan=summary.get("plan") or "Antigravity OAuth",
                )
                self.cache.write("gemini", snap)
                return snap
            cli_err = err or "Cota do Antigravity indisponível"
        else:
            sources_tried.append("cli")

        # Fallback: POSIX loopback RPC if Antigravity language server is running
        lb_summary, lb_err, lb_csrf = self._fetch_gemini_loopback_quota()
        if lb_summary:
            sources_tried.append("loopback")
            snap = self._success_snapshot(
                "gemini",
                source="cli-rpc",
                windows=lb_summary["windows"],
                refreshed_at=lb_summary["refreshed_at"],
                sources_tried=sources_tried,
                plan=lb_summary.get("plan") or "Antigravity OAuth",
            )
            self.cache.write("gemini", snap)
            return snap
        if lb_err:
            sources_tried.append("loopback")

        if agy_bin:
            err_msg = lb_err or cli_err or "Cota do Antigravity indisponível"
            if not lb_csrf and re.search(r"login|sign.?in|unauth", err_msg, re.IGNORECASE):
                self.cache.retire("gemini")
                return self._failure_snapshot(
                    "gemini",
                    status="auth_required",
                    auth_status="unusable",
                    error=err_msg,
                    sources_tried=sources_tried,
                    remedy_command="gemini",
                )
            stale = self._stale_from_cache(
                "gemini", error=err_msg, sources_tried=sources_tried
            )
            if stale:
                return stale
            return self._failure_snapshot(
                "gemini",
                status="unavailable",
                error=err_msg,
                sources_tried=sources_tried,
            )

        # `agy` not installed and no loopback server running
        self.cache.retire("gemini")
        return self._failure_snapshot(
            "gemini",
            status="unavailable",
            error="Antigravity CLI (agy) não instalado",
            sources_tried=sources_tried,
        )

    # ------------------------------------------------------------------
    # Plan 2: Claude (Anthropic OAuth usage API — read-only)
    # ------------------------------------------------------------------

    def _read_claude_credentials(self) -> tuple[dict[str, Any] | None, str | None, str]:
        """Return (credential_dict | None, error_code | None, source_name).

        Never reads or returns the value of `refreshToken`; only inspects its presence.
        """
        env = self._env()
        # 1. Environment token (CLAUDE_CODE_OAUTH_TOKEN) takes precedence when present.
        env_tok_raw = env.get("CLAUDE_CODE_OAUTH_TOKEN")
        if env_tok_raw is not None and env_tok_raw.strip():
            tok = env_tok_raw.strip()
            if not re.match(r"^[\x21-\x7e]+$", tok):
                return None, "credentials_invalid", "env"
            return (
                {
                    "source": "env",
                    "access_token": tok,
                    "plan": None,
                    "expired": False,
                    "refreshable": False,
                    "context_id": None,  # env readings never read/write disk cache
                },
                None,
                "env",
            )

        # 2. Local OAuth credentials file (`$CLAUDE_CONFIG_DIR/.credentials.json` or `~/.claude/.credentials.json`)
        cfg_dir = _str(env.get("CLAUDE_CONFIG_DIR"))
        if cfg_dir and not self._is_isolated_home():
            cred_path = Path(cfg_dir).expanduser() / ".credentials.json"
        else:
            cred_path = self.home_dir / ".claude" / ".credentials.json"

        context_id = _sha256(f"claude:oauth-file:{cred_path.resolve()}")
        if not cred_path.exists():
            return None, "credentials_missing", "oauth-file"

        try:
            raw = json.loads(cred_path.read_text(encoding="utf-8-sig"))
        except Exception:
            return None, "credentials_invalid", "oauth-file"

        if not isinstance(raw, dict):
            return None, "credentials_invalid", "oauth-file"

        oauth = raw.get("claudeAiOauth") if isinstance(raw.get("claudeAiOauth"), dict) else raw
        access_token = _str(oauth.get("accessToken")) or _str(oauth.get("access_token"))
        if not access_token:
            return None, "credentials_missing", "oauth-file"

        expires_ms = _num(oauth.get("expiresAt"))
        if expires_ms is None:
            exp_dt = _parse_iso(_str(oauth.get("expiresAt")))
            expires_ms = exp_dt.timestamp() * 1000.0 if exp_dt else None
        now_ms = _utc_now().timestamp() * 1000.0
        expired = expires_ms is not None and expires_ms <= now_ms
        # Presence check ONLY — never read/exchange refreshToken!
        refreshable = bool(oauth.get("refreshToken") or oauth.get("refresh_token"))
        plan = _str(oauth.get("subscriptionType")) or _str(raw.get("subscriptionType"))

        return (
            {
                "source": "oauth-file",
                "access_token": access_token,
                "plan": plan,
                "expired": expired,
                "refreshable": refreshable,
                "context_id": context_id,
            },
            None,
            "oauth-file",
        )

    def _confirm_claude_profile_401(self, access_token: str) -> bool:
        try:
            resp = self._http_get(
                CLAUDE_PROFILE_URL,
                headers={
                    "Authorization": f"Bearer {access_token}",
                    "User-Agent": CLAUDE_USER_AGENT,
                    "Content-Type": "application/json",
                    "Cache-Control": "no-cache",
                    "Accept": "application/json",
                },
                timeout=8.0,
            )
            return resp.status_code == 401
        except Exception:
            return False

    def _fetch_claude_quota(self) -> dict[str, Any]:
        cred, cred_err, source_name = self._read_claude_credentials()
        sources_tried = [source_name]

        if not cred:
            # Missing or empty local credentials -> retire stored cache
            if source_name == "oauth-file":
                self.cache.retire("claude")
            return self._failure_snapshot(
                "claude",
                status="auth_required",
                auth_status="unusable",
                error="Claude requer login OAuth (`claude auth login`)"
                if cred_err == "credentials_missing"
                else f"Credencial Claude inválida ({cred_err})",
                sources_tried=sources_tried,
                remedy_command="claude auth login",
            )

        token = cred["access_token"]
        ctx_id: str | None = cred.get("context_id")
        is_env = cred["source"] == "env"

        try:
            resp = self._http_get(
                CLAUDE_USAGE_URL,
                headers={
                    "Authorization": f"Bearer {token}",
                    "anthropic-beta": CLAUDE_OAUTH_BETA,
                    "User-Agent": CLAUDE_USER_AGENT,
                    "Content-Type": "application/json",
                    "Accept": "application/json",
                },
                timeout=12.0,
            )
        except Exception as exc:
            err_msg = _redact_secret(f"Falha ao consultar API Claude: {exc}", token)
            if not is_env:
                stale = self._stale_from_cache(
                    "claude",
                    error=err_msg,
                    sources_tried=sources_tried,
                    expected_context_id=ctx_id,
                )
                if stale:
                    return stale
            return self._failure_snapshot(
                "claude",
                status="unavailable",
                error=err_msg,
                sources_tried=sources_tried,
            )

        if resp.status_code == 401:
            if cred["expired"] and cred["refreshable"] and not is_env:
                # Soft expiry: preserve cache, never claim sign-out!
                err_msg = "Token Claude expirado (renovável via `claude doctor` ou abrindo Claude Code)"
                stale = self._stale_from_cache(
                    "claude",
                    error=err_msg,
                    sources_tried=sources_tried,
                    expected_context_id=ctx_id,
                    auth_status="expired_refreshable",
                    remedy_command="claude doctor",
                )
                if stale:
                    return stale
                return self._failure_snapshot(
                    "claude",
                    status="unavailable",
                    auth_status="expired_refreshable",
                    error=err_msg,
                    sources_tried=sources_tried,
                    remedy_command="claude doctor",
                )
            if not is_env:
                self.cache.retire("claude", context_id=ctx_id)
            return self._failure_snapshot(
                "claude",
                status="auth_required",
                auth_status="unusable",
                error="Sessão Claude expirada ou desconectada (`claude auth login`)",
                sources_tried=sources_tried,
                remedy_command="claude auth login",
            )

        if resp.status_code == 429:
            retry_after = _parse_retry_after(resp.headers.get("retry-after"))
            if cred["expired"] and not is_env and self._confirm_claude_profile_401(token):
                err_msg = "Token Claude expirado (renovável via `claude doctor`)"
                auth_st = "expired_refreshable" if cred["refreshable"] else "unusable"
                stale = self._stale_from_cache(
                    "claude",
                    error=err_msg,
                    sources_tried=sources_tried,
                    expected_context_id=ctx_id,
                    auth_status=auth_st,
                    remedy_command="claude doctor",
                )
                if stale:
                    return stale
                return self._failure_snapshot(
                    "claude",
                    status="unavailable",
                    auth_status=auth_st,
                    error=err_msg,
                    sources_tried=sources_tried,
                    remedy_command="claude doctor",
                )
            err_msg = "API de cota do Claude em rate limit (429)"
            if not is_env:
                stale = self._stale_from_cache(
                    "claude",
                    error=err_msg,
                    sources_tried=sources_tried,
                    expected_context_id=ctx_id,
                    retry_after=retry_after,
                )
                if stale:
                    return stale
            return self._failure_snapshot(
                "claude",
                status="rate_limited",
                error=err_msg,
                retry_after=retry_after,
                sources_tried=sources_tried,
            )

        if resp.status_code == 403 and is_env:
            try:
                body = resp.json()
                err_obj = body.get("error") if isinstance(body, dict) else {}
                if (
                    isinstance(err_obj, dict)
                    and err_obj.get("type") == "permission_error"
                    and re.match(
                        r"^OAuth token does not meet scope requirement user:profile\.?$",
                        str(err_obj.get("message") or "").strip(),
                        re.IGNORECASE,
                    )
                ):
                    return self._failure_snapshot(
                        "claude",
                        status="unavailable",
                        auth_status="usable",
                        error="Token CLAUDE_CODE_OAUTH_TOKEN não possui escopo user:profile para leitura de cota",
                        sources_tried=sources_tried,
                    )
            except Exception:
                pass

        if resp.status_code < 200 or resp.status_code >= 300:
            err_msg = f"API de cota do Claude indisponível (HTTP {resp.status_code})"
            if not is_env:
                stale = self._stale_from_cache(
                    "claude",
                    error=err_msg,
                    sources_tried=sources_tried,
                    expected_context_id=ctx_id,
                )
                if stale:
                    return stale
            return self._failure_snapshot(
                "claude",
                status="unavailable",
                error=err_msg,
                sources_tried=sources_tried,
            )

        try:
            payload = resp.json()
        except Exception:
            return self._failure_snapshot(
                "claude",
                status="error",
                error="Resposta inválida da API de cota do Claude",
                sources_tried=sources_tried,
            )

        quota = normalize_claude_api_usage(payload, plan=cred.get("plan"))
        if not quota:
            return self._failure_snapshot(
                "claude",
                status="unavailable",
                error="API do Claude não retornou janelas de cota",
                sources_tried=sources_tried,
            )

        snap = self._success_snapshot(
            "claude",
            source="oauth",
            windows=quota["windows"],
            refreshed_at=quota["refreshed_at"],
            sources_tried=sources_tried,
            plan=quota.get("plan"),
        )
        if not is_env and ctx_id:
            self.cache.write("claude", snap, context_id=ctx_id)
        return snap

    # ------------------------------------------------------------------
    # Plan 3: Codex / ChatGPT (OAuth HTTP -> Pi auth -> `codex app-server` RPC)
    # ------------------------------------------------------------------

    def _read_codex_auth_json(self) -> tuple[dict[str, Any] | None, str]:
        env = self._env()
        codex_home_env = _str(env.get("CODEX_HOME"))
        if codex_home_env and not self._is_isolated_home():
            auth_file = Path(codex_home_env).expanduser() / "auth.json"
        else:
            auth_file = self.home_dir / ".codex" / "auth.json"

        if not auth_file.exists():
            return None, "credentials_missing"
        try:
            raw = json.loads(auth_file.read_text(encoding="utf-8-sig"))
        except Exception:
            return None, "credentials_invalid"
        if not isinstance(raw, dict):
            return None, "credentials_invalid"
        tokens = raw.get("tokens")
        if not isinstance(tokens, dict):
            return None, "credentials_invalid"
        access_token = _str(tokens.get("access_token")) or _str(tokens.get("accessToken"))
        if not access_token:
            return None, "credentials_invalid"

        # Access-token usability is authoritative; expired id_token never skips OAuth!
        id_token = _str(tokens.get("id_token")) or _str(tokens.get("idToken"))
        id_payload = _decode_jwt_payload(id_token)
        access_payload = _decode_jwt_payload(access_token)
        decoded = id_payload or access_payload or {}
        account_id = (
            _str(tokens.get("account_id"))
            or _str(tokens.get("accountId"))
            or _str(decoded.get("https://api.openai.com/auth/account_id"))
            or _str(decoded.get("account_id"))
        )
        expired = _is_expired_jwt(access_payload)
        refreshable = bool(tokens.get("refresh_token") or tokens.get("refreshToken"))
        return (
            {
                "source": "oauth",
                "access_token": access_token,
                "account_id": account_id,
                "expired": expired,
                "refreshable": refreshable,
            },
            "ok",
        )

    def _read_pi_codex_auth(self) -> dict[str, Any] | None:
        env = self._env()
        pi_dir_env = _str(env.get("PI_CODING_AGENT_DIR"))
        if pi_dir_env and not self._is_isolated_home():
            pi_file = Path(pi_dir_env).expanduser() / "auth.json"
        else:
            pi_file = self.home_dir / ".pi" / "agent" / "auth.json"
        if not pi_file.exists():
            return None
        try:
            raw = json.loads(pi_file.read_text(encoding="utf-8-sig"))
        except Exception:
            return None
        if not isinstance(raw, dict):
            return None
        entry = raw.get("openai-codex")
        if not isinstance(entry, dict):
            return None
        access_token = _str(entry.get("access")) or _str(entry.get("access_token"))
        if not access_token:
            return None
        payload = _decode_jwt_payload(access_token) or {}
        account_id = (
            _str(entry.get("accountId"))
            or _str(entry.get("account_id"))
            or _str(payload.get("https://api.openai.com/auth/account_id"))
            or _str(payload.get("account_id"))
        )
        return {
            "source": "pi:openai-codex",
            "access_token": access_token,
            "account_id": account_id,
            "expired": _is_expired_jwt(payload),
            "refreshable": bool(entry.get("refresh") or entry.get("refresh_token")),
        }

    def _probe_codex_oauth(
        self, cred: dict[str, Any]
    ) -> tuple[str, dict[str, Any] | None, str | None, str | None]:
        """Returns (outcome, quota_dict, error_msg, retry_after).
        outcome in {'quota', 'rejected', 'rate_limited', 'transient'}.
        """
        token = cred["access_token"]
        headers = {
            "Authorization": f"Bearer {token}",
            "Accept": "application/json",
        }
        if cred.get("account_id"):
            headers["ChatGPT-Account-Id"] = cred["account_id"]

        rejected = False
        last_error: str | None = None
        for endpoint in CODEX_USAGE_ENDPOINTS:
            try:
                resp = self._http_get(endpoint, headers=headers, timeout=12.0)
            except Exception as exc:
                last_error = _redact_secret(f"Falha ao consultar cota Codex: {exc}", token)
                continue

            if resp.status_code in {401, 403}:
                rejected = True
                continue
            if resp.status_code == 429:
                return (
                    "rate_limited",
                    None,
                    "API de cota do ChatGPT/Codex em rate limit (429)",
                    _parse_retry_after(resp.headers.get("retry-after")),
                )
            if resp.status_code < 200 or resp.status_code >= 300:
                last_error = f"API Codex retornou HTTP {resp.status_code}"
                continue

            try:
                quota = normalize_codex_usage(resp.json())
            except Exception:
                last_error = "Resposta inválida da API Codex"
                continue
            if quota:
                return "quota", quota, None, None
            last_error = "API Codex não retornou janelas de cota"

        if last_error:
            return "transient", None, last_error, None
        if rejected:
            return "rejected", None, "Sessão Codex rejeitada pela API", None
        return "transient", None, "Cota Codex indisponível", None

    def _resolve_codex_binary(self) -> str | None:
        if self._is_isolated_home():
            local_bins = [
                self.home_dir / ".codex" / ".sandbox-bin" / "codex.exe",
                self.home_dir / ".codex" / ".sandbox-bin" / "codex",
            ]
            for b in local_bins:
                if b.exists():
                    return str(b)
            return None
        return resolve_codex_executable(self.home_dir)

    def _probe_codex_cli_rpc(self) -> tuple[str, dict[str, Any] | None, str | None]:
        """Fallback read-only JSON-RPC probe via `codex -s read-only -a never app-server`.
        Returns (outcome, quota_dict, error_msg) where outcome in {'quota', 'signed_out', 'unavailable'}.
        """
        codex_bin = self._resolve_codex_binary()
        if not codex_bin:
            return "unavailable", None, "Codex CLI não instalado"

        env = build_sanitized_env(self._env())
        env["NO_COLOR"] = "1"
        env["TERM"] = "dumb"

        try:
            proc = subprocess.Popen(
                [codex_bin, "-s", "read-only", "-a", "never", "app-server"],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                text=True,
                encoding="utf-8",
                errors="replace",
                env=env,
                shell=False,
            )
        except Exception as exc:
            return "unavailable", None, f"Falha ao iniciar codex app-server: {exc}"

        try:
            assert proc.stdin is not None and proc.stdout is not None
            responses: dict[int, dict[str, Any]] = {}
            cond = threading.Condition()
            eof = False

            def _read_lines() -> None:
                nonlocal eof
                assert proc.stdout is not None
                for line in proc.stdout:
                    s = line.strip()
                    if not s.startswith("{"):
                        continue
                    try:
                        msg = json.loads(s)
                    except Exception:
                        continue
                    msg_id = msg.get("id")
                    if isinstance(msg_id, int):
                        with cond:
                            responses[msg_id] = msg
                            cond.notify_all()
                with cond:
                    eof = True
                    cond.notify_all()

            def _wait_for(msg_id: int, timeout_s: float) -> dict[str, Any] | None:
                deadline = time.monotonic() + timeout_s
                with cond:
                    while msg_id not in responses and not eof:
                        rem = deadline - time.monotonic()
                        if rem <= 0:
                            break
                        cond.wait(timeout=rem)
                    return responses.get(msg_id)

            t = threading.Thread(target=_read_lines, daemon=True)
            t.start()

            # 1. JSON-RPC initialize handshake first (exact quota-axi protocol order)
            proc.stdin.write(
                json.dumps(
                    {
                        "id": 1,
                        "method": "initialize",
                        "params": {"clientInfo": {"name": "agent-tide", "version": "1"}},
                    }
                )
                + "\n"
            )
            proc.stdin.flush()
            if _wait_for(1, 10.0) is None:
                return "unavailable", None, "Timeout na inicialização do codex app-server"

            # 2. Read account status & rate limits
            proc.stdin.write(json.dumps({"id": 2, "method": "account/read", "params": {}}) + "\n")
            proc.stdin.write(
                json.dumps({"id": 3, "method": "account/rateLimits/read", "params": {}}) + "\n"
            )
            proc.stdin.flush()

            acc_msg = _wait_for(2, 8.0) or {}
            acc_res = acc_msg.get("result")
            if isinstance(acc_res, dict) and "account" in acc_res:
                acc_obj = acc_res.get("account")
                if acc_obj is None:
                    return "signed_out", None, "Codex requer login OAuth (`codex login`)"
                if isinstance(acc_obj, dict):
                    acc_type = _str(acc_obj.get("type"))
                    if acc_type and acc_type != "chatgpt":
                        return "signed_out", None, "Codex autenticado fora de assinatura ChatGPT"

            lim_msg = _wait_for(3, 8.0) or {}
            if lim_msg.get("error"):
                err_obj = lim_msg["error"]
                err_text = (
                    str(err_obj.get("message"))
                    if isinstance(err_obj, dict)
                    else str(err_obj)
                )
                if re.search(r"auth|login|sign.?in", err_text, re.IGNORECASE):
                    return "signed_out", None, "Codex requer login OAuth (`codex login`)"
                return "unavailable", None, err_text

            lim_res = lim_msg.get("result")
            merged = merge_codex_account_and_limits(acc_res, lim_res)
            quota = normalize_codex_usage(merged)
            if not quota:
                return "unavailable", None, "Codex app-server não retornou janelas de cota"
            return "quota", quota, None
        finally:
            try:
                proc.terminate()
                proc.wait(timeout=2.0)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass

    def _fetch_codex_quota(self) -> dict[str, Any]:
        sources_tried: list[str] = []
        tried_account_ids: list[str] = []
        native_rejected = False
        refreshable_expired = False
        final_error = "Cota Codex indisponível"

        # 1. Native `~/.codex/auth.json` OAuth
        native_cred, native_status = self._read_codex_auth_json()
        if native_cred:
            sources_tried.append("oauth")
            if native_cred.get("account_id"):
                tried_account_ids.append(native_cred["account_id"])
            outcome, quota, err_msg, retry_after = self._probe_codex_oauth(native_cred)
            if outcome == "quota" and quota:
                acc_id = native_cred.get("account_id") or quota.get("account_id")
                ctx_id = _sha256(f"codex:{acc_id}") if acc_id else None
                snap = self._success_snapshot(
                    "codex",
                    source="oauth",
                    windows=quota["windows"],
                    refreshed_at=quota["refreshed_at"],
                    sources_tried=sources_tried,
                    plan=quota.get("plan"),
                    credits=quota.get("credits"),
                )
                if ctx_id:
                    self.cache.write("codex", snap, context_id=ctx_id)
                return snap
            if outcome in {"transient", "rate_limited"}:
                ctx_id = (
                    _sha256(f"codex:{native_cred['account_id']}")
                    if native_cred.get("account_id")
                    else None
                )
                if ctx_id:
                    stale = self._stale_from_cache(
                        "codex",
                        error=err_msg or final_error,
                        sources_tried=sources_tried,
                        expected_context_id=ctx_id,
                        retry_after=retry_after,
                    )
                    if stale:
                        return stale
                return self._failure_snapshot(
                    "codex",
                    status="rate_limited" if outcome == "rate_limited" else "unavailable",
                    error=err_msg or final_error,
                    retry_after=retry_after,
                    sources_tried=sources_tried,
                )
            native_rejected = True
            if native_cred.get("expired") and native_cred.get("refreshable"):
                refreshable_expired = True
                final_error = "Token Codex expirado (renovável via `codex`)"
            else:
                final_error = "Codex requer login OAuth (`codex login`)"
        else:
            sources_tried.append("oauth")
            if native_status == "credentials_missing":
                final_error = "Codex requer login OAuth (`codex login`)"

        # 2. Optional Pi `openai-codex` credential fallback
        pi_cred = self._read_pi_codex_auth()
        if pi_cred:
            sources_tried.append("pi:openai-codex")
            if pi_cred.get("account_id"):
                tried_account_ids.append(pi_cred["account_id"])
            outcome, quota, err_msg, retry_after = self._probe_codex_oauth(pi_cred)
            if outcome == "quota" and quota:
                acc_id = pi_cred.get("account_id") or quota.get("account_id")
                ctx_id = _sha256(f"codex:{acc_id}") if acc_id else None
                snap = self._success_snapshot(
                    "codex",
                    source="pi:openai-codex",
                    windows=quota["windows"],
                    refreshed_at=quota["refreshed_at"],
                    sources_tried=sources_tried,
                    plan=quota.get("plan"),
                    credits=quota.get("credits"),
                )
                if ctx_id:
                    self.cache.write("codex", snap, context_id=ctx_id)
                return snap
            if outcome in {"transient", "rate_limited"}:
                ctx_id = (
                    _sha256(f"codex:{pi_cred['account_id']}")
                    if pi_cred.get("account_id")
                    else None
                )
                if ctx_id:
                    stale = self._stale_from_cache(
                        "codex",
                        error=err_msg or final_error,
                        sources_tried=sources_tried,
                        expected_context_id=ctx_id,
                        retry_after=retry_after,
                    )
                    if stale:
                        return stale
                return self._failure_snapshot(
                    "codex",
                    status="rate_limited" if outcome == "rate_limited" else "unavailable",
                    error=err_msg or final_error,
                    retry_after=retry_after,
                    sources_tried=sources_tried,
                )

        # 3. CLI JSON-RPC fallback (`codex -s read-only -a never app-server`)
        sources_tried.append("cli-rpc")
        rpc_outcome, rpc_quota, rpc_err = self._probe_codex_cli_rpc()
        if rpc_outcome == "quota" and rpc_quota:
            acc_id = rpc_quota.get("account_id") or (
                tried_account_ids[0] if tried_account_ids else None
            )
            ctx_id = _sha256(f"codex:{acc_id}") if acc_id else None
            snap = self._success_snapshot(
                "codex",
                source="cli-rpc",
                windows=rpc_quota["windows"],
                refreshed_at=rpc_quota["refreshed_at"],
                sources_tried=sources_tried,
                plan=rpc_quota.get("plan"),
                credits=rpc_quota.get("credits"),
            )
            if ctx_id:
                self.cache.write("codex", snap, context_id=ctx_id)
            return snap

        if rpc_outcome == "signed_out":
            for acc_id in tried_account_ids:
                self.cache.retire("codex", context_id=_sha256(f"codex:{acc_id}"))
            if not tried_account_ids:
                self.cache.retire("codex")
            return self._failure_snapshot(
                "codex",
                status="auth_required",
                auth_status="unusable",
                error=rpc_err or "Codex requer login OAuth (`codex login`)",
                sources_tried=sources_tried,
                remedy_command="codex login",
            )

        # Soft expiry or transient fallback to verified account cache
        for acc_id in tried_account_ids:
            stale = self._stale_from_cache(
                "codex",
                error=final_error,
                sources_tried=sources_tried,
                expected_context_id=_sha256(f"codex:{acc_id}"),
                auth_status="expired_refreshable" if refreshable_expired else None,
            )
            if stale:
                return stale

        if refreshable_expired:
            return self._failure_snapshot(
                "codex",
                status="unavailable",
                auth_status="expired_refreshable",
                error=final_error,
                sources_tried=sources_tried,
                remedy_command="codex login",
            )

        status = "auth_required" if (native_rejected or native_status == "credentials_missing") else "unavailable"
        return self._failure_snapshot(
            "codex",
            status=status,
            auth_status="unusable" if status == "auth_required" else None,
            error=rpc_err if status == "unavailable" and rpc_err else final_error,
            sources_tried=sources_tried,
            remedy_command="codex login" if status == "auth_required" else None,
        )
