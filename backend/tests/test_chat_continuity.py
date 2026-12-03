"""Simulated subscription exhaustion and saved outcomes through regular chat entry points."""

import json
from pathlib import Path
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient

from backend.app import create_app
from backend.db.store import StateStore
from backend.orchestrator.adapters.base import AdapterResult, detect_rate_limit
from backend.orchestrator.engine import OrchestratorEngine


@pytest.fixture
def chat_env(tmp_path: Path, monkeypatch):
    store = StateStore(db_path=tmp_path / "continuity.db")
    engine = OrchestratorEngine(store=store, home_dir=tmp_path)
    engine.set_provider_order(["codex", "gemini", "claude"])
    engine.update_orchestrator_settings(mode="standard", cross_review=False, default_project_dir=str(tmp_path))
    monkeypatch.setattr(engine, "_provider_preflight", lambda provider: {"installed": True, "authenticated": True})
    monkeypatch.setattr(engine.adapters["gemini"], "resolve_agy_binary", lambda: "agy.exe")
    app = create_app(store=store, engine=engine)
    monkeypatch.setattr(app.state.chats, "_get_lightweight_chat_cwd", lambda: tmp_path)
    return TestClient(app), store, engine


def limited(provider):
    return AdapterResult(False, provider, "", rate_limited=True, rate_limit_reason="HTTP 429")


def test_gemini_recovers_streamed_answer_only_on_completed_turn(chat_env):
    _, _, engine = chat_env
    parse = engine.adapters["gemini"].parse_output
    steps = [json.dumps({"event": "step_update", "step_update": {
        "step_type": kind, "text_delta": text,
    }}) for kind, text in [("tool", "interno"), ("agent_response", "Uma"), ("agent_response", " resposta.")]]
    stream = "\n".join(steps)
    assert parse(stream, "") == ""
    for response, expected in [("", "Uma resposta."), ("Resposta final.", "Resposta final.")]:
        result = json.dumps({"event": "result", "result": {"status": "SUCCESS", "response": response}})
        assert parse(stream + "\n" + result, "") == expected


def test_chat_marks_empty_success_as_error(chat_env, monkeypatch):
    client, store, engine = chat_env
    thread = client.post("/api/chats", json={"provider": "gemini", "dry_run": False}).json()["thread"]
    monkeypatch.setattr(engine.adapters["gemini"], "invoke", lambda **kw: AdapterResult(
        True, "gemini", kw["model_override"], output_text=" \n", denied_actions=["web"],
        usage={"output_tokens": 1786},
    ))
    sent = client.post(f"/api/chats/{thread['id']}/messages", json={"content": "Pesquise referências"})
    assert sent.is_success, sent.text
    reply = store.list_chat_messages(thread["id"])[-1]
    assert reply["metadata"]["error"] is True
    assert reply["metadata"]["usage"]["output_tokens"] == 1786
    assert "Ações bloqueadas: web" in reply["content"]


def test_old_empty_reply_becomes_retryable(chat_env):
    client, store, _ = chat_env
    thread = client.post("/api/chats", json={"provider": "gemini", "dry_run": True}).json()["thread"]
    store.add_chat_message(thread_id=thread["id"], role="user", content="Pesquise referências")
    store.add_chat_message(thread_id=thread["id"], role="assistant", provider="gemini",
                           content="(sem saída textual)", metadata={"dry_run": False, "exit_code": 0})
    reply = client.get(f"/api/chats/{thread['id']}").json()["messages"][-1]
    assert reply["metadata"]["error"] is True
    assert "encerrou a execução" in reply["content"]
    retried = client.post(f"/api/chats/{thread['id']}/messages/{reply['id']}/retry")
    assert retried.is_success, retried.text
    assert [msg["role"] for msg in retried.json()["messages"]] == ["user", "assistant"]


@pytest.mark.parametrize(("session", "answer"), [("sessao", "Proposta"), ("", "Proposta"), ("sessao", "")])
def test_plan_recovers_from_denied_read_once(chat_env, monkeypatch, session, answer):
    client, _, engine = chat_env
    gemini = engine.adapters["gemini"]
    invoke = Mock(side_effect=[
        AdapterResult(True, "gemini", "model", denied_actions=["read_file"], session_id=session,
                      usage={"output_tokens": 1513}),
        AdapterResult(True, "gemini", "model", output_text=answer, usage={"output_tokens": 10}),
    ])
    monkeypatch.setattr(gemini, "invoke", invoke)
    thread = client.post("/api/chats", json={
        "provider": "gemini", "dry_run": False, "plan_mode": True, "permission_mode": "turbo",
    }).json()["thread"]
    sent = client.post(f"/api/chats/{thread['id']}/messages", json={"content": "Analise o site"})
    assert sent.is_success, sent.text
    assert invoke.call_count == 2
    first, retry = [call.kwargs for call in invoke.call_args_list]
    assert "somente leitura" in first["prompt"] and "Acesso livre" not in first["prompt"]
    assert first["stage"] == retry["stage"] == "plan"
    assert retry["session_id"] == session
    assert ("Analise o site" in retry["prompt"]) == (not session)
    command = gemini.build_command(executable="agy.exe", stage="plan", project_dir=retry["project_dir"],
                                   model="model", session_id=session)
    assert command[command.index("--mode") + 1] == "plan"
    assert command[command.index("--output-format") + 1] == "stream-json"
    assert "--dangerously-skip-permissions" not in command
    if session:
        assert command[command.index("--conversation") + 1] == session
    user, reply = sent.json()["messages"]
    assert user["content"] == "Analise o site"
    assert reply["metadata"]["usage"]["output_tokens"] == 1523
    if answer:
        assert reply["content"] == answer and not reply["metadata"].get("error")
    else:
        assert reply["metadata"]["error"] and "Cole na conversa" in reply["content"]


@pytest.mark.parametrize(("kind", "plan"), [("normal", False), ("normal", True), ("project_branch", False), ("project_branch", True)])
def test_chat_429_hands_off_context_and_reuses_next_session(chat_env, tmp_path, monkeypatch, kind, plan):
    client, store, engine = chat_env
    opened = client.post("/api/chats", json={
        "kind": kind, "project_dir": str(tmp_path) if kind == "project_branch" else "",
        "provider": "codex", "model": "gpt-6.2-sol", "effort": "high", "plan_mode": plan,
        "dry_run": False, "permission_mode": "review",
    }).json()["thread"]
    tid = opened["id"]
    store.update_chat_thread(tid, cli_session_id="session-codex")
    store.add_chat_message(thread_id=tid, role="user", content="Use o identificador de cliente como chave.")
    store.add_chat_message(thread_id=tid, role="assistant", content="Decisão registrada: chave do cliente.")
    codex = Mock(return_value=limited("codex"))
    gemini = Mock(side_effect=lambda **kw: AdapterResult(
        True, "gemini", kw["model_override"], effort=kw["effort_override"],
        output_text="Contexto preservado.", session_id="session-gemini",
    ))
    monkeypatch.setattr(engine.adapters["codex"], "invoke", codex)
    monkeypatch.setattr(engine.adapters["gemini"], "invoke", gemini)
    upload = client.post(f"/api/chats/{tid}/attachments", files={"files": ("regras.txt", b"chave: cliente", "text/plain")})
    attachment_id = upload.json()["attachments"][0]["id"]
    sent = client.post(f"/api/chats/{tid}/messages", json={"content": "Continue a tarefa", "attachment_ids": [attachment_id]})
    assert sent.is_success, sent.text
    result = sent.json()
    assert [m["role"] for m in result["messages"]] == ["user", "assistant", "user", "assistant"]
    assert result["thread"]["provider"] == result["messages"][-1]["provider"] == "gemini"
    assert codex.call_args.kwargs["session_id"] == ("" if plan else "session-codex")
    attempt = gemini.call_args.kwargs
    assert attempt["session_id"] == ""
    assert attempt["permission_mode"] == "review"
    assert attempt["project_dir"] == tmp_path
    assert "identificador de cliente" in attempt["prompt"] and "chave: cliente" in attempt["prompt"]
    assert result["thread"]["cli_session_id"] == ("" if plan else "session-gemini")
    assert client.post(f"/api/chats/{tid}/messages", json={"content": "Próxima mensagem"}).is_success
    assert codex.call_count == 1
    assert gemini.call_args.kwargs["session_id"] == ("" if plan else "session-gemini")
    assert ("identificador de cliente" in gemini.call_args.kwargs["prompt"]) == plan


def test_orchestrator_follows_configured_order_through_two_exhausted_providers(chat_env, tmp_path, monkeypatch):
    client, _, engine = chat_env
    calls = []
    plan = engine.mock_adapter.simulate_plan(run_id="fixture", provider="claude", model="fixture", goal="Teste").output_text

    for name, adapter in engine.adapters.items():
        def invoke(name=name, **kwargs):
            calls.append(name)
            return AdapterResult(True, name, kwargs["model_override"], output_text=plan) if name == "claude" else limited(name)
        monkeypatch.setattr(adapter, "invoke", invoke)

    thread = client.post("/api/chats", json={
        "provider": "gemini", "project_dir": str(tmp_path), "dry_run": False, "orchestrator_enabled": True,
    }).json()["thread"]
    sent = client.post(f"/api/chats/{thread['id']}/messages", json={"content": "Planeje a verificação"})
    assert sent.is_success
    run = sent.json()["linked_run"]["run"]
    assert calls == run["provider_order"] == ["codex", "gemini", "claude"]
    assert run["status"] == "awaiting_approval"


def test_voice_429_keeps_context_and_already_spoken_segment(chat_env, monkeypatch):
    client, store, engine = chat_env
    thread = client.post("/api/chats", json={"provider": "gemini", "model": "gemini-4-neon-high"}).json()["thread"]
    tid = thread["id"]
    store.add_chat_message(thread_id=tid, role="user", content="Chame o arquivo de carteira.")
    monkeypatch.setattr(engine.adapters["gemini"], "resolve_agy_binary", lambda: "agy.exe")

    def stream(**kwargs):
        yield {"type": "delta", "text": "Primeiro passo."}
        yield {"type": "error", "error": "HTTP 429", "rate_limited": True, "rate_limit_reason": "HTTP 429"}

    monkeypatch.setattr("backend.orchestrator.chat_service.stream_agy_voice_turn", stream)
    codex = Mock(return_value=AdapterResult(True, "codex", "gpt-6-luna", output_text="Segundo passo.", session_id="voice-codex"))
    monkeypatch.setattr(engine.adapters["codex"], "invoke", codex)
    sent = client.post("/api/voice/call/turn", json={"thread_id": tid, "content": "Qual é o plano?"})
    events = [json.loads(line.removeprefix("data: ")) for line in sent.text.splitlines() if line.startswith("data: ")]
    assert [event["type"] for event in events] == ["delta", "delta", "done"]
    assert events[-1]["text"] == "Primeiro passo. Segundo passo."
    assert "carteira" in codex.call_args.kwargs["prompt"] and "Primeiro passo." in codex.call_args.kwargs["prompt"]
    assert store.get_chat_thread(tid)["cli_session_id"] == "voice-codex"
    assert store.list_chat_messages(tid)[-1]["content"] == events[-1]["text"]


def test_empty_execution_does_not_complete_and_result_is_saved(chat_env, tmp_path, monkeypatch):
    client, store, engine = chat_env
    thread = client.post("/api/chats", json={"dry_run": False}).json()["thread"]
    run = store.create_run(goal="Verificar tarefa", project_dir=str(tmp_path), chat_thread_id=thread["id"], provider_order=["codex"])
    store.update_chat_thread(thread["id"], linked_run_id=run["id"])
    store.create_checkpoints(run["id"], [{"seq": 1, "title": "Validação", "description": "Rodar os testes"}])
    monkeypatch.setattr(engine.adapters["codex"], "invoke", lambda **kw: AdapterResult(True, "codex", "model", denied_actions=["mcp"]))
    result = engine.execute_run_sync(run["id"])
    assert result["run"]["status"] == "failed"
    assert result["checkpoints"][0]["status"] != "completed"
    assert "Ações bloqueadas: mcp" in store.list_chat_messages(thread["id"])[-1]["content"]
    messages = client.get(f"/api/chats/{thread['id']}").json()["messages"]
    assert sum(message["id"] == f"result-{run['id']}" for message in messages) == 1


def test_quota_detection_ignores_a_successful_explanation_of_429():
    assert not detect_rate_limit('{"status":"SUCCESS","response":"HTTP 429 significa rate limit."}', "", 0)[0]
    assert detect_rate_limit('{"type":"result","is_error":true,"result":"You’ve hit your limit"}', "", 0)[0]


def test_cli_envelopes_without_assistant_text_are_not_execution_reports(chat_env):
    _, _, engine = chat_env
    codex = engine.adapters["codex"]
    claude = engine.adapters["claude"]
    lines = '\n'.join([
        '{"type":"thread.started","thread_id":"s1"}',
        '{"type":"item.completed","item":{"type":"reasoning","text":"interno"}}',
        '{"type":"turn.completed"}',
    ])
    assert codex.parse_output(lines, "") == ""
    assert codex.extract_session_id(lines) == "s1"
    assert claude.parse_output('{"type":"result","result":""}', "") == ""


def test_long_history_keeps_complete_transcript_when_inline_budget_is_exceeded(chat_env):
    client, store, _ = chat_env
    thread = client.post("/api/chats", json={}).json()["thread"]
    tid = thread["id"]
    store.add_chat_message(thread_id=tid, role="user", content="Decisão antiga " + "x" * 1000)
    store.add_chat_message(thread_id=tid, role="assistant", content="Resposta mais recente")
    context, dirs = client.app.state.chats._history_context(tid, store.list_chat_messages(tid), budget=60)
    assert "Resposta mais recente" in context and "Decisão antiga" not in context
    transcript = dirs[0] / "historico-da-conversa.txt"
    assert "Decisão antiga" in transcript.read_text(encoding="utf-8")
    store.add_chat_message(thread_id=tid, role="assistant", content="y" * 1000 + "Decisão final")
    context, _ = client.app.state.chats._history_context(tid, store.list_chat_messages(tid), budget=60)
    assert "Assistente (trecho final): " in context and "Decisão final" in context
    assert "y" * 1000 in transcript.read_text(encoding="utf-8")


def test_chat_failover_updates_thread_and_emits_live_target_immediately(chat_env, monkeypatch):
    client, store, engine = chat_env
    tid = client.post("/api/chats", json={
        "provider": "codex", "model": "gpt-6.2-sol", "effort": "high", "dry_run": False,
    }).json()["thread"]["id"]
    store.update_chat_thread(tid, service_tier="priority")

    published: list[dict] = []
    orig_publish = engine.bus.publish
    monkeypatch.setattr(engine.bus, "publish", lambda ev: (published.append(ev), orig_publish(ev))[1])

    mid_turn_thread: dict = {}

    def gemini_invoke(**kw):
        mid_turn_thread.update(store.get_chat_thread(tid) or {})
        cb = kw.get("on_stdout_line")
        if cb:
            cb(json.dumps({
                "event": "step_update",
                "step_update": {"state": "ACTIVE", "step_type": "tool", "tool_name": "run_command"},
            }))
        return AdapterResult(
            True, "gemini", kw["model_override"], effort=kw["effort_override"],
            output_text="Concluído no Gemini.", session_id="gem-live",
        )

    monkeypatch.setattr(engine.adapters["codex"], "invoke", Mock(return_value=limited("codex")))
    monkeypatch.setattr(engine.adapters["gemini"], "invoke", gemini_invoke)

    sent = client.post(f"/api/chats/{tid}/messages", json={"content": "Continuar"})
    assert sent.status_code == 200
    assert mid_turn_thread["provider"] == "gemini"
    assert mid_turn_thread["model"] != "gpt-6.2-sol"
    assert mid_turn_thread["service_tier"] == ""

    failover_events = [e for e in published if e["event_type"] == "tide.failover"]
    assert len(failover_events) == 1
    fp = failover_events[0]["payload"]
    assert fp["from_provider"] == "codex"
    assert fp["to_provider"] == "gemini"
    assert fp["to_model"] == mid_turn_thread["model"]
    assert fp["to_effort"] == mid_turn_thread["effort"]

    progress_events = [e for e in published if e["event_type"] == "chat.progress"]
    assert progress_events
    assert progress_events[0]["provider"] == "gemini"
    assert progress_events[0]["payload"]["model"] == mid_turn_thread["model"]
    assert progress_events[0]["payload"]["effort"] == mid_turn_thread["effort"]
