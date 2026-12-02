"""Regression tests for stop/continue execution control, post-plan adjustments,
cross-review retry, Codex non-interactive policy, and untitled new chats."""

from __future__ import annotations

import json
import sys
import threading
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.app import create_app
from backend.db.store import StateStore
from backend.orchestrator.adapters.base import AdapterResult
from backend.orchestrator.engine import OrchestratorEngine


def _make_env(tmp_path: Path, monkeypatch):
    store = StateStore(db_path=tmp_path / "control.db")
    engine = OrchestratorEngine(store=store, home_dir=tmp_path, dry_run_step_delay_s=0.0)
    engine.set_provider_order(["codex", "gemini", "claude"])
    engine.update_orchestrator_settings(
        mode="eco", cross_review=False, dry_run=False, default_project_dir=str(tmp_path)
    )
    monkeypatch.setattr(
        engine, "_provider_preflight", lambda provider: {"installed": True, "authenticated": True}
    )
    app = create_app(store=store, engine=engine, dry_run_step_delay_s=0.0)
    monkeypatch.setattr(app.state.chats, "_get_lightweight_chat_cwd", lambda: tmp_path)
    return TestClient(app), store, engine


def test_new_chat_has_no_premature_title_until_first_message(tmp_path: Path, monkeypatch) -> None:
    client, _, _ = _make_env(tmp_path, monkeypatch)
    created = client.post(
        "/api/chats",
        json={"kind": "project_branch", "project_dir": str(tmp_path), "branch_name": "dev", "dry_run": True},
    )
    assert created.status_code == 200
    thread = created.json()["thread"]
    assert thread["title"] == ""

    sent = client.post(
        f"/api/chats/{thread['id']}/messages",
        json={"content": "# Objetivo\nImplementar **matching local** de estoque\nDetalhes..."},
    )
    assert sent.status_code == 200
    assert sent.json()["thread"]["title"] == "Implementar matching local de estoque"


def test_chat_default_models_are_saved_per_provider(tmp_path: Path, monkeypatch) -> None:
    client, _, engine = _make_env(tmp_path, monkeypatch)
    codex = "gpt-5.6-luna"
    claude = "haiku"
    defaults = {"codex": codex, "claude": claude}

    def create(provider: str, **options):
        return client.post("/api/chats", json={"provider": provider, **options}).json()["thread"]

    existing = create("codex")
    assert client.get("/api/settings/app").json()["chat_default_models"] == {}
    assert client.put("/api/settings/app", json={"chat_default_models": defaults}).status_code == 200
    assert client.get("/api/settings/app").json()["chat_default_models"] == defaults
    assert create("codex")["model"] == codex
    assert create("claude")["model"] == claude
    assert client.get(f"/api/chats/{existing['id']}").json()["thread"]["model"] == existing["model"]
    assert create("codex", model=existing["model"])["model"] == existing["model"]

    assert client.put("/api/settings/app", json={"chat_default_models": {"codex": "retired-model"}}).status_code == 200
    assert create("codex")["model"] == existing["model"]
    assert client.put("/api/settings/app", json={"chat_default_models": {}}).json()["chat_default_models"] == {}
    assert create("claude")["model"] == engine.adapters["claude"].resolve_profile("eco", "executor")[0]


def test_post_plan_message_adjusts_existing_run_preserving_original_goal(
    tmp_path: Path, monkeypatch
) -> None:
    client, store, engine = _make_env(tmp_path, monkeypatch)
    plan_v1 = engine.mock_adapter.simulate_plan(
        run_id="r1", provider="codex", model="m", goal="Original"
    ).output_text
    plan_v2 = plan_v1.replace("Checkpoint 1", "Checkpoint 1 Ajustado")

    prompts_seen: list[str] = []

    def fake_invoke(**kw):
        prompts_seen.append(kw["prompt"])
        out = plan_v1 if len(prompts_seen) == 1 else plan_v2
        return AdapterResult(True, "codex", kw["model_override"], effort=kw["effort_override"], output_text=out)

    monkeypatch.setattr(engine.adapters["codex"], "invoke", fake_invoke)

    tid = client.post(
        "/api/chats",
        json={"provider": "codex", "project_dir": str(tmp_path), "dry_run": False, "orchestrator_enabled": True},
    ).json()["thread"]["id"]

    first = client.post(
        f"/api/chats/{tid}/messages",
        json={"content": "Implementar módulo completo de estoque Gold isolado"},
    )
    assert first.status_code == 200
    run_id_1 = first.json()["linked_run"]["run"]["id"]
    critiques_v1 = len(first.json()["linked_run"]["critiques"])
    assert first.json()["linked_run"]["run"]["status"] == "awaiting_approval"

    follow = client.post(
        f"/api/chats/{tid}/messages",
        json={"content": "os arquivos estao na pasta downloads, pode seguir"},
    )
    assert follow.status_code == 200
    snap = follow.json()
    assert snap["linked_run"]["run"]["id"] == run_id_1
    assert "Implementar módulo completo de estoque Gold isolado" in snap["linked_run"]["run"]["goal"]
    assert "downloads" in prompts_seen[1]
    assert "Implementar módulo completo de estoque Gold isolado" in prompts_seen[1]
    assert len(snap["linked_run"]["critiques"]) == critiques_v1
    assert any("downloads" in d["rationale"] for d in snap["linked_run"]["decisions"])


def test_stop_active_checkpoint_and_continue_with_new_message(tmp_path: Path, monkeypatch) -> None:
    client, store, engine = _make_env(tmp_path, monkeypatch)
    tid = client.post(
        "/api/chats",
        json={"provider": "codex", "project_dir": str(tmp_path), "dry_run": False, "orchestrator_enabled": True},
    ).json()["thread"]["id"]
    run = store.create_run(
        goal="Rodar pipeline",
        project_dir=str(tmp_path),
        mode="eco",
        cross_review=False,
        dry_run=False,
        provider_order=["codex"],
        chat_thread_id=tid,
    )
    store.update_chat_thread(tid, linked_run_id=run["id"])
    store.create_checkpoints(
        run["id"],
        [
            {"seq": 1, "title": "Passo 1", "description": "Fazer passo 1"},
            {"seq": 2, "title": "Passo 2", "description": "Fazer passo 2"},
        ],
    )

    started_cp2 = threading.Event()
    resumed_prompts: list[str] = []

    def fake_invoke(**kw):
        cp_id = kw.get("checkpoint_id", "")
        cp = store.get_checkpoint(cp_id)
        cancel_ev = kw.get("cancel_event")
        if cp and cp["seq"] == 1:
            return AdapterResult(True, "codex", "gpt-6-luna", output_text="Passo 1 validado com sucesso.")
        if not started_cp2.is_set():
            started_cp2.set()
            assert cancel_ev is not None
            assert cancel_ev.wait(timeout=5.0), "Expected stop_chat to trigger cancel_event"
            return AdapterResult(False, "codex", "gpt-6-luna", cancelled=True, exit_code=130)
        resumed_prompts.append(kw["prompt"])
        return AdapterResult(True, "codex", "gpt-6-luna", output_text="Passo 2 concluído após diretriz.")

    monkeypatch.setattr(engine.adapters["codex"], "invoke", fake_invoke)

    approve = client.post(f"/api/runs/{run['id']}/approve", json={"adjustment_note": ""})
    assert approve.status_code == 200
    assert started_cp2.wait(timeout=5.0)

    stopped = client.post(f"/api/chats/{tid}/stop")
    assert stopped.status_code == 200
    stopped_run = stopped.json()["linked_run"]
    assert stopped_run["run"]["status"] == "paused"
    assert stopped_run["checkpoints"][0]["status"] == "completed"
    assert stopped_run["checkpoints"][1]["status"] == "pending"

    cont = client.post(
        f"/api/chats/{tid}/messages",
        json={"content": "Use o caminho C:/Downloads e finalize o passo 2"},
    )
    assert cont.status_code == 200

    # Wait for background resume worker to finish
    deadline = time.monotonic() + 5.0
    final_snap = None
    while time.monotonic() < deadline:
        final_snap = store.get_run_snapshot(run["id"])
        if final_snap and final_snap["run"]["status"] == "completed":
            break
        time.sleep(0.05)

    assert final_snap is not None
    assert final_snap["run"]["status"] == "completed"
    assert all(cp["status"] == "completed" for cp in final_snap["checkpoints"])
    assert len(resumed_prompts) == 1
    assert "C:/Downloads" in resumed_prompts[0]


def test_real_subprocess_cancellation_terminates_quickly(tmp_path: Path, monkeypatch) -> None:
    store = StateStore(db_path=tmp_path / "proc.db")
    engine = OrchestratorEngine(store=store, home_dir=tmp_path)
    adapter = engine.adapters["codex"]
    monkeypatch.setattr(adapter, "resolve_binary", lambda: sys.executable)
    monkeypatch.setattr(adapter, "uses_stdin_prompt", lambda _: False)
    monkeypatch.setattr(
        adapter,
        "build_command",
        lambda **kw: [sys.executable, "-c", "import time; print('hello', flush=True); time.sleep(30)"],
    )

    cancel_ev = threading.Event()
    threading.Timer(0.35, cancel_ev.set).start()
    t0 = time.monotonic()
    res = adapter.invoke(
        stage="chat",
        prompt="hi",
        model_tier="executor_eco",
        project_dir=tmp_path,
        run_id="r-cancel",
        timeout=30,
        cancel_event=cancel_ev,
    )
    elapsed = time.monotonic() - t0
    assert res.cancelled is True
    assert res.ok is False
    assert elapsed < 4.0


def test_agy_stream_progress_and_final_report(tmp_path: Path) -> None:
    store = StateStore(db_path=tmp_path / "stream.db")
    adapter = OrchestratorEngine(store=store, home_dir=tmp_path).adapters["gemini"]
    command = adapter.build_command(executable="agy.exe", stage="execute", model="test", project_dir=tmp_path)
    assert command[command.index("--output-format") + 1] == "stream-json"

    step = json.dumps({"event": "step_update", "step_update": {
        "state": "ACTIVE", "step_type": "tool", "tool_name": "read_file",
    }})
    result = json.dumps({"event": "result", "result": {
        "response": "Validação concluída.", "usage": {"input_tokens": 42},
        "denied_actions": [{"action": "command"}],
    }})
    assert adapter.extract_progress_event(step) == "Executando ferramenta: read_file"
    assert adapter.parse_output(step, "") == ""
    stdout = f"{step}\n{result}\n"
    assert adapter.parse_output(stdout, "") == "Validação concluída."
    assert adapter.extract_usage(stdout) == {
        "input_tokens": 42, "output_tokens": 0, "cache_read_tokens": 0, "total_tokens": 42,
    }
    assert adapter.extract_denied_actions(stdout) == ["command"]


@pytest.mark.parametrize(("provider", "result", "expected"), [
    ("codex", {"type": "turn.completed", "usage": {
        "input_tokens": 25, "cached_input_tokens": 15, "output_tokens": 10,
    }}, {"input_tokens": 25, "output_tokens": 10, "cache_read_tokens": 15, "total_tokens": 35}),
    ("claude", {"type": "result", "total_cost_usd": 0.005, "usage": {
        "input_tokens": 2, "output_tokens": 4, "cache_creation_input_tokens": 8, "cache_read_input_tokens": 16,
    }}, {"input_tokens": 26, "output_tokens": 4, "cache_read_tokens": 16, "total_tokens": 30}),
    ("gemini", {"response": "OK", "stats": {"models": {
        "first": {"tokens": {"prompt": 25, "candidates": 2, "cached": 15, "total": 30}},
        "second": {"tokens": {"prompt": 10, "candidates": 1, "cached": 2, "total": 14}},
    }}}, {"input_tokens": 35, "output_tokens": 3, "cache_read_tokens": 17, "total_tokens": 44}),
])
def test_cli_response_usage(tmp_path: Path, provider: str, result: dict, expected: dict) -> None:
    store = StateStore(db_path=tmp_path / "usage.db")
    adapter = OrchestratorEngine(store=store, home_dir=tmp_path).adapters[provider]
    assert adapter.extract_usage(json.dumps(result, indent=2)) == expected
    assert adapter.extract_usage('{"usage": {"input_tokens": "unknown"}}') == {}


@pytest.mark.parametrize("recovery", ["pause", "failover", "exhausted", "saved"])
def test_checkpoint_timeout_preserves_progress(tmp_path: Path, monkeypatch, recovery: str) -> None:
    _, store, engine = _make_env(tmp_path, monkeypatch)
    order = ["gemini", "codex"] if recovery in {"failover", "exhausted"} else ["gemini"]
    run = store.create_run(goal="Validar", project_dir=str(tmp_path), provider_order=order)
    first, second = store.create_checkpoints(run["id"], [{"seq": 1, "title": "Preparar"}, {"seq": 2, "title": "Validar"}])
    engine.handoff.save_checkpoint(first["id"], "Preparação concluída.", ["prep.txt"])
    timeout_error = "Sem atividade por 300s executando gemini."
    store.update_checkpoint(second["id"], status="escalated", model_tier="escalation", attempts=4, last_error=timeout_error)
    calls = []

    def timeout(**kw):
        calls.append(("gemini", kw["model_tier"]))
        (tmp_path / "partial.txt").write_text("preserved", encoding="utf-8")
        if recovery == "saved":
            engine.handoff.save_checkpoint(second["id"], "Validação concluída antes do timeout.", ["partial.txt"])
        return AdapterResult(False, "gemini", kw["model_override"], timed_out=True, error_summary=timeout_error)

    def complete(**kw):
        calls.append(("codex", kw["model_tier"]))
        assert (tmp_path / "partial.txt").read_text(encoding="utf-8") == "preserved"
        if recovery == "exhausted":
            return AdapterResult(
                False, "codex", kw["model_override"], timed_out=True,
                error_summary="Timeout após 900s executando codex.",
            )
        return AdapterResult(True, "codex", kw["model_override"], output_text="Validação concluída.")

    monkeypatch.setattr(engine.adapters["gemini"], "invoke", timeout)
    monkeypatch.setattr(engine.adapters["codex"], "invoke", complete)
    snapshot = engine.execute_run_sync(run["id"])
    assert snapshot["checkpoints"][0]["summary"] == "Preparação concluída."
    assert calls == [(provider, "executor_eco") for provider in order]
    if recovery in {"pause", "exhausted"}:
        assert snapshot["run"]["status"] == "paused"
        assert snapshot["checkpoints"][1]["status"] == "pending"
        assert "Retomar" in snapshot["run"]["last_error"]
    else:
        assert snapshot["run"]["status"] == "completed"
        assert snapshot["checkpoints"][1]["status"] == "completed"
        saves = [event for event in snapshot["events"] if event["event_type"] == "checkpoint.saved"]
        assert len(saves) == 2


@pytest.mark.parametrize("cancelled", [False, True])
def test_retry_reuses_chat_session_message_and_attachment(tmp_path: Path, monkeypatch, cancelled: bool) -> None:
    client, store, engine = _make_env(tmp_path, monkeypatch)
    thread_id = client.post("/api/chats", json={"provider": "codex", "dry_run": False}).json()["thread"]["id"]
    path = f"/api/chats/{thread_id}"
    upload = client.post(f"{path}/attachments", files={"files": ("dados.txt", b"sample", "text/plain")})
    attachment_id = upload.json()["attachments"][0]["id"]
    calls = []

    def invoke(**kw):
        calls.append(kw)
        if len(calls) == 1:
            return AdapterResult(
                False, "codex", kw["model_override"], cancelled=cancelled, timed_out=not cancelled,
                session_id="cli-original",
                output_text="Trecho salvo.", error_summary="Sem atividade.",
            )
        return AdapterResult(
            True, "codex", kw["model_override"], output_text="Concluído.", session_id="cli-original",
            usage={"total_tokens": 120},
        )

    monkeypatch.setattr(engine.adapters["codex"], "invoke", invoke)
    preparation_ms = 5_000
    original = client.post(f"{path}/messages", json={
        "content": "Analise", "attachment_ids": [attachment_id], "preparation_ms": preparation_ms,
    }).json()
    reply_id = original["messages"][-1]["id"]
    original_metadata = original["messages"][-1]["metadata"]
    assert original_metadata["stopped" if cancelled else "error"]
    assert original_metadata["duration_ms"] >= preparation_ms
    assert "usage" not in original_metadata
    assert client.post(f"{path}/messages/{original['messages'][0]['id']}/retry").status_code == 409
    updated = client.post(f"{path}/messages/{reply_id}/retry")
    assert updated.status_code == 200
    assert [m["id"] for m in updated.json()["messages"]] == [m["id"] for m in original["messages"]]
    reply = updated.json()["messages"][-1]
    assert reply["content"] == "Concluído."
    assert 0 <= reply["metadata"]["duration_ms"] < preparation_ms
    assert reply["metadata"]["usage"] == {"total_tokens": 120}
    assert client.get(path).json()["messages"][-1] == reply
    assert calls[1]["session_id"] == "cli-original"
    assert "Trecho salvo." in calls[1]["prompt"] and "dados.txt" in calls[1]["prompt"]
    assert calls[1]["prompt"].count("Usuário: Analise") == 1
    assert store.list_chat_attachments(thread_id)[0]["message_id"] == original["messages"][0]["id"]
    assert client.post(f"{path}/messages/{reply_id}/retry").status_code == 409


def test_edit_rewinds_session_and_publishes_only_the_replacement_artifact(tmp_path: Path, monkeypatch) -> None:
    client, store, engine = _make_env(tmp_path, monkeypatch)
    thread = client.post("/api/chats", json={"provider": "codex", "dry_run": False}).json()["thread"]["id"]
    root = f"/api/chats/{thread}"
    calls = []

    def invoke(**options):
        calls.append(options)
        folder = next(d for d in options["extra_dirs"] if d.parent.name == "outputs")
        (folder / "entrega final.txt").write_text("entrega", encoding="utf-8")
        return AdapterResult(True, "codex", options["model_override"], session_id="sessao",
                             output_text="Pronto.\n[[abrir-aba:entrega final.txt]]")

    monkeypatch.setattr(engine.adapters["codex"], "invoke", invoke)
    client.post(f"{root}/messages", json={"content": "contexto mantido"})
    attachment = client.post(f"{root}/attachments", files={"files": ("foto.png", b"sample", "image/png")}).json()["attachments"][0]
    before = client.post(f"{root}/messages", json={"content": "substituir", "attachment_ids": [attachment["id"]]}).json()
    target, old_reply = before["messages"][-2:]
    old_url = old_reply["metadata"]["open_tab"]
    assert client.get(old_url).text == "entrega"
    client.post(f"{root}/messages", json={"content": "futuro descartado"})
    with client.app.state.chats.turn_lock(thread):
        assert client.patch(f"{root}/messages/{target['id']}", json={"content": "editar"}).status_code == 409
    result = client.patch(f"{root}/messages/{target['id']}", json={"content": "texto corrigido"})
    assert result.status_code == 200
    messages = result.json()["messages"]
    assert len(messages) == 4 and messages[2]["id"] == target["id"]
    assert messages[2]["content"] == "texto corrigido" and calls[-1]["session_id"] == ""
    prompt = calls[-1]["prompt"]
    assert "contexto mantido" in prompt and "substituir" not in prompt and "futuro descartado" not in prompt
    assert calls[-1]["image_paths"] and attachment["id"] == messages[2]["metadata"]["attachments"][0]["id"]
    assert client.get(old_url).status_code == 404
    delivered = client.get(messages[-1]["metadata"]["open_tab"])
    assert delivered.text == "entrega" and delivered.headers["content-disposition"].startswith("inline")
    assert client.get(messages[-1]["metadata"]["open_tab"].replace(thread, "other-thread")).status_code == 404
    monkeypatch.setattr(engine.adapters["codex"], "invoke", lambda **kw: AdapterResult(
        True, "codex", kw["model_override"], output_text="[[abrir-aba:entrega final.txt]]",
    ))
    reopened = client.post(f"{root}/messages", json={"content": "Abra o arquivo anterior"}).json()
    assert reopened["messages"][-1]["metadata"]["open_tab"] == messages[-1]["metadata"]["open_tab"]
    disabled = client.post(f"{root}/messages", json={"content": "Abra novamente", "browser_enabled": False}).json()
    assert "open_tab" not in disabled["messages"][-1]["metadata"]


def test_edit_orchestrated_feedback_starts_at_previous_plan(tmp_path: Path, monkeypatch) -> None:
    client, store, _ = _make_env(tmp_path, monkeypatch)
    thread = client.post("/api/chats", json={"dry_run": True, "orchestrator_enabled": True}).json()["thread"]["id"]
    path = f"/api/chats/{thread}/messages"
    first = client.post(path, json={"content": "Preparar o catálogo"}).json()
    second = client.post(path, json={"content": "Alternativa descartada"}).json()
    target = second["messages"][-2]["id"]
    revised = client.patch(f"{path}/{target}", json={"content": "Nova diretriz"}).json()
    revised_run = revised["linked_run"]["run"]
    assert revised_run["id"] != first["linked_run"]["run"]["id"]
    assert store.get_run(first["linked_run"]["run"]["id"])["chat_thread_id"] == ""
    assert "Preparar o catálogo" in revised_run["goal"] and "Nova diretriz" in revised_run["goal"]
    assert "Alternativa descartada" not in revised_run["goal"]
    assert revised["messages"][-2]["id"] == target and len(revised["messages"]) == 4


def test_retry_recovers_persisted_message_without_response(tmp_path: Path, monkeypatch) -> None:
    client, store, engine = _make_env(tmp_path, monkeypatch)
    thread_id = client.post("/api/chats", json={"provider": "codex", "dry_run": False}).json()["thread"]["id"]
    user = store.add_chat_message(thread_id=thread_id, role="user", content="Continuar")
    monkeypatch.setattr(engine.adapters["codex"], "invoke", lambda **kw: AdapterResult(
        True, "codex", kw["model_override"], output_text="Concluído.",
    ))
    path = f"/api/chats/{thread_id}/messages/{user['id']}/retry"
    with client.app.state.chats.turn_lock(thread_id):
        assert client.post(path).status_code == 409
    retry = client.post(path)
    assert retry.status_code == 200
    messages = retry.json()["messages"]
    assert [message["role"] for message in messages] == ["user", "assistant"]
    assert messages[0]["id"] == user["id"]


def test_retry_planning_keeps_run_and_original_goal(tmp_path: Path, monkeypatch) -> None:
    client, _, engine = _make_env(tmp_path, monkeypatch)
    thread_id = client.post("/api/chats", json={
        "provider": "codex", "dry_run": False, "orchestrator_enabled": True,
    }).json()["thread"]["id"]
    path = f"/api/chats/{thread_id}/messages"
    adapter = engine.adapters["codex"]
    monkeypatch.setattr(adapter, "invoke", lambda **kw: AdapterResult(False, "codex", "model", error_summary="Timeout"))
    old = client.post(path, json={"content": "Planejar validação"}).json()
    run = old["linked_run"]["run"]
    assert run["status"] == "failed"
    plan = engine.mock_adapter.simulate_plan(run_id=run["id"], provider="codex", model="model", goal=run["goal"])
    monkeypatch.setattr(adapter, "invoke", lambda **kw: plan)
    retry = client.post(f"{path}/{old['messages'][-1]['id']}/retry")
    assert retry.status_code == 200
    snapshot = retry.json()
    assert snapshot["linked_run"]["run"]["id"] == run["id"]
    assert snapshot["linked_run"]["run"]["goal"] == run["goal"]
    assert snapshot["linked_run"]["run"]["status"] == "awaiting_approval"
    assert len(snapshot["messages"]) == len(old["messages"])


def test_cross_review_retries_context_only_after_empty_response(tmp_path: Path, monkeypatch) -> None:
    _, store, engine = _make_env(tmp_path, monkeypatch)
    engine.update_orchestrator_settings(cross_review=True)
    plan = engine.mock_adapter.simulate_plan(
        run_id="fixture", provider="codex", model="m", goal="Validar"
    ).output_text
    monkeypatch.setattr(
        engine.adapters["codex"],
        "invoke",
        lambda **kw: AdapterResult(True, "codex", kw["model_override"], output_text=plan),
    )

    rev_calls: list[str] = []

    def fake_gemini_review(**kw):
        rev_calls.append(kw["prompt"])
        if len(rev_calls) == 1:
            return AdapterResult(True, "gemini", kw["model_override"], output_text="", denied_actions=["mcp"])
        return AdapterResult(
            True, "gemini", kw["model_override"], output_text="- Objeção: Validar encoding do arquivo CSV."
        )

    monkeypatch.setattr(engine.adapters["gemini"], "invoke", fake_gemini_review)

    run = store.create_run(
        goal="Auditar pipeline",
        project_dir=str(tmp_path),
        mode="eco",
        cross_review=True,
        dry_run=False,
        provider_order=["codex", "gemini"],
    )
    snap = engine.run_plan(run["id"])
    assert snap["run"]["status"] == "awaiting_approval"
    assert len(rev_calls) == 2
    assert "Não chame ferramentas, MCPs" in rev_calls[1]
    assert any(c["source_stage"] == "cross_review" for c in snap["critiques"])
    assert any(e["event_type"] == "cross_review.completed" for e in snap["events"])


def test_codex_build_command_sets_non_interactive_approval_policy(tmp_path: Path) -> None:
    store = StateStore(db_path=tmp_path / "cx.db")
    engine = OrchestratorEngine(store=store, home_dir=tmp_path)
    cmd = engine.adapters["codex"].build_command(
        executable="codex.exe",
        stage="execute",
        model="gpt-6-luna",
        effort="high",
        project_dir=tmp_path,
        permission_mode="turbo",
    )
    assert 'approval_policy="never"' in cmd
    assert cmd[cmd.index("-s") + 1] == "danger-full-access"


def test_stop_direct_chat_mid_turn_and_continue_preserving_context(
    tmp_path: Path, monkeypatch
) -> None:
    client, _, engine = _make_env(tmp_path, monkeypatch)
    tid = client.post(
        "/api/chats",
        json={"provider": "codex", "model": "gpt-6-luna", "dry_run": False},
    ).json()["thread"]["id"]

    turn1_started = threading.Event()
    prompts: list[str] = []

    def fake_invoke(**kw):
        prompts.append(kw["prompt"])
        if len(prompts) == 1:
            turn1_started.set()
            cancel_ev = kw.get("cancel_event")
            assert cancel_ev is not None
            assert cancel_ev.wait(timeout=5.0)
            return AdapterResult(
                False,
                "codex",
                "gpt-6-luna",
                cancelled=True,
                exit_code=130,
                output_text="Iniciando análise do estoque...",
            )
        return AdapterResult(
            True,
            "codex",
            "gpt-6-luna",
            output_text="Continuado com sucesso usando o contexto anterior.",
        )

    monkeypatch.setattr(engine.adapters["codex"], "invoke", fake_invoke)

    first_res: dict = {}

    def _send_first():
        r = client.post(f"/api/chats/{tid}/messages", json={"content": "Analise a base de 25/11"})
        first_res["status"] = r.status_code
        first_res["json"] = r.json()

    t = threading.Thread(target=_send_first)
    t.start()
    assert turn1_started.wait(timeout=5.0)

    stop_r = client.post(f"/api/chats/{tid}/stop")
    assert stop_r.status_code == 200
    t.join(timeout=5.0)
    assert first_res.get("status") == 200
    last_msg = first_res["json"]["messages"][-1]
    assert last_msg["metadata"].get("stopped") is True
    assert "interrompida pelo usuário" in last_msg["content"]

    second = client.post(f"/api/chats/{tid}/messages", json={"content": "Agora foque apenas em C03"})
    assert second.status_code == 200
    assert len(prompts) == 2
    assert "Analise a base de 25/11" in prompts[1]
    assert "Iniciando análise do estoque" in prompts[1]
    assert "Agora foque apenas em C03" in prompts[1]


@pytest.mark.parametrize("provider", ["codex", "gemini", "claude"])
def test_no_execution_timeout_for_any_subscription_in_chat_plan_or_orchestrator(
    tmp_path: Path, monkeypatch, provider: str
) -> None:
    client, store, engine = _make_env(tmp_path, monkeypatch)
    engine.update_orchestrator_settings(cross_review=True)
    invoked: list[tuple[str, str, int | None, int | None]] = []

    plan_text = engine.mock_adapter.simulate_plan(
        run_id="r-notimeout", provider=provider, model="m", goal="Validar"
    ).output_text

    for prov, adapter in engine.adapters.items():
        def _make_invoke(p: str):
            def _fake_invoke(**kw):
                invoked.append((p, kw["stage"], kw.get("timeout"), kw.get("inactivity_timeout")))
                if kw["stage"] == "plan":
                    return AdapterResult(True, p, kw.get("model_override") or "m", output_text=plan_text)
                if kw["stage"] == "cross_review":
                    # Trigger both primary cross-review and context-only retry on first call.
                    stage_calls = [c for c in invoked if c[1] == "cross_review"]
                    if len(stage_calls) == 1:
                        return AdapterResult(True, p, kw.get("model_override") or "m", output_text="")
                    return AdapterResult(True, p, kw.get("model_override") or "m", output_text="- Objeção: ok.")
                return AdapterResult(True, p, kw.get("model_override") or "m", output_text="Execução concluída.")
            return _fake_invoke

        monkeypatch.setattr(adapter, "invoke", _make_invoke(prov))

    # 1. Direct chat (with and without browser/web search) + Plan mode
    tid = client.post(
        "/api/chats",
        json={"provider": provider, "dry_run": False, "allow_browser": True, "allow_web_search": True},
    ).json()["thread"]["id"]
    assert client.post(f"/api/chats/{tid}/messages", json={"content": "Tarefa longa"}).status_code == 200
    assert client.post(
        f"/api/chats/{tid}/messages",
        json={"content": "Tarefa sem browser", "web_search_enabled": False, "browser_enabled": False},
    ).status_code == 200
    assert client.post(
        f"/api/chats/{tid}/messages",
        json={"content": "Planejar", "plan_mode": True},
    ).status_code == 200

    # 2. Orchestrator plan + cross-review + checkpoint execution
    other = next(p for p in ("codex", "gemini", "claude") if p != provider)
    run = store.create_run(
        goal="Sem timeout",
        project_dir=str(tmp_path),
        mode="eco",
        cross_review=True,
        dry_run=False,
        provider_order=[provider, other],
    )
    planned = engine.run_plan(run["id"])
    assert planned["run"]["status"] == "awaiting_approval"
    executed = engine.execute_run_sync(run["id"])
    assert executed["run"]["status"] == "completed"

    stages_seen = {stage for _, stage, _, _ in invoked}
    assert {"chat", "plan", "cross_review", "execute"}.issubset(stages_seen)
    for prov, stage, timeout, inactivity in invoked:
        assert timeout is None, f"{prov}/{stage} had timeout={timeout}"
        assert inactivity is None, f"{prov}/{stage} had inactivity_timeout={inactivity}"


def test_adapter_default_invoke_has_no_timeout_and_voice_has_no_kill_timer(
    tmp_path: Path, monkeypatch
) -> None:
    import inspect
    from backend.orchestrator import voice
    from backend.orchestrator.adapters.base import BaseCLIAdapter
    from backend.orchestrator.adapters.codex_cli import CodexCLIAdapter

    assert inspect.signature(BaseCLIAdapter.invoke).parameters["timeout"].default is None
    assert inspect.signature(BaseCLIAdapter.invoke).parameters["inactivity_timeout"].default is None
    assert inspect.signature(CodexCLIAdapter.invoke).parameters["timeout"].default is None
    assert inspect.signature(CodexCLIAdapter.invoke).parameters["inactivity_timeout"].default is None

    # Verify voice streaming does not schedule any kill timer.
    import io

    timer_called = []
    monkeypatch.setattr(voice.threading, "Timer", lambda *a, **kw: timer_called.append((a, kw)))

    class _FakeVoiceProc:
        def __init__(self, *args, **kwargs):
            self.stdout = io.StringIO(json.dumps({"event": "result", "result": {"response": "Pronto"}}) + "\n")
            self.stderr = io.StringIO("")
            self.returncode = 0

        def poll(self):
            return 0

    monkeypatch.setattr(voice.subprocess, "Popen", _FakeVoiceProc)
    events = list(
        voice.stream_agy_voice_turn(
            command=["agy.exe", "--output-format", "json", "--print=Oi"],
            cwd=tmp_path,
            run_id="voice-no-timeout",
            db_path=tmp_path / "voice.db",
        )
    )
    assert not timer_called
    assert events and events[-1]["type"] == "done"
    assert events[-1]["text"] == "Pronto"


@pytest.mark.parametrize("available", [True, False])
def test_image_generation_fallback(tmp_path: Path, monkeypatch, available: bool) -> None:
    client, _, engine = _make_env(tmp_path, monkeypatch)
    thread = client.post("/api/chats", json={"provider": "codex", "dry_run": False}).json()["thread"]["id"]
    attempted = []

    def invoke(provider, **options):
        attempted.append(provider)
        if provider == "gemini" and available:
            folder = next(d for d in options["extra_dirs"] if d.parent.name == "outputs")
            (folder / "teste.png").write_bytes(b"image fixture")
            response = "Imagem entregue."
        elif provider == "gemini":
            response = "`image-generator` invoked; waiting for generated image."
        else:
            response = "AGENT_TIDE_IMAGE_UNAVAILABLE"
        return AdapterResult(True, provider, options["model_override"], output_text=response)

    from functools import partial
    for provider, adapter in engine.adapters.items():
        monkeypatch.setattr(adapter, "invoke", partial(invoke, provider))
    reply = client.post(f"/api/chats/{thread}/messages", json={"content": "Gere uma imagem"}).json()["messages"][-1]
    if available:
        assert attempted == ["codex", "gemini"]
        assert reply["provider"] == "gemini" and reply["metadata"]["artifacts"][0]["name"] == "teste.png"
    else:
        assert attempted == ["codex", "gemini", "claude"]
        assert "Nenhuma assinatura disponível conseguiu gerar" in reply["content"]

@pytest.mark.parametrize("reject", [True, False])
def test_direct_plan_review(tmp_path, monkeypatch, reject):
    client, _, _ = _make_env(tmp_path, monkeypatch)
    thread = client.post("/api/chats", json={
        "kind": "project_branch", "project_dir": str(tmp_path), "plan_mode": True, "dry_run": True,
    }).json()["thread"]
    path = f"/api/chats/{thread['id']}/messages"
    plan = client.post(path, json={"content": "Planeje a mudança"}).json()["messages"][-1]
    assert plan["metadata"]["plan_review"] == "pending"
    review = f"{path}/{plan['id']}/review"
    edited = client.post(review, json={"action": "save", "content": "Versão revisada"}).json()
    assert edited["messages"][-1]["content"] == "Versão revisada"
    result = client.post(review, json={"action": "reject" if reject else "approve"}).json()
    assert result["thread"]["plan_mode"]
    if reject:
        assert len(result["messages"]) == 2
        assert result["messages"][-1]["metadata"]["plan_review"] == "rejected"
    else:
        assert result["messages"][-2]["content"].endswith("Versão revisada")
        assert "plan_review" not in result["messages"][-1]["metadata"]
    assert client.post(review, json={"action": "approve"}).status_code == 400
