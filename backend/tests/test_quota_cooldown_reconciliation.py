"""Regression tests for quota-aware cooldowns, auto-reconciliation, and rate-limit detection."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import Mock

from fastapi.testclient import TestClient

from backend.app import create_app
from backend.db.store import StateStore
from backend.orchestrator.adapters.base import AdapterResult, detect_rate_limit
from backend.orchestrator.cooldown import (
    COOLDOWN_RESET_BUFFER_SECONDS,
    TRANSIENT_RATE_LIMIT_COOLDOWN_SECONDS,
    parse_rate_limit_reset_at,
)
from backend.orchestrator.engine import OrchestratorEngine
from backend.orchestrator.quota_service import apply_quota_semantics


def _codex_quota(
    *,
    five_hour_rem: float,
    weekly_rem: float,
    five_hour_resets_at: datetime,
    weekly_resets_at: datetime,
    refreshed_at: datetime,
) -> dict:
    raw = {
        "provider": "codex",
        "status": "fresh",
        "stale": False,
        "source": "oauth",
        "plan": "plus",
        "refreshed_at": refreshed_at.isoformat().replace("+00:00", "Z"),
        "windows": [
            {
                "id": "five_hour",
                "label": "Sessão · 5h",
                "group": "primary",
                "kind": "session",
                "percent_used": round(100.0 - five_hour_rem, 1),
                "percent_remaining": five_hour_rem,
                "resets_at": five_hour_resets_at.isoformat().replace("+00:00", "Z"),
                "window_seconds": 18000,
            },
            {
                "id": "weekly",
                "label": "Semanal · 7d",
                "group": "primary",
                "kind": "weekly",
                "percent_used": round(100.0 - weekly_rem, 1),
                "percent_remaining": weekly_rem,
                "resets_at": weekly_resets_at.isoformat().replace("+00:00", "Z"),
                "window_seconds": 604800,
            },
        ],
        "credits": {"remaining": 0.0, "unlimited": False, "unit": "credits"},
        "sources_tried": ["oauth"],
    }
    return apply_quota_semantics("codex", raw, generated_at=refreshed_at)


def _set_raw_cooldown(
    store: StateStore,
    provider: str,
    *,
    cooldown_until: datetime,
    updated_at: datetime,
    reason: str = "You’ve hit your usage limit.",
) -> None:
    with store.connect() as conn:
        conn.execute(
            """
            INSERT INTO provider_cooldowns (
                provider, status, cooldown_until, reason, last_checked_at, updated_at
            ) VALUES (?, 'cooldown', ?, ?, ?, ?)
            ON CONFLICT(provider) DO UPDATE SET
                status = 'cooldown',
                cooldown_until = excluded.cooldown_until,
                reason = excluded.reason,
                last_checked_at = excluded.last_checked_at,
                updated_at = excluded.updated_at
            """,
            (
                provider,
                cooldown_until.isoformat(),
                reason,
                updated_at.isoformat(),
                updated_at.isoformat(),
            ),
        )


def _build_env(tmp_path: Path, monkeypatch):
    store = StateStore(db_path=tmp_path / "reconcile.db")
    engine = OrchestratorEngine(store=store, home_dir=tmp_path)
    engine.set_provider_order(["codex", "gemini", "claude"])
    monkeypatch.setattr(
        engine,
        "_provider_preflight",
        lambda provider, refresh=False: {
            "provider": provider,
            "display_name": {"codex": "ChatGPT", "gemini": "Gemini", "claude": "Claude"}[provider],
            "subscription_label": provider,
            "installed": True,
            "authenticated": True,
            "status": "ready",
            "reason": "",
            "executable": provider,
            "install_command": "",
            "login_command": "",
            "login_notes": "",
            "economy": {},
            "models": {},
            "efforts": {},
            "profiles": {},
            "available_models": [],
            "supported_efforts": [],
            "extra": {},
        },
    )
    app = create_app(store=store, engine=engine)
    monkeypatch.setattr(app.state.chats, "_get_lightweight_chat_cwd", lambda: tmp_path)
    return TestClient(app), store, engine


def test_stale_codex_cooldown_auto_unlocks_before_chat_when_official_quota_has_limit(
    tmp_path: Path, monkeypatch
):
    """Exact replay of the reported bug: stale 5h cooldown while ChatGPT OAuth shows 100% 5h / 84% 7d."""
    client, store, engine = _build_env(tmp_path, monkeypatch)
    now = datetime.now(timezone.utc)
    _set_raw_cooldown(
        store,
        "codex",
        cooldown_until=now + timedelta(minutes=14),
        updated_at=now - timedelta(hours=4, minutes=46),
        reason="You’ve hit your usage limit. Upgrade to Pro",
    )
    fresh_snap = _codex_quota(
        five_hour_rem=100.0,
        weekly_rem=84.0,
        five_hour_resets_at=now + timedelta(hours=5),
        weekly_resets_at=now + timedelta(days=6),
        refreshed_at=now,
    )
    monkeypatch.setattr(
        engine.quota,
        "get_quota",
        lambda provider, force_refresh=False: fresh_snap
        if provider == "codex"
        else {"provider": provider, "status": "unavailable", "stale": False, "windows": []},
    )

    codex_mock = Mock(
        return_value=AdapterResult(
            True, "codex", "gpt-6-luna", effort="medium", output_text="Oi! Tudo certo por aqui.", session_id="codex-ok"
        )
    )
    gemini_mock = Mock(
        return_value=AdapterResult(
            True, "gemini", "gemini-4-neon-xhigh", effort="xhigh", output_text="Fallback indevido"
        )
    )
    monkeypatch.setattr(engine.adapters["codex"], "invoke", codex_mock)
    monkeypatch.setattr(engine.adapters["gemini"], "invoke", gemini_mock)

    tid = client.post(
        "/api/chats", json={"provider": "codex", "model": "gpt-6-luna", "effort": "medium", "dry_run": False}
    ).json()["thread"]["id"]
    resp = client.post(f"/api/chats/{tid}/messages", json={"content": "oi"})
    assert resp.status_code == 200
    data = resp.json()

    assert codex_mock.call_count == 1
    assert gemini_mock.call_count == 0
    assert data["thread"]["provider"] == "codex"
    assert data["messages"][-1]["provider"] == "codex"
    assert data["messages"][-1]["content"] == "Oi! Tudo certo por aqui."
    assert engine.cooldown.get_state("codex")["status"] == "ready"


def test_list_providers_status_auto_unlocks_stale_cooldown_and_tightens_overlong_exhaustion(
    tmp_path: Path, monkeypatch
):
    _, store, engine = _build_env(tmp_path, monkeypatch)
    now = datetime.now(timezone.utc)

    # 1. Exhausted 5h window resetting in 12 minutes -> overlong 5h cooldown must tighten to ~12m15s.
    _set_raw_cooldown(
        store,
        "codex",
        cooldown_until=now + timedelta(hours=5),
        updated_at=now - timedelta(minutes=2),
    )
    exhausted_reset = now + timedelta(minutes=12)
    exhausted_snap = _codex_quota(
        five_hour_rem=0.0,
        weekly_rem=84.0,
        five_hour_resets_at=exhausted_reset,
        weekly_resets_at=now + timedelta(days=6),
        refreshed_at=now,
    )
    monkeypatch.setattr(
        engine.quota,
        "get_all_quotas",
        lambda providers, force_refresh=False: {"codex": exhausted_snap},
    )

    items = engine.list_providers_status(refresh=False, include_quota=True)
    codex_item = next(p for p in items if p["provider"] == "codex")
    assert codex_item["status"] == "cooldown"
    assert 11 * 60 <= codex_item["remaining_seconds"] <= 13 * 60

    # 2. Window resets -> fresh quota reports 100% 5h / 84% 7d -> immediately auto-unlocks!
    recovered_snap = _codex_quota(
        five_hour_rem=100.0,
        weekly_rem=84.0,
        five_hour_resets_at=now + timedelta(hours=5),
        weekly_resets_at=now + timedelta(days=6),
        refreshed_at=now + timedelta(seconds=5),
    )
    monkeypatch.setattr(
        engine.quota,
        "get_all_quotas",
        lambda providers, force_refresh=False: {"codex": recovered_snap},
    )
    items_after = engine.list_providers_status(refresh=False, include_quota=True)
    codex_after = next(p for p in items_after if p["provider"] == "codex")
    assert codex_after["status"] == "ready"
    assert codex_after["remaining_seconds"] == 0


def test_record_rate_limit_uses_real_quota_reset_instead_of_blind_5h(tmp_path: Path, monkeypatch):
    _, _, engine = _build_env(tmp_path, monkeypatch)
    now = datetime.now(timezone.utc)
    reset_5h = now + timedelta(minutes=18)
    reset_7d = now + timedelta(days=3)

    # Only 5h exhausted -> cooldown matches 5h reset (~18m15s), NOT 5h.
    snap_5h = _codex_quota(
        five_hour_rem=0.0,
        weekly_rem=84.0,
        five_hour_resets_at=reset_5h,
        weekly_resets_at=reset_7d,
        refreshed_at=now,
    )
    monkeypatch.setattr(engine.quota, "get_quota", lambda p, force_refresh=False: snap_5h)
    cd = engine.record_rate_limit("codex", "You’ve hit your usage limit.", dry_run=False)
    assert cd["source"] == "quota_reset"
    assert cd["transient"] is False
    assert 17 * 60 <= cd["remaining_seconds"] <= 19 * 60 + COOLDOWN_RESET_BUFFER_SECONDS

    # Both 5h and weekly exhausted -> cooldown uses the latest exhausted reset (weekly).
    snap_both = _codex_quota(
        five_hour_rem=0.0,
        weekly_rem=0.0,
        five_hour_resets_at=reset_5h,
        weekly_resets_at=reset_7d,
        refreshed_at=now,
    )
    monkeypatch.setattr(engine.quota, "get_quota", lambda p, force_refresh=False: snap_both)
    cd_both = engine.record_rate_limit("codex", "You’ve hit your usage limit.", dry_run=False)
    assert cd_both["source"] == "quota_reset"
    assert cd_both["remaining_seconds"] > 2 * 86400


def test_transient_429_when_official_quota_is_available_uses_short_cooldown_and_honest_event(
    tmp_path: Path, monkeypatch
):
    client, _, engine = _build_env(tmp_path, monkeypatch)
    now = datetime.now(timezone.utc)
    available_snap = _codex_quota(
        five_hour_rem=100.0,
        weekly_rem=84.0,
        five_hour_resets_at=now + timedelta(hours=5),
        weekly_resets_at=now + timedelta(days=6),
        refreshed_at=now,
    )
    monkeypatch.setattr(engine.quota, "get_quota", lambda p, force_refresh=False: available_snap)

    published: list[dict] = []
    orig_publish = engine.bus.publish
    monkeypatch.setattr(engine.bus, "publish", lambda ev: (published.append(ev), orig_publish(ev))[1])

    monkeypatch.setattr(
        engine.adapters["codex"],
        "invoke",
        Mock(return_value=AdapterResult(False, "codex", "gpt-6-luna", rate_limited=True, rate_limit_reason="HTTP 429 Too Many Requests")),
    )
    monkeypatch.setattr(
        engine.adapters["gemini"],
        "invoke",
        Mock(return_value=AdapterResult(True, "gemini", "gemini-4-neon-xhigh", output_text="Feito no Gemini.")),
    )

    tid = client.post(
        "/api/chats", json={"provider": "codex", "model": "gpt-6-luna", "dry_run": False}
    ).json()["thread"]["id"]
    resp = client.post(f"/api/chats/{tid}/messages", json={"content": "teste"})
    assert resp.status_code == 200

    cd = engine.cooldown.get_state("codex")
    assert cd["status"] == "cooldown"
    assert 1 <= cd["remaining_seconds"] <= TRANSIENT_RATE_LIMIT_COOLDOWN_SECONDS + 5

    failover = next(e for e in published if e["event_type"] == "tide.failover")
    assert failover["payload"]["reason_kind"] == "transient_rate_limit"

    # Explicit user quota refresh with a newer timestamp unlocks immediately.
    newer_snap = _codex_quota(
        five_hour_rem=100.0,
        weekly_rem=84.0,
        five_hour_resets_at=now + timedelta(hours=5),
        weekly_resets_at=now + timedelta(days=6),
        refreshed_at=datetime.now(timezone.utc) + timedelta(seconds=1),
    )
    monkeypatch.setattr(engine.quota, "get_quota", lambda p, force_refresh=False: newer_snap)
    monkeypatch.setattr(engine.quota, "get_all_quotas", lambda ps, force_refresh=False: {"codex": newer_snap})
    refreshed = engine.refresh_quotas("codex")
    assert next(p for p in refreshed if p["provider"] == "codex")["status"] == "ready"


def test_manual_failover_cooldown_is_not_auto_unlocked_by_quota(tmp_path: Path, monkeypatch):
    _, _, engine = _build_env(tmp_path, monkeypatch)
    now = datetime.now(timezone.utc)
    engine.cooldown.trigger_cooldown("codex", "Failover manual acionado pelo usuário")

    fresh_snap = _codex_quota(
        five_hour_rem=100.0,
        weekly_rem=95.0,
        five_hour_resets_at=now + timedelta(hours=5),
        weekly_resets_at=now + timedelta(days=6),
        refreshed_at=now + timedelta(minutes=10),
    )
    monkeypatch.setattr(engine.quota, "get_all_quotas", lambda ps, force_refresh=False: {"codex": fresh_snap})
    items = engine.list_providers_status(refresh=False, include_quota=True)
    codex_item = next(p for p in items if p["provider"] == "codex")
    assert codex_item["status"] == "cooldown"


def test_skipping_unauthenticated_provider_emits_auth_required_not_quota_exhausted(
    tmp_path: Path, monkeypatch
):
    client, _, engine = _build_env(tmp_path, monkeypatch)
    orig_preflight = engine._provider_preflight
    monkeypatch.setattr(
        engine,
        "_provider_preflight",
        lambda p, refresh=False: {
            **orig_preflight(p, refresh=refresh),
            "authenticated": p != "codex",
            "reason": "Faça login com `codex login`" if p == "codex" else "",
        },
    )
    published: list[dict] = []
    orig_publish = engine.bus.publish
    monkeypatch.setattr(engine.bus, "publish", lambda ev: (published.append(ev), orig_publish(ev))[1])
    monkeypatch.setattr(
        engine.adapters["gemini"],
        "invoke",
        Mock(return_value=AdapterResult(True, "gemini", "gemini-4-neon-xhigh", output_text="Ok.")),
    )

    tid = client.post("/api/chats", json={"provider": "codex", "dry_run": False}).json()["thread"]["id"]
    resp = client.post(f"/api/chats/{tid}/messages", json={"content": "oi"})
    assert resp.status_code == 200
    failover = next(e for e in published if e["event_type"] == "tide.failover")
    assert failover["payload"]["reason_kind"] == "auth_required"
    assert "codex login" in failover["payload"]["reason"]


def test_parse_rate_limit_reset_at_and_fallback_when_quota_api_unavailable(tmp_path: Path, monkeypatch):
    ref = datetime(2026, 12, 3, 0, 0, 0, tzinfo=timezone.utc)
    assert parse_rate_limit_reset_at("You've hit your usage limit. Try again in 14 minutes.", now=ref) == ref + timedelta(minutes=14)
    assert parse_rate_limit_reset_at("Rate limit reached, retry after 1h 30m", now=ref) == ref + timedelta(hours=1, minutes=30)
    assert parse_rate_limit_reset_at("Quota exhausted until 2026-12-03T02:15:00Z", now=ref) == datetime(2026, 12, 3, 2, 15, 0, tzinfo=timezone.utc)
    # Must NOT misparse "5-hour limit" as a 5h relative duration cue
    assert parse_rate_limit_reset_at("You hit your 5-hour limit.", now=ref) is None

    _, _, engine = _build_env(tmp_path, monkeypatch)
    monkeypatch.setattr(
        engine.quota,
        "get_quota",
        lambda p, force_refresh=False: {"provider": p, "status": "unavailable", "stale": False, "windows": []},
    )
    cd = engine.record_rate_limit(
        "codex", "You’ve hit your usage limit. Try again in 14 minutes.", dry_run=False
    )
    assert cd["source"] == "error_hint"
    assert 13 * 60 <= cd["remaining_seconds"] <= 15 * 60

    cd_overload = engine.record_rate_limit("codex", "overloaded_error: please retry", dry_run=False)
    assert cd_overload["transient"] is True
    assert 1 <= cd_overload["remaining_seconds"] <= TRANSIENT_RATE_LIMIT_COOLDOWN_SECONDS + 5


def test_detect_rate_limit_avoids_false_positives_and_preserves_reset_hint():
    # 1. Recovered Codex reconnect error + successful turn -> NOT rate limited
    recovered_codex = "\n".join([
        '{"type":"thread.started","thread_id":"t1"}',
        '{"type":"error","message":"Reconnecting... 1/5 (HTTP 429 Too Many Requests)"}',
        '{"type":"item.completed","item":{"type":"agent_message","text":"Resposta final."}}',
        '{"type":"turn.completed"}',
    ])
    assert detect_rate_limit(recovered_codex, "WARN 429 transient retry", 0) == (False, "")

    # 2. Successful Gemini turn with noisy tool stderr -> NOT rate limited
    ok_gemini = '{"event":"result","result":{"status":"SUCCESS","response":"Tudo pronto."}}'
    assert detect_rate_limit(ok_gemini, "tool stderr: HTTP 429 on external API", 0) == (False, "")

    # 3. Non-HTTP number 429 or bare "5-hour" in unrelated crash stderr -> NOT rate limited
    assert detect_rate_limit("", "Traceback: File app.py, line 429 in run\nValueError: bad input", 1) == (False, "")
    assert detect_rate_limit("", "Build failed after 5-hour job due to OOM", 1) == (False, "")

    # 4. Real Codex usage-limit JSON -> detected AND preserves full reset hint at end of sentence!
    codex_limit = "\n".join([
        '{"type":"thread.started","thread_id":"t2"}',
        '{"type":"error","message":"You’ve hit your usage limit. Upgrade to Pro (https://chatgpt.com/explore/pro), visit https://chatgpt.com/settings/usage to purchase more credits or try again in 14 minutes."}',
        '{"type":"turn.failed","error":{"message":"You’ve hit your usage limit."}}',
    ])
    hit, reason = detect_rate_limit(codex_limit, "", 1)
    assert hit is True
    assert "try again in 14 minutes" in reason
