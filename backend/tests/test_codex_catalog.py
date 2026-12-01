"""Cover account-specific model discovery and direct chat CLI options."""

from contextlib import contextmanager
from pathlib import Path
from unittest.mock import Mock

from fastapi.testclient import TestClient

from backend.app import create_app
from backend.db.store import StateStore
from backend.orchestrator.adapters import codex_cli
from backend.orchestrator.engine import OrchestratorEngine


def test_codex_catalog_and_chat_settings(tmp_path: Path, monkeypatch) -> None:
    store = StateStore(db_path=tmp_path / "chats.db")
    engine = OrchestratorEngine(store=store, home_dir=tmp_path)
    adapter = engine.adapters["codex"]
    monkeypatch.setattr(adapter, "resolve_binary", lambda: "codex.exe")
    monkeypatch.setattr(adapter, "check_auth", lambda _: (True, "ChatGPT"))
    monkeypatch.setattr(engine.quota, "get_all_quotas", lambda *args, **kwargs: {})
    client = TestClient(create_app(store=store, engine=engine))

    standard = {
        "id": "picker-luna",
        "model": "test-luna",
        "displayName": "Test Luna",
        "supportedReasoningEfforts": [{"reasoningEffort": "medium"}],
        "defaultReasoningEffort": "medium",
    }
    with_fast = {
        **standard,
        "id": "picker-sol",
        "model": "test-sol",
        "displayName": "Test Sol",
        "supportedReasoningEfforts": [{"reasoningEffort": value} for value in ("low", "ultra")],
        "defaultReasoningEffort": "low",
        "serviceTiers": [{"id": "priority", "name": "Fast", "description": "2x speed"}],
        "additionalSpeedTiers": ["fast"],
    }
    rpc = Mock()
    rpc.receive.side_effect = [
        {"result": {"data": [with_fast], "nextCursor": "page-2"}},
        {"result": {"data": [standard, {**standard, "hidden": True, "model": "hidden"}]}},
        {"result": {"data": [standard]}},
        {"error": {"code": -32601}},
    ]

    @contextmanager
    def fake_rpc(executable, env):
        assert executable == "codex.exe"
        assert "OPENAI_API_KEY" not in env
        yield rpc

    monkeypatch.setattr(codex_cli, "codex_rpc", fake_rpc)

    def get_models(refresh: bool = False) -> list[dict]:
        response = client.get("/api/providers", params={"refresh": str(refresh).lower()})
        assert response.status_code == 200
        return next(p for p in response.json()["providers"] if p["provider"] == "codex")["available_models"]

    models = get_models()
    assert [model["id"] for model in models] == ["test-sol", "test-luna"]
    assert models[0]["supported_efforts"] == ["low", "ultra"]
    assert models[0]["service_tiers"] == [{"id": "priority", "label": "Fast", "description": "2x speed"}]
    assert models[1]["service_tiers"] == []
    rpc.send.assert_called_with("model/list", {"limit": 100, "includeHidden": False, "cursor": "page-2"}, id=3)
    assert get_models() == models
    assert adapter.resolve_chat_options("test-sol", "low", "") == ("low", "default")

    created = client.post("/api/chats", json={"provider": "codex", "model": "test-sol", "dry_run": False})
    assert created.status_code == 200
    path = f"/api/chats/{created.json()['thread']['id']}"
    patched = client.patch(path, json={"effort": "ultra", "service_tier": "priority", "permission_mode": "review"})
    assert patched.status_code == 200
    assert client.get(path).json()["thread"]["service_tier"] == "priority"

    monkeypatch.setattr(client.app.state.chats, "_get_lightweight_chat_cwd", lambda: tmp_path)
    monkeypatch.setattr(codex_cli, "check_codex_hooks_support", lambda _: True)
    run = Mock(return_value=Mock(returncode=0, stdout='{"text":"OK"}', stderr=""))
    monkeypatch.setattr(codex_cli.subprocess, "run", run)
    sent = client.post(f"{path}/messages", json={"content": "Teste"})
    assert sent.status_code == 200
    command = run.call_args.args[0]
    assert command[command.index("-m") + 1] == "test-sol"
    assert command[command.index("-s") + 1] == "read-only"
    assert 'model_reasoning_effort="ultra"' in command
    assert 'service_tier="priority"' in command

    assert [model["id"] for model in get_models(refresh=True)] == ["test-luna"]
    assert adapter.resolve_chat_options("test-luna", "ultra", "priority") == ("medium", "")
    assert get_models(refresh=True) == adapter.config["available_models"]
    assert adapter.resolve_chat_options("uncached-model", "ultra", "default") == ("ultra", "default")
    assert sent.json()["messages"][-1]["metadata"]["service_tier"] == "priority"

    # Switching back to Padrão (default) sends service_tier="default" and omits fast badge metadata.
    assert client.patch(path, json={"service_tier": "default"}).status_code == 200
    # Re-populate catalog with test-sol before sending default-speed turn.
    adapter._model_catalog["test-sol"] = codex_cli._model_option(with_fast)
    sent_default = client.post(f"{path}/messages", json={"content": "Velocidade padrão"})
    assert sent_default.status_code == 200
    default_cmd = run.call_args.args[0]
    assert 'service_tier="default"' in default_cmd
    assert "service_tier" not in sent_default.json()["messages"][-1]["metadata"]
    assert "Modo Turbo" not in (run.call_args.kwargs.get("input") or "")
