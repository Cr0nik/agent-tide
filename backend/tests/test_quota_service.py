"""Comprehensive tests for real subscription quota tracking across Gemini, Claude, and Codex."""

from __future__ import annotations

import base64
import json
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import httpx
from fastapi.testclient import TestClient

from backend.app import create_app
from backend.db.store import StateStore
from backend.orchestrator.adapters.mock_cli import MockCLIAdapter
from backend.orchestrator.engine import OrchestratorEngine
from backend.orchestrator.quota_service import (
    QuotaService,
    apply_quota_semantics,
    compute_effective_runway,
    compute_window_pace,
    merge_codex_account_and_limits,
    normalize_agy_print_usage,
    normalize_claude_api_usage,
    normalize_codex_usage,
)


def _iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def _make_jwt(payload: dict[str, Any]) -> str:
    header = base64.urlsafe_b64encode(b'{"alg":"none"}').rstrip(b"=").decode()
    body = base64.urlsafe_b64encode(json.dumps(payload).encode()).rstrip(b"=").decode()
    return f"{header}.{body}.sig"


def _fake_response(
    status_code: int,
    json_data: Any = None,
    *,
    headers: dict[str, str] | None = None,
) -> httpx.Response:
    req = httpx.Request("GET", "https://example.test")
    return httpx.Response(
        status_code=status_code,
        json=json_data if json_data is not None else {},
        headers=headers or {},
        request=req,
    )


def test_agy_normalization_epoch_zero_and_semantics() -> None:
    now = datetime(2026, 11, 30, 11, 30, 0, tzinfo=timezone.utc)
    raw = {
        "status": "SUCCESS",
        "command": {
            "name": "usage",
            "data": {
                "groups": [
                    {
                        "name": "Gemini Models",
                        "buckets": [
                            {
                                "id": "gemini-weekly",
                                "window": "weekly",
                                "remaining_fraction": 0.49,
                                "reset_time": _iso(now + timedelta(days=3, hours=6)),
                            },
                            {
                                "id": "gemini-5h",
                                "window": "5h",
                                "remaining_fraction": 0.25,
                                "reset_time": _iso(now + timedelta(hours=2, minutes=30)),
                            },
                        ],
                    },
                    {
                        "name": "Claude and GPT models",
                        "buckets": [
                            {
                                "id": "3p-weekly",
                                "window": "weekly",
                                "remaining_fraction": 1.0,
                                "reset_time": "1970-01-01T00:00:00Z",
                            },
                            {
                                "id": "3p-5h",
                                "window": "5h",
                                "remaining_fraction": 1.0,
                                "reset_time": "1970-01-01T00:00:00Z",
                            },
                        ],
                    },
                ]
            },
        },
    }
    parsed = normalize_agy_print_usage(raw)
    assert parsed is not None
    assert len(parsed["windows"]) == 4

    snap = apply_quota_semantics(
        "gemini",
        {
            "provider": "gemini",
            "status": "fresh",
            "stale": False,
            "source": "cli",
            "windows": parsed["windows"],
            "refreshed_at": _iso(now),
        },
        generated_at=now,
    )
    # Epoch-0 reset on unused 3p pool MUST NOT mark Gemini stale!
    assert snap["status"] == "fresh"
    assert snap["stale"] is False
    assert snap["primary_percent_remaining"] == 25.0
    assert snap["primary_percent_used"] == 75.0
    assert snap["primary_limiting_window_id"] == "gemini_5h"
    assert snap["primary_runway"]["status"] == "projected_exhaustion"

    w_3p = next(w for w in snap["windows"] if w["id"] == "claude_gpt_5h")
    assert w_3p["resets_at"] is None
    assert w_3p["group"] == "secondary"


def test_agy_past_reset_marks_stale() -> None:
    now = datetime(2026, 11, 30, 12, 0, 0, tzinfo=timezone.utc)
    snap = apply_quota_semantics(
        "gemini",
        {
            "provider": "gemini",
            "status": "fresh",
            "stale": False,
            "source": "cli",
            "windows": [
                {
                    "id": "gemini_5h",
                    "label": "Gemini · 5h",
                    "group": "primary",
                    "kind": "session",
                    "percent_remaining": 40.0,
                    "percent_used": 60.0,
                    "resets_at": _iso(now - timedelta(minutes=5)),
                    "window_seconds": 18000,
                }
            ],
            "refreshed_at": _iso(now - timedelta(minutes=10)),
        },
        generated_at=now,
    )
    assert snap["stale"] is True
    assert snap["status"] == "stale"


def test_claude_scoped_limits_extra_usage_and_soft_expiry_cache(tmp_path: Path) -> None:
    home = tmp_path / "home"
    claude_dir = home / ".claude"
    claude_dir.mkdir(parents=True)
    secret_token = "sk-ant-oat01-super-secret-token-value-123456"
    future_ms = int((datetime.now(timezone.utc) + timedelta(hours=2)).timestamp() * 1000)
    cred_file = claude_dir / ".credentials.json"
    cred_file.write_text(
        json.dumps(
            {
                "claudeAiOauth": {
                    "accessToken": secret_token,
                    "refreshToken": "sk-ant-ort01-never-touch-this",
                    "expiresAt": future_ms,
                    "subscriptionType": "max",
                }
            }
        ),
        encoding="utf-8",
    )

    now = datetime.now(timezone.utc)
    usage_payload = {
        "limits": [
            {
                "group": "session",
                "percent": 30,
                "resets_at": _iso(now + timedelta(hours=3)),
            },
            {
                "group": "weekly",
                "percent": 65,
                "resets_at": _iso(now + timedelta(days=4)),
            },
            {
                "percent": 80,
                "resets_at": _iso(now + timedelta(days=4)),
                "scope": {"model": {"id": "fable", "display_name": "Claude Fable"}},
            },
        ],
        "extra_usage": {
            "is_enabled": True,
            "monthly_limit": 5000,
            "used_credits": 1250,
            "decimal_places": 2,
        },
    }

    calls: list[str] = []

    def fake_get(url: str, **kwargs: Any) -> httpx.Response:
        calls.append(url)
        assert kwargs["headers"]["Authorization"] == f"Bearer {secret_token}"
        assert kwargs["headers"]["anthropic-beta"] == "oauth-2025-04-20"
        return _fake_response(200, usage_payload)

    cache_path = tmp_path / "quota_cache.json"
    qs = QuotaService(
        home_dir=home,
        cache_path=cache_path,
        fresh_ttl_seconds=0,
        http_get=fake_get,
        env={},
    )
    snap = qs.get_quota("claude", force_refresh=True)
    assert snap["status"] == "fresh"
    assert snap["plan"] == "max"
    assert snap["primary_percent_remaining"] == 35.0
    assert snap["primary_limiting_window_id"] == "seven_day"
    assert any(w["id"] == "model:fable" and w["percent_remaining"] == 20.0 for w in snap["windows"])
    extra = next(w for w in snap["windows"] if w["id"] == "extra_usage")
    assert extra["spent_usd"] == 12.5
    assert extra["limit_usd"] == 50.0

    # Disk cache must NEVER contain any secret token!
    cache_text = cache_path.read_text(encoding="utf-8")
    assert secret_token not in cache_text
    assert "sk-ant-ort01-never-touch-this" not in cache_text

    # Now simulate stored-expired + refreshable token rejected with 401 -> soft expiry preserves cache!
    past_ms = int((datetime.now(timezone.utc) - timedelta(minutes=10)).timestamp() * 1000)
    cred_file.write_text(
        json.dumps(
            {
                "claudeAiOauth": {
                    "accessToken": secret_token,
                    "refreshToken": "sk-ant-ort01-never-touch-this",
                    "expiresAt": past_ms,
                    "subscriptionType": "max",
                }
            }
        ),
        encoding="utf-8",
    )

    qs_expired = QuotaService(
        home_dir=home,
        cache_path=cache_path,
        fresh_ttl_seconds=0,
        http_get=lambda url, **kw: _fake_response(401, {"error": "unauthorized"}),
        env={},
    )
    stale_snap = qs_expired.get_quota("claude", force_refresh=True)
    assert stale_snap["status"] == "stale"
    assert stale_snap["stale"] is True
    assert stale_snap["auth_status"] == "expired_refreshable"
    assert stale_snap["remedy_command"] == "claude doctor"
    assert len(stale_snap["windows"]) >= 2


def test_claude_env_token_never_uses_cache_and_detects_profile_scope_denial(tmp_path: Path) -> None:
    home = tmp_path / "home"
    home.mkdir()
    qs = QuotaService(
        home_dir=home,
        cache_path=tmp_path / "quota_cache.json",
        fresh_ttl_seconds=0,
        http_get=lambda url, **kw: _fake_response(
            403,
            {
                "error": {
                    "type": "permission_error",
                    "message": "OAuth token does not meet scope requirement user:profile.",
                }
            },
        ),
        env={"CLAUDE_CODE_OAUTH_TOKEN": "env-token-abc123456"},
    )
    snap = qs.get_quota("claude", force_refresh=True)
    assert snap["status"] == "unavailable"
    assert snap["auth_status"] == "usable"
    assert "user:profile" in (snap["error"] or "")


def test_codex_http_oauth_expired_id_token_and_bound_conflict(tmp_path: Path) -> None:
    home = tmp_path / "home"
    codex_dir = home / ".codex"
    codex_dir.mkdir(parents=True)

    now = datetime.now(timezone.utc)
    # Expired id_token MUST NOT skip valid access_token!
    expired_id_jwt = _make_jwt(
        {
            "exp": int((now - timedelta(hours=2)).timestamp()),
            "https://api.openai.com/auth/account_id": "acct-codex-999",
        }
    )
    valid_access_jwt = _make_jwt(
        {"exp": int((now + timedelta(hours=2)).timestamp())}
    )
    (codex_dir / "auth.json").write_text(
        json.dumps(
            {
                "tokens": {
                    "access_token": valid_access_jwt,
                    "id_token": expired_id_jwt,
                    "refresh_token": "rt-secret-do-not-cache",
                }
            }
        ),
        encoding="utf-8",
    )

    # Base weekly exhausted (100% used -> 0% remaining), while named model still has 60% remaining!
    codex_payload = {
        "plan_type": "pro",
        "account_id": "acct-codex-999",
        "rate_limit": {
            "primary_window": {
                "used_percent": 40,
                "limit_window_seconds": 18000,
                "reset_at": int((now + timedelta(hours=3)).timestamp()),
            },
            "secondary_window": {
                "used_percent": 100,
                "limit_window_seconds": 604800,
                "reset_at": int((now + timedelta(days=3)).timestamp()),
            },
        },
        "additional_rate_limits": [
            {
                "metered_feature": "gpt-5.6-terra",
                "limit_name": "GPT-5.6 Terra",
                "rate_limit": {
                    "primary_window": {
                        "used_percent": 40,
                        "limit_window_seconds": 18000,
                        "reset_at": int((now + timedelta(hours=3)).timestamp()),
                    }
                },
            }
        ],
        "credits": {"balance": 12.5, "unlimited": False},
    }

    seen_headers: dict[str, str] = {}

    def fake_get(url: str, **kwargs: Any) -> httpx.Response:
        seen_headers.update(kwargs["headers"])
        return _fake_response(200, codex_payload)

    cache_path = tmp_path / "quota_cache.json"
    qs = QuotaService(
        home_dir=home,
        cache_path=cache_path,
        fresh_ttl_seconds=0,
        http_get=fake_get,
        env={},
    )
    snap = qs.get_quota("codex", force_refresh=True)
    assert snap["status"] == "fresh"
    assert snap["source"] == "oauth"
    assert snap["plan"] == "pro"
    assert seen_headers.get("ChatGPT-Account-Id") == "acct-codex-999"
    assert snap["primary_percent_remaining"] == 0.0
    assert snap["credits"]["remaining"] == 12.5

    # Bound conflict on model scope when inherited weekly is 0% while model window is 60% remaining
    model_avail = next(
        ea for ea in snap["effective_availability"] if ea["scope"] == "model:gpt-5.6-terra"
    )
    assert model_avail["status"] == "unknown"
    assert model_avail["bound_conflict"]["exhausted_window_ids"] == ["weekly"]
    assert model_avail["bound_conflict"]["live_window_ids"] == ["model:gpt-5.6-terra:5h"]

    # 429 rate limit serves stale cache scoped to same account_id
    qs_429 = QuotaService(
        home_dir=home,
        cache_path=cache_path,
        fresh_ttl_seconds=0,
        http_get=lambda url, **kw: _fake_response(429, headers={"Retry-After": "120"}),
        env={},
    )
    stale = qs_429.get_quota("codex", force_refresh=True)
    assert stale["status"] == "stale"
    assert stale["stale"] is True
    assert stale["retry_after"] is not None


def test_codex_rpc_camel_case_normalization() -> None:
    now = datetime.now(timezone.utc)
    merged = merge_codex_account_and_limits(
        {"account": {"type": "chatgpt", "planType": "plus", "accountId": "acc-rpc-1"}},
        {
            "rateLimits": {
                "primary": {
                    "usedPercent": 22,
                    "windowDurationMins": 300,
                    "resetsAt": int((now + timedelta(hours=4)).timestamp()),
                },
                "secondary": {
                    "usedPercent": 15,
                    "windowDurationMins": 10080,
                    "resetsAt": int((now + timedelta(days=6)).timestamp()),
                },
            }
        },
    )
    parsed = normalize_codex_usage(merged)
    assert parsed is not None
    assert parsed["plan"] == "plus"
    assert parsed["account_id"] == "acc-rpc-1"
    by_id = {w["id"]: w for w in parsed["windows"]}
    assert by_id["five_hour"]["percent_remaining"] == 78.0
    assert by_id["weekly"]["percent_remaining"] == 85.0


def test_pace_and_runway_through_reset_vs_projected_exhaustion() -> None:
    now = datetime(2026, 11, 30, 12, 0, 0, tzinfo=timezone.utc)
    # 50% elapsed, only 20% used -> 80% remaining -> behind clock -> through_reset!
    w_calm = {
        "id": "five_hour",
        "percent_used": 20.0,
        "percent_remaining": 80.0,
        "resets_at": _iso(now + timedelta(hours=2, minutes=30)),
        "window_seconds": 18000,
    }
    w_calm["pace"] = compute_window_pace(w_calm, now)
    assert w_calm["pace"]["status"] == "behind"
    assert w_calm["pace"]["reserve_percent_points"] == 30.0
    assert compute_effective_runway([w_calm], now)["status"] == "through_reset"

    # 50% elapsed, 75% used -> 25% remaining -> ahead of clock -> projected_exhaustion!
    w_hot = {
        "id": "five_hour",
        "percent_used": 75.0,
        "percent_remaining": 25.0,
        "resets_at": _iso(now + timedelta(hours=2, minutes=30)),
        "window_seconds": 18000,
    }
    w_hot["pace"] = compute_window_pace(w_hot, now)
    assert w_hot["pace"]["status"] == "ahead"
    assert w_hot["pace"]["burn_multiple"] == 1.5
    runway = compute_effective_runway([w_hot], now)
    assert runway["status"] == "projected_exhaustion"
    assert runway["usable_runway_seconds"] == 3000  # 50 minutes


def test_api_usage_refresh_and_providers_expose_real_quota(tmp_path: Path) -> None:
    home = tmp_path / "home"
    (home / ".gemini" / "bin").mkdir(parents=True)
    agy_stub = home / ".gemini" / "bin" / ("agy.exe" if Path.home().drive else "agy")
    agy_stub.write_text("stub", encoding="utf-8")

    now = datetime.now(timezone.utc)
    fake_agy_stdout = json.dumps(
        {
            "status": "SUCCESS",
            "command": {
                "name": "usage",
                "data": {
                    "groups": [
                        {
                            "name": "Gemini Models",
                            "buckets": [
                                {
                                    "id": "gemini-5h",
                                    "window": "5h",
                                    "remaining_fraction": 0.62,
                                    "reset_time": _iso(now + timedelta(hours=3)),
                                },
                                {
                                    "id": "gemini-weekly",
                                    "window": "weekly",
                                    "remaining_fraction": 0.81,
                                    "reset_time": _iso(now + timedelta(days=5)),
                                },
                            ],
                        }
                    ]
                },
            },
        }
    )

    def fake_run(cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(cmd, 0, stdout=fake_agy_stdout, stderr="")

    qs = QuotaService(
        home_dir=home,
        cache_path=tmp_path / "quota_cache.json",
        fresh_ttl_seconds=60,
        subprocess_run=fake_run,
        env={},
    )
    store = StateStore(db_path=tmp_path / "test.db")
    engine = OrchestratorEngine(
        store=store,
        home_dir=home,
        mock_adapter=MockCLIAdapter(),
        quota_service=qs,
        dry_run_step_delay_s=0.0,
    )
    app = create_app(store=store, engine=engine, dry_run_step_delay_s=0.0)
    client = TestClient(app)

    res = client.get("/api/providers")
    assert res.status_code == 200
    by_name = {p["provider"]: p for p in res.json()["providers"]}
    assert set(by_name.keys()) == {"gemini", "claude", "codex"}

    gem_usage = by_name["gemini"]["usage"]
    assert gem_usage["official_quota_verified"] is True
    assert gem_usage["quota"]["primary_percent_remaining"] == 62.0
    assert gem_usage["quota"]["status"] == "fresh"
    assert "window_5h_calls" not in gem_usage
    assert "window_7d_calls" not in gem_usage

    # Claude & Codex truthfully report auth_required in empty test home
    assert by_name["claude"]["usage"]["official_quota_verified"] is False
    assert by_name["claude"]["usage"]["quota"]["status"] == "auth_required"
    assert by_name["codex"]["usage"]["official_quota_verified"] is False
    assert by_name["codex"]["usage"]["quota"]["status"] == "auth_required"

    # Explicit POST /api/usage/refresh endpoint works for single provider & all 3
    ref_one = client.post("/api/usage/refresh?provider=gemini")
    assert ref_one.status_code == 200
    assert any(
        p["provider"] == "gemini" and p["usage"]["quota"]["primary_percent_remaining"] == 62.0
        for p in ref_one.json()["providers"]
    )

    ref_bad = client.post("/api/usage/refresh?provider=unknown")
    assert ref_bad.status_code == 404

    summary = client.get("/api/usage/summary")
    assert summary.status_code == 200
    assert len(summary.json()["providers"]) == 3


def test_agy_noisy_stdout_and_transient_failure_short_ttl(tmp_path: Path, monkeypatch: Any) -> None:
    home = tmp_path / "home"
    (home / ".gemini" / "antigravity" / "bin").mkdir(parents=True)
    agy_stub = home / ".gemini" / "antigravity" / "bin" / ("agy.exe" if Path.home().drive else "agy")
    agy_stub.write_text("stub", encoding="utf-8")

    now = datetime.now(timezone.utc)
    json_payload = json.dumps(
        {
            "status": "SUCCESS",
            "command": {
                "name": "usage",
                "data": {
                    "groups": [
                        {
                            "name": "Gemini Models",
                            "buckets": [
                                {
                                    "id": "gemini-5h",
                                    "window": "5h",
                                    "remaining_fraction": 0.74,
                                    "reset_time": _iso(now + timedelta(hours=4)),
                                }
                            ],
                        }
                    ]
                },
            },
        }
    )

    attempts = {"count": 0}
    fake_clock = {"t": 1000.0}
    monkeypatch.setattr("backend.orchestrator.quota_service.time.monotonic", lambda: fake_clock["t"])

    def fake_run(cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        attempts["count"] += 1
        if attempts["count"] == 1:
            return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="temporary daemon start")
        noisy_stdout = f"[agy] checking for updates...\n{json_payload}\n"
        return subprocess.CompletedProcess(cmd, 0, stdout=noisy_stdout, stderr="")

    qs = QuotaService(
        home_dir=home,
        cache_path=tmp_path / "quota_cache.json",
        fresh_ttl_seconds=60.0,
        subprocess_run=fake_run,
        env={},
    )

    first = qs.get_quota("gemini", force_refresh=False)
    assert first["status"] == "unavailable"
    assert attempts["count"] == 1

    # Within 10s transient backoff, still cached
    fake_clock["t"] = 1005.0
    second = qs.get_quota("gemini", force_refresh=False)
    assert second["status"] == "unavailable"
    assert attempts["count"] == 1

    # After 11s (< 60s full TTL), retries automatically and parses noisy stdout
    fake_clock["t"] = 1011.0
    recovered = qs.get_quota("gemini", force_refresh=False)
    assert recovered["status"] == "fresh"
    assert recovered["primary_percent_remaining"] == 74.0
    assert attempts["count"] == 2


def test_health_and_dynamic_localhost_cors(tmp_path: Path) -> None:
    store = StateStore(db_path=tmp_path / "cors.db")
    engine = OrchestratorEngine(
        store=store,
        home_dir=tmp_path / "home",
        mock_adapter=MockCLIAdapter(),
        dry_run_step_delay_s=0.0,
    )
    app = create_app(store=store, engine=engine, dry_run_step_delay_s=0.0)
    client = TestClient(app)

    res = client.get("/api/health", headers={"Origin": "http://127.0.0.1:5999"})
    assert res.status_code == 200
    body = res.json()
    assert body["ok"] is True
    assert body["service"] == "agent-tide"
    assert body["quota_api"] is True
    assert isinstance(body["pid"], int)
    assert res.headers.get("access-control-allow-origin") == "http://127.0.0.1:5999"

    blocked = client.get("/api/health", headers={"Origin": "https://evil.example.com"})
    assert blocked.headers.get("access-control-allow-origin") is None
