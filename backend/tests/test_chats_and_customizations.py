"""Tests for verified power profiles (Neon/Hydrogen, Fable/Opus, Terra/Reserve),
direct chats, project-by-branch threads, and local customizations discovery."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

from fastapi.testclient import TestClient

from backend.app import create_app
from backend.db.store import StateStore
from backend.orchestrator.adapters.mock_cli import MockCLIAdapter
from backend.orchestrator.engine import OrchestratorEngine


def test_verified_power_profiles_and_effort_flags(tmp_path: Path) -> None:
    store = StateStore(db_path=tmp_path / "profiles.db")
    engine = OrchestratorEngine(store=store, home_dir=tmp_path, dry_run_step_delay_s=0.0)

    # 1. Gemini: Neon XHigh planner + Hydrogen High executor
    g_plan = engine.adapters["gemini"].resolve_profile("power", "planner")
    g_exec = engine.adapters["gemini"].resolve_profile("power", "executor")
    assert g_plan == ("gemini-4-neon-xhigh", "xhigh")
    assert g_exec == ("gemini-4-hydrogen-high", "high")

    agy_cmd = engine.adapters["gemini"].build_command(
        executable="agy.exe",
        stage="plan",
        model=g_plan[0],
        effort=g_plan[1],
        project_dir=tmp_path,
        prompt="Analise o projeto",
    )
    assert "--model" in agy_cmd and "gemini-4-neon-xhigh" in agy_cmd
    assert "--effort" in agy_cmd and "xhigh" in agy_cmd
    assert "--mode" in agy_cmd and "plan" in agy_cmd

    # 2. Claude: Fable XHigh planner + Opus High executor
    c_plan = engine.adapters["claude"].resolve_profile("power", "planner")
    c_exec = engine.adapters["claude"].resolve_profile("power", "executor")
    assert c_plan == ("fable", "xhigh")
    assert c_exec == ("opus", "high")

    cl_cmd = engine.adapters["claude"].build_command(
        executable="claude.cmd",
        stage="execute",
        model=c_exec[0],
        effort=c_exec[1],
        project_dir=tmp_path,
    )
    assert "--model" in cl_cmd and "opus" in cl_cmd
    assert "--effort" in cl_cmd and "high" in cl_cmd

    # Verify normal chat NEVER forces `--mode plan` / `--permission-mode plan`
    # AND NEVER passes `--disable-slash-commands` (so token-economy skills stay valid in every session)
    agy_chat_cmd = engine.adapters["gemini"].build_command(
        executable="agy.exe",
        stage="chat",
        model="gemini-3.8-flash-medium",
        effort="medium",
        project_dir=tmp_path,
        prompt="oi",
        session_id="conv-abc",
        lightweight_chat=True,
    )
    assert "--mode" not in agy_chat_cmd
    assert "--disable-slash-commands" not in agy_chat_cmd
    assert "--conversation" in agy_chat_cmd and "conv-abc" in agy_chat_cmd

    cl_chat_cmd = engine.adapters["claude"].build_command(
        executable="claude.cmd",
        stage="chat",
        model="sonnet",
        effort="medium",
        project_dir=tmp_path,
        session_id="sess-123",
        lightweight_chat=True,
    )
    assert "plan" not in cl_chat_cmd
    assert "--disable-slash-commands" not in cl_chat_cmd
    assert "--tools" in cl_chat_cmd and "" in cl_chat_cmd
    assert "--resume" in cl_chat_cmd and "sess-123" in cl_chat_cmd

    # 3. ChatGPT / Codex: GPT-5.6 Terra XHigh planner + GPT-Reserve High executor
    x_plan = engine.adapters["codex"].resolve_profile("power", "planner")
    x_exec = engine.adapters["codex"].resolve_profile("power", "executor")
    assert x_plan == ("gpt-5.6-terra", "xhigh")
    assert x_exec == ("gpt-reserve", "high")

    cx_cmd = engine.adapters["codex"].build_command(
        executable="codex.exe",
        stage="plan",
        model=x_plan[0],
        effort=x_plan[1],
        project_dir=tmp_path,
    )
    assert "-m" in cx_cmd and "gpt-5.6-terra" in cx_cmd
    assert 'model_reasoning_effort="xhigh"' in cx_cmd


def test_orchestrator_profile_is_saved_per_chat(tmp_path: Path) -> None:
    store = StateStore(db_path=tmp_path / "profiles.db")
    engine = OrchestratorEngine(store=store, home_dir=tmp_path, dry_run_step_delay_s=0)
    client = TestClient(create_app(store=store, engine=engine))
    settings = "/api/settings/orchestrator"
    assert client.put(settings, json={"mode": "standard", "cross_review": False}).is_success

    options = {"orchestrator_enabled": True, "dry_run": True, "project_dir": str(tmp_path)}
    chosen = client.post("/api/chats", json=options).json()["thread"]
    inherited = client.post("/api/chats", json=options).json()["thread"]
    chosen_path = f"/api/chats/{chosen['id']}"
    inherited_path = f"/api/chats/{inherited['id']}"
    assert inherited["orchestrator_mode"] == ""
    assert client.patch(chosen_path, json={"orchestrator_mode": "invalid"}).status_code == 422
    assert client.patch(chosen_path, json={"orchestrator_mode": "eco"}).is_success
    assert client.get(chosen_path).json()["thread"]["orchestrator_mode"] == "eco"

    def send_chat(path: str) -> dict:
        response = client.post(f"{path}/messages", json={"content": "Planejar validação de perfis"})
        assert response.is_success
        return response.json()["linked_run"]["run"]

    eco_run = send_chat(chosen_path)
    assert eco_run["mode"] == "eco"
    assert send_chat(inherited_path)["mode"] == "standard"
    assert client.get(settings).json()["mode"] == "standard"

    assert client.patch(chosen_path, json={"orchestrator_mode": "power"}).is_success
    assert store.get_run(eco_run["id"])["mode"] == "eco"
    promoted = client.post(f"{chosen_path}/promote", json={"cross_review": False})
    assert promoted.is_success
    assert promoted.json()["run"]["mode"] == "power"


def test_chats_project_branches_and_customizations_api(tmp_path: Path) -> None:
    # Seed isolated fake home with a skill and an MCP config
    fake_home = tmp_path / "home"
    skill_dir = fake_home / ".agents" / "skills" / "demo-skill"
    skill_dir.mkdir(parents=True)
    (skill_dir / "SKILL.md").write_text(
        "---\nname: demo-skill\ndescription: >-\n  Skill de teste isolada\n  com descrição multiline.\n---\n# Demo\nCorpo da skill.\n",
        encoding="utf-8",
    )
    (fake_home / ".gemini" / "config").mkdir(parents=True)
    (fake_home / ".gemini" / "config" / "mcp_config.json").write_text(
        json.dumps({
            "mcpServers": {
                "handoff": {"command": "python", "args": ["server.py"]},
                "secret-mcp": {"command": "npx", "args": ["-y", "demo-mcp", "--api-key", "sk-secret-12345"]},
            }
        }),
        encoding="utf-8",
    )

    # Seed isolated git repo with 2 branches
    repo = tmp_path / "demo_repo"
    repo.mkdir()
    git = shutil.which("git") or "git"
    subprocess.run([git, "init", "-b", "main"], cwd=str(repo), check=True, capture_output=True)
    subprocess.run([git, "config", "user.name", "Test"], cwd=str(repo), check=True, capture_output=True)
    subprocess.run([git, "config", "user.email", "t@example.com"], cwd=str(repo), check=True, capture_output=True)
    (repo / "README.md").write_text("# Demo\n", encoding="utf-8")
    subprocess.run([git, "add", "."], cwd=str(repo), check=True, capture_output=True)
    subprocess.run([git, "commit", "-m", "init"], cwd=str(repo), check=True, capture_output=True)

    store = StateStore(db_path=tmp_path / "chats.db")
    engine = OrchestratorEngine(
        store=store,
        home_dir=fake_home,
        mock_adapter=MockCLIAdapter(),
        dry_run_step_delay_s=0.0,
    )
    app = create_app(store=store, engine=engine, dry_run_step_delay_s=0.0)
    client = TestClient(app)

    # 1. Customizations overview discovers skills (multiline YAML descriptions) + MCPs (redacted secrets) + rules
    ov = client.get(f"/api/customizations/overview?project_dir={repo}")
    assert ov.status_code == 200
    ov_data = ov.json()
    demo_skill = next(s for s in ov_data["skills"] if s["name"] == "demo-skill")
    assert "Skill de teste isolada com descrição multiline." == demo_skill["description"]
    assert any(m["name"] == "handoff" for m in ov_data["mcps"])
    secret_mcp = next(m for m in ov_data["mcps"] if m["name"] == "secret-mcp")
    assert "sk-secret-12345" not in secret_mcp["args_preview"]
    assert "--api-key ••••" in secret_mcp["args_preview"]

    skill_path = next(s["path"] for s in ov_data["skills"] if s["name"] == "demo-skill")
    sk = client.get("/api/customizations/skill", params={"path": skill_path})
    assert sk.status_code == 200
    assert "Corpo da skill." in sk.json()["content"]

    # 2. Branches inspect & create new branch cleanly
    br = client.get("/api/projects/branches", params={"project_dir": str(repo)})
    assert br.status_code == 200
    assert br.json()["current_branch"] == "main"

    sw = client.post(
        "/api/projects/branches/switch",
        json={"project_dir": str(repo), "branch_name": "feat/chat-ui", "create_new": True},
    )
    assert sw.status_code == 200
    assert sw.json()["current_branch"] == "feat/chat-ui"

    # 3. Create Normal Chat & Project-by-Branch Chat, send message, promote to Run
    normal = client.post(
        "/api/chats",
        json={"kind": "normal", "provider": "claude", "model": "fable", "effort": "xhigh", "dry_run": True},
    )
    assert normal.status_code == 200
    nid = normal.json()["thread"]["id"]

    msg = client.post(
        f"/api/chats/{nid}/messages",
        json={"content": "Revise a arquitetura da fila de eventos."},
    )
    assert msg.status_code == 200
    assert len(msg.json()["messages"]) == 2
    assert msg.json()["messages"][1]["model"] == "fable"
    assert msg.json()["messages"][1]["effort"] == "xhigh"

    proj_chat = client.post(
        "/api/chats",
        json={
            "kind": "project_branch",
            "project_dir": str(repo),
            "provider": "gemini",
            "dry_run": True,
        },
    )
    assert proj_chat.status_code == 200
    assert proj_chat.json()["thread"]["branch_name"] == "feat/chat-ui"
    pid = proj_chat.json()["thread"]["id"]

    promoted = client.post(
        f"/api/chats/{pid}/promote",
        json={"mode": "power", "cross_review": True, "dry_run": True},
    )
    assert promoted.status_code == 200
    assert promoted.json()["run"]["mode"] == "power"
    assert promoted.json()["run"]["status"] == "awaiting_approval"

    # 4. Global Orchestrator Settings + Inline Switch inside Chat + Usage Summary
    s_put = client.put(
        "/api/settings/orchestrator",
        json={"mode": "power", "cross_review": True, "dry_run": True},
    )
    assert s_put.status_code == 200
    assert s_put.json()["mode"] == "power"

    orch_chat = client.post(
        "/api/chats",
        json={"kind": "normal", "provider": "gemini", "dry_run": True, "orchestrator_enabled": True},
    )
    assert orch_chat.status_code == 200
    oid = orch_chat.json()["thread"]["id"]
    sent_orch = client.post(
        f"/api/chats/{oid}/messages",
        json={"content": "Criar camada de cache resiliente com testes", "orchestrator_enabled": True},
    )
    assert sent_orch.status_code == 200
    assert sent_orch.json()["linked_run"] is not None
    assert sent_orch.json()["linked_run"]["run"]["status"] == "awaiting_approval"

    usage = client.get("/api/usage/summary")
    assert usage.status_code == 200
    assert len(usage.json()["providers"]) == 3

    # 5. Projects CRUD (no auto-seeding default project), Git Worktree creation & Plan Mode switch
    p_initial = client.get("/api/projects")
    assert p_initial.status_code == 200
    assert p_initial.json()["projects"] == []

    p_add = client.post("/api/projects", json={"path": str(repo)})
    assert p_add.status_code == 200
    assert any(p["name"] == "demo_repo" for p in p_add.json()["projects"])
    added_proj_id = p_add.json()["project"]["id"]

    p_del = client.delete(f"/api/projects/{added_proj_id}")
    assert p_del.status_code == 200
    assert p_del.json()["projects"] == []

    # Listing projects again after deletion must stay empty (never re-create default project)
    p_after_del = client.get("/api/projects")
    assert p_after_del.status_code == 200
    assert p_after_del.json()["projects"] == []

    p_readd = client.post("/api/projects", json={"path": str(repo)})
    assert p_readd.status_code == 200

    wt = client.post(
        "/api/projects/worktree",
        json={"project_dir": str(repo), "branch_name": "feat/wt-isolated"},
    )
    assert wt.status_code == 200
    assert wt.json()["ok"] is True
    assert Path(wt.json()["worktree_path"]).exists()

    plan_chat = client.post(
        "/api/chats",
        json={"kind": "normal", "provider": "gemini", "dry_run": True, "plan_mode": True},
    )
    assert plan_chat.status_code == 200
    assert plan_chat.json()["thread"]["plan_mode"] is True
    pl_msg = client.post(
        f"/api/chats/{plan_chat.json()['thread']['id']}/messages",
        json={"content": "Planejar módulo de auth", "plan_mode": True},
    )
    assert pl_msg.status_code == 200
    assert "Modo Plan" in pl_msg.json()["messages"][1]["content"]

    # 6. J.A.R.V.I.S voice presets, CPU/GPU capabilities, greeting, prompt & STT edge cases
    from backend.orchestrator.voice import (
        build_jarvis_greeting,
        build_jarvis_voice_prompt,
        clean_text_for_speech,
    )

    vp = client.get("/api/voice/presets")
    assert vp.status_code == 200
    presets = vp.json()["presets"]
    assert len(presets) == 4
    assert all("J.A.R.V.I.S" in p["label"] for p in presets)

    vc = client.get("/api/voice/capabilities")
    assert vc.status_code == 200
    caps = vc.json()
    assert caps["recommended_mode"] in {"cpu", "gpu"}
    assert caps["modes"]["cpu"]["available"] is True
    assert "gpu" in caps["modes"]

    g_plain = build_jarvis_greeting()
    g_proj = build_jarvis_greeting("agent-tide", user_name="Alex")
    assert "J.A.R.V.I.S" in g_plain and "fazer agora" in g_plain
    assert "Alex" in g_proj and "agent-tide" in g_proj

    p_first = build_jarvis_voice_prompt(
        "Quero revisar a API", is_first_turn=True, user_name="Alex", user_role="Dev"
    )
    assert "NÃO consulte" in p_first and "Alex" in p_first

    empty_stt = client.post(
        "/api/voice/transcribe",
        files={"audio": ("tiny.webm", b"123", "audio/webm")},
        data={"language": "pt", "compute_mode": "cpu"},
    )
    assert empty_stt.status_code == 200
    assert empty_stt.json()["text"] == ""

    corrupt_stt = client.post(
        "/api/voice/transcribe",
        files={"audio": ("bad.webm", b"not-a-valid-webm-stream" * 30, "audio/webm")},
        data={"language": "pt", "compute_mode": "cpu"},
    )
    assert corrupt_stt.status_code == 200
    assert corrupt_stt.json()["text"] == ""

    # Spoken TTS cleaner must turn dotted `J.A.R.V.I.S` into smooth `Javis` (never spell dots!)
    cleaned = clean_text_for_speech("**J.A.R.V.I.S** online: `ok` ```print(1)```")
    assert "**" not in cleaned and "```" not in cleaned
    assert "J.A.R.V.I.S" not in cleaned and "Javis" in cleaned

    # 7. Persistent User Profile & App Settings API + Zero-CPU browser voice warmup
    s0 = client.get("/api/settings/app")
    assert s0.status_code == 200
    assert s0.json()["voice_pronunciation"] == "Javis"
    assert s0.json()["chat_width"] == "wide"

    s1 = client.put(
        "/api/settings/app",
        json={
            "user_name": "Alex",
            "user_role": "Arquiteto",
            "user_context": "Prefiro respostas diretas em PT-BR.",
            "voice_engine_mode": "browser",
            "voice_pronunciation": "Javis",
            "chat_width": "full",
            "composer_height": 220,
        },
    )
    assert s1.status_code == 200
    assert s1.json()["user_name"] == "Alex"
    assert s1.json()["chat_width"] == "full"
    assert s1.json()["composer_height"] == 220

    warm_browser = client.post(
        "/api/voice/warmup",
        json={"compute_mode": "browser", "preset_id": "jarvis_pt"},
    )
    assert warm_browser.status_code == 200
    assert warm_browser.json()["actual_device"] == "browser"
    assert "Alex" in warm_browser.json()["greeting"]

    # 8. Chat Pin, Rename, Color & Custom Reorder persistence
    c1 = client.post("/api/chats", json={"kind": "normal", "title": "Chat Alpha", "dry_run": True}).json()["thread"]["id"]
    c2 = client.post("/api/chats", json={"kind": "normal", "title": "Chat Beta", "dry_run": True}).json()["thread"]["id"]

    # Rename + color + pin c1
    patched = client.patch(
        f"/api/chats/{c1}",
        json={"title": "Chat Alpha Renomeado", "color": "violet", "pinned": True},
    )
    assert patched.status_code == 200
    t1 = patched.json()["thread"]
    assert t1["title"] == "Chat Alpha Renomeado"
    assert t1["color"] == "violet"
    assert t1["pinned"] is True

    # Pinned chat appears first in list
    listed = client.get("/api/chats").json()["threads"]
    assert listed[0]["id"] == c1

    # Unpin c1 and reorder explicitly [c1, c2] vs [c2, c1]
    client.patch(f"/api/chats/{c1}", json={"pinned": False})
    reordered = client.post("/api/chats/reorder", json={"thread_ids": [c2, c1]})
    assert reordered.status_code == 200
    ids_after = [t["id"] for t in reordered.json()["threads"]]
    assert ids_after.index(c2) < ids_after.index(c1)

    reordered2 = client.post("/api/chats/reorder", json={"thread_ids": [c1, c2]})
    ids_after2 = [t["id"] for t in reordered2.json()["threads"]]
    assert ids_after2.index(c1) < ids_after2.index(c2)


def test_adapter_web_browser_and_attachment_flags(tmp_path: Path) -> None:
    store = StateStore(db_path=tmp_path / "caps.db")
    engine = OrchestratorEngine(store=store, home_dir=tmp_path, dry_run_step_delay_s=0.0)
    att_dir = tmp_path / "attachments" / "chat-1"
    att_dir.mkdir(parents=True)
    img_path = att_dir / "shot.png"
    img_path.write_bytes(b"\x89PNG\r\n\x1a\n")

    # 1. Antigravity (`agy.exe`) with web + browser + attachments
    agy_cmd = engine.adapters["gemini"].build_command(
        executable="agy.exe",
        stage="chat",
        model="gemini-4-neon-xhigh",
        effort="high",
        project_dir=tmp_path,
        prompt="pesquise e abra o navegador",
        allow_web_search=True,
        allow_browser=True,
        extra_dirs=[att_dir],
    )
    assert "--mode" in agy_cmd and "auto" in agy_cmd
    assert "--dangerously-skip-permissions" in agy_cmd
    assert "--add-dir" in agy_cmd and str(att_dir) in agy_cmd

    # 2. Gemini CLI fallback (`gemini.cmd`)
    gem_cmd = engine.adapters["gemini"].build_command(
        executable="gemini.cmd",
        stage="chat",
        model="gemini-3.1-pro-preview",
        project_dir=tmp_path,
        allow_web_search=True,
        allow_browser=True,
        extra_dirs=[att_dir],
    )
    assert "--approval-mode" in gem_cmd and "yolo" in gem_cmd
    assert "--include-directories" in gem_cmd and str(att_dir) in gem_cmd

    # 3. Claude Code (`claude.cmd`): Playwright MCP browser mode vs search-only mode
    cl_browser = engine.adapters["claude"].build_command(
        executable="claude.cmd",
        stage="chat",
        model="opus",
        effort="high",
        project_dir=tmp_path,
        lightweight_chat=True,
        allow_web_search=True,
        allow_browser=True,
        extra_dirs=[att_dir],
    )
    assert "--chrome" not in cl_browser
    assert "--permission-mode" in cl_browser and "bypassPermissions" in cl_browser
    assert "--disallowedTools" not in cl_browser
    assert "--tools" not in cl_browser
    assert "--add-dir" in cl_browser and str(att_dir) in cl_browser

    cl_web_only = engine.adapters["claude"].build_command(
        executable="claude.cmd",
        stage="chat",
        model="sonnet",
        project_dir=tmp_path,
        lightweight_chat=True,
        allow_web_search=True,
        allow_browser=False,
    )
    assert "--chrome" not in cl_web_only
    assert "--allowedTools" in cl_web_only and "WebSearch" in cl_web_only
    assert "--disallowedTools" in cl_web_only and "mcp__playwright__*" in cl_web_only

    # 4. Codex (`codex.exe`): --search before exec, full-access for browser, --add-dir & -i image
    cx_cmd = engine.adapters["codex"].build_command(
        executable="codex.exe",
        stage="chat",
        model="gpt-5.6-terra",
        effort="high",
        project_dir=tmp_path,
        allow_web_search=True,
        allow_browser=True,
        extra_dirs=[att_dir],
        image_paths=[img_path],
    )
    assert cx_cmd.index("--search") < cx_cmd.index("exec")
    assert "-s" in cx_cmd and "danger-full-access" in cx_cmd
    assert "--skip-git-repo-check" in cx_cmd
    assert "--add-dir" in cx_cmd and str(att_dir) in cx_cmd
    assert "-i" in cx_cmd and str(img_path) in cx_cmd


def test_chat_file_attachments_and_session_capabilities_api(tmp_path: Path) -> None:
    store = StateStore(db_path=tmp_path / "att_api.db")
    engine = OrchestratorEngine(
        store=store,
        home_dir=tmp_path / "home",
        mock_adapter=MockCLIAdapter(),
        dry_run_step_delay_s=0.0,
    )
    app = create_app(store=store, engine=engine, dry_run_step_delay_s=0.0)
    client = TestClient(app)

    # 1. New chat defaults to web_search_enabled=True & browser_enabled=True
    created = client.post("/api/chats", json={"kind": "normal", "dry_run": True})
    assert created.status_code == 200
    thread = created.json()["thread"]
    tid = thread["id"]
    assert thread["web_search_enabled"] is True
    assert thread["browser_enabled"] is True

    # 2. Toggle capabilities cleanly via PATCH
    patched = client.patch(
        f"/api/chats/{tid}",
        json={"web_search_enabled": True, "browser_enabled": False},
    )
    assert patched.status_code == 200
    assert patched.json()["thread"]["browser_enabled"] is False
    client.patch(f"/api/chats/{tid}", json={"browser_enabled": True})

    # 3. Upload text + image attachments
    png_bytes = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR"
    up = client.post(
        f"/api/chats/{tid}/attachments",
        files=[
            ("files", ("notes.txt", b"conteudo de teste 123", "text/plain")),
            ("files", ("screen.png", png_bytes, "image/png")),
        ],
    )
    assert up.status_code == 200
    atts = up.json()["attachments"]
    assert len(atts) == 2
    txt_att = next(a for a in atts if a["original_name"] == "notes.txt")
    img_att = next(a for a in atts if a["original_name"] == "screen.png")
    assert txt_att["is_image"] is False
    assert img_att["is_image"] is True

    # 4. Serve uploaded attachment bytes safely
    dl = client.get(img_att["url"])
    assert dl.status_code == 200
    assert dl.content == png_bytes

    # 5. Send message with attachments only (empty text allowed!)
    sent = client.post(
        f"/api/chats/{tid}/messages",
        json={"content": "", "attachment_ids": [txt_att["id"], img_att["id"]]},
    )
    assert sent.status_code == 200
    snap = sent.json()
    assert len(snap["messages"]) == 2
    user_msg, assistant_msg = snap["messages"][0], snap["messages"][1]
    assert len(user_msg["metadata"]["attachments"]) == 2
    assert "notes.txt" in assistant_msg["content"]
    assert "screen.png" in assistant_msg["content"]
    assert "Pesquisa Web" in assistant_msg["content"]
    assert "Navegador" in assistant_msg["content"]

    # 6. Delete individual staged attachment & delete thread cleans disk folder
    up2 = client.post(
        f"/api/chats/{tid}/attachments",
        files=[("files", ("temp.md", b"# temp", "text/markdown"))],
    )
    temp_id = up2.json()["attachments"][0]["id"]
    del_att = client.delete(f"/api/chats/{tid}/attachments/{temp_id}")
    assert del_att.status_code == 200
    assert client.get(f"/api/chats/{tid}/attachments/{temp_id}").status_code == 404

    att_dir = tmp_path / "attachments" / tid
    assert att_dir.exists()
    del_thread = client.delete(f"/api/chats/{tid}")
    assert del_thread.status_code == 200
    assert not att_dir.exists()


def test_chat_permission_modes_cli_flags_and_api(tmp_path: Path) -> None:
    store = StateStore(db_path=tmp_path / "perm_modes.db")
    engine = OrchestratorEngine(
        store=store,
        home_dir=tmp_path / "home",
        mock_adapter=MockCLIAdapter(),
        dry_run_step_delay_s=0.0,
    )

    # 1. Antigravity (agy.exe) flag mapping for review / default / auto / turbo
    agy_review = engine.adapters["gemini"].build_command(
        executable="agy.exe", stage="chat", model="gemini-4-neon-xhigh", project_dir=tmp_path, permission_mode="review"
    )
    assert "--mode" in agy_review and agy_review[agy_review.index("--mode") + 1] == "plan"
    assert "--dangerously-skip-permissions" not in agy_review

    agy_default = engine.adapters["gemini"].build_command(
        executable="agy.exe", stage="chat", model="gemini-4-neon-xhigh", project_dir=tmp_path, permission_mode="default"
    )
    assert "--mode" in agy_default and agy_default[agy_default.index("--mode") + 1] == "accept-edits"
    assert "--sandbox" in agy_default

    agy_auto = engine.adapters["gemini"].build_command(
        executable="agy.exe", stage="chat", model="gemini-4-neon-xhigh", project_dir=tmp_path, permission_mode="auto"
    )
    assert "--mode" in agy_auto and agy_auto[agy_auto.index("--mode") + 1] == "auto"
    assert "--dangerously-skip-permissions" not in agy_auto

    agy_turbo = engine.adapters["gemini"].build_command(
        executable="agy.exe", stage="chat", model="gemini-4-neon-xhigh", project_dir=tmp_path, permission_mode="turbo"
    )
    assert "--mode" in agy_turbo and agy_turbo[agy_turbo.index("--mode") + 1] == "auto"
    assert "--dangerously-skip-permissions" in agy_turbo

    # 2. Claude Code flag mapping
    cl_review = engine.adapters["claude"].build_command(
        executable="claude.cmd", stage="chat", model="opus", project_dir=tmp_path, permission_mode="review"
    )
    assert "--permission-mode" in cl_review and cl_review[cl_review.index("--permission-mode") + 1] == "plan"

    cl_default = engine.adapters["claude"].build_command(
        executable="claude.cmd", stage="chat", model="opus", project_dir=tmp_path, permission_mode="default"
    )
    assert "--permission-mode" in cl_default and cl_default[cl_default.index("--permission-mode") + 1] == "acceptEdits"

    cl_auto = engine.adapters["claude"].build_command(
        executable="claude.cmd", stage="chat", model="opus", project_dir=tmp_path, permission_mode="auto", allow_browser=True
    )
    assert "--permission-mode" in cl_auto and cl_auto[cl_auto.index("--permission-mode") + 1] == "auto"
    assert "--allowedTools" in cl_auto and "mcp__playwright__*" in cl_auto

    cl_turbo = engine.adapters["claude"].build_command(
        executable="claude.cmd", stage="chat", model="opus", project_dir=tmp_path, permission_mode="turbo", allow_browser=True
    )
    assert "--permission-mode" in cl_turbo and cl_turbo[cl_turbo.index("--permission-mode") + 1] == "bypassPermissions"
    assert "--disallowedTools" not in cl_turbo

    cl_turbo_no_browser = engine.adapters["claude"].build_command(
        executable="claude.cmd", stage="chat", model="opus", project_dir=tmp_path, permission_mode="turbo", allow_browser=False
    )
    assert "--disallowedTools" in cl_turbo_no_browser and "mcp__playwright__*" in cl_turbo_no_browser

    # 3. Codex flag mapping (including browser disable toggle when playwright MCP is configured)
    codex_cfg = tmp_path / "home" / ".codex" / "config.toml"
    codex_cfg.parent.mkdir(parents=True, exist_ok=True)
    codex_cfg.write_text('[mcp_servers.playwright]\ncommand = "playwright-mcp"\n', encoding="utf-8")

    cx_review = engine.adapters["codex"].build_command(
        executable="codex.exe", stage="chat", model="gpt-5.6-terra", project_dir=tmp_path, permission_mode="review"
    )
    assert cx_review[cx_review.index("-s") + 1] == "read-only"

    cx_default = engine.adapters["codex"].build_command(
        executable="codex.exe", stage="chat", model="gpt-5.6-terra", project_dir=tmp_path, permission_mode="default"
    )
    assert cx_default[cx_default.index("-s") + 1] == "workspace-write"
    assert "mcp_servers.playwright.enabled=false" in cx_default

    cx_default_browser = engine.adapters["codex"].build_command(
        executable="codex.exe", stage="chat", model="gpt-5.6-terra", project_dir=tmp_path, permission_mode="default", allow_browser=True
    )
    assert cx_default_browser[cx_default_browser.index("-s") + 1] == "danger-full-access"
    assert "mcp_servers.playwright.enabled=false" not in cx_default_browser

    cx_turbo = engine.adapters["codex"].build_command(
        executable="codex.exe", stage="chat", model="gpt-5.6-terra", project_dir=tmp_path, permission_mode="turbo"
    )
    assert cx_turbo[cx_turbo.index("-s") + 1] == "danger-full-access"

    # 4. API persistence + validation
    app = create_app(store=store, engine=engine, dry_run_step_delay_s=0.0)
    client = TestClient(app)

    created = client.post("/api/chats", json={"kind": "normal", "dry_run": True})
    assert created.status_code == 200
    tid = created.json()["thread"]["id"]
    assert created.json()["thread"]["permission_mode"] == "turbo"

    patched = client.patch(f"/api/chats/{tid}", json={"permission_mode": "review"})
    assert patched.status_code == 200
    assert patched.json()["thread"]["permission_mode"] == "review"

    bad = client.patch(f"/api/chats/{tid}", json={"permission_mode": "invalid_mode"})
    assert bad.status_code == 422

    sent = client.post(
        f"/api/chats/{tid}/messages",
        json={"content": "teste de modo", "permission_mode": "auto"},
    )
    assert sent.status_code == 200
    snap = sent.json()
    assert snap["thread"]["permission_mode"] == "auto"
    assert snap["messages"][1]["metadata"]["permission_mode"] == "auto"
    assert "Auto" in snap["messages"][1]["content"]


def test_dry_run_sync_retired_profile_fallback_and_title_truncation(tmp_path: Path) -> None:
    from backend.orchestrator.chat_service import _derive_chat_title

    store = StateStore(db_path=tmp_path / "sync_test.db")
    engine = OrchestratorEngine(store=store, home_dir=tmp_path, dry_run_step_delay_s=0.0)
    app = create_app(store=store, engine=engine, dry_run_step_delay_s=0.0)
    client = TestClient(app)

    # 1. Both settings start with dry_run=False and stay synced bi-directionally
    assert client.get("/api/settings/orchestrator").json()["dry_run"] is False
    assert client.get("/api/settings/app").json()["default_dry_run"] is False

    assert client.put("/api/settings/orchestrator", json={"dry_run": True}).json()["dry_run"] is True
    assert client.get("/api/settings/app").json()["default_dry_run"] is True

    assert client.put("/api/settings/app", json={"default_dry_run": False}).json()["default_dry_run"] is False
    assert client.get("/api/settings/orchestrator").json()["dry_run"] is False

    # 2. Retired profile model falls back to live catalog model when catalog is populated
    adapter = engine.adapters["gemini"]
    orig_profiles = adapter.config.get("profiles")
    try:
        adapter.config["profiles"] = {
            "eco": {"executor": {"model": "gemini-3.8-retired-model", "effort": "medium"}}
        }
        adapter._model_catalog = {
            "gemini-4-hydrogen-medium": {
                "id": "gemini-4-hydrogen-medium",
                "label": "Gemini 4 Hydrogen",
                "default_effort": "medium",
                "supported_efforts": ["low", "medium", "high"],
                "effort_models": {"medium": "gemini-4-hydrogen-medium"},
            }
        }
        resolved_model, resolved_effort = adapter.resolve_profile("eco", "executor")
    finally:
        adapter.config["profiles"] = orig_profiles
    assert resolved_model == "gemini-4-hydrogen-medium"
    assert resolved_effort == "medium"

    # 3. Auto-derived chat title truncates cleanly on word boundary with ellipsis
    long_prompt = "Critique a arquitetura atual e liste riscos e pontos [NÃO VERIFICADO] antes de alterar código."
    title = _derive_chat_title(long_prompt, [])
    assert title.endswith("…")
    assert len(title) <= 57
    assert not title.endswith("[NÃ")
    assert "pontos…" in title
    assert _derive_chat_title("Curto", []) == "Curto"


def test_sanitize_assistant_output_strips_openai_pua_and_citations(tmp_path: Path) -> None:
    from backend.orchestrator.adapters.base import sanitize_assistant_output
    from backend.orchestrator.voice import clean_text_for_speech

    raw_weather = (
        "Hoje, em \ue200entity\ue202[\"location\",\"Belo Horizonte\",\"city\"]\ue201, "
        "está **22 °C**. Há **alerta amarelo** e granizo. \ue200cite\ue202turn0forecast0\ue201"
    )
    cleaned = sanitize_assistant_output(raw_weather)
    assert cleaned == "Hoje, em Belo Horizonte, está **22 °C**. Há **alerta amarelo** e granizo."
    assert "\ue200" not in cleaned and "\ue201" not in cleaned and "turn0forecast0" not in cleaned

    # Mid-sentence cite + bracket citation + ANSI escape
    mid = "\x1b[32mResumo\x1b[0m \ue200cite\ue202turn0search0\ue202turn0search1\ue201 final【4:0†source】."
    assert sanitize_assistant_output(mid) == "Resumo final."

    # Codex parse_output automatically sanitizes JSONL agent_message
    store = StateStore(db_path=tmp_path / "pua_codex.db")
    engine = OrchestratorEngine(store=store, home_dir=tmp_path, dry_run_step_delay_s=0.0)
    codex_jsonl = json.dumps({
        "type": "item.completed",
        "item": {"type": "agent_message", "text": raw_weather},
    })
    assert engine.adapters["codex"].parse_output(codex_jsonl, "") == cleaned

    # TTS speech cleaner also strips historical PUA tokens
    spoken = clean_text_for_speech(raw_weather)
    assert "turn0forecast0" not in spoken
    assert "cite" not in spoken.lower()
    assert "Belo Horizonte" in spoken


def test_agy_usage_includes_cache_and_computes_per_turn_delta(tmp_path: Path, monkeypatch) -> None:
    from backend.orchestrator.adapters.base import AdapterResult

    store = StateStore(db_path=tmp_path / "agy_usage.db")
    engine = OrchestratorEngine(store=store, home_dir=tmp_path, dry_run_step_delay_s=0.0)
    app = create_app(store=store, engine=engine, dry_run_step_delay_s=0.0)
    client = TestClient(app)

    # 1. `agy` result.usage reports uncached input + separate cache_read_tokens -> total includes cache
    agy_stdout = json.dumps({
        "event": "result",
        "result": {
            "response": "OK",
            "usage": {"input_tokens": 500, "output_tokens": 100, "cache_read_tokens": 2000},
        },
    })
    assert engine.adapters["gemini"].extract_usage(agy_stdout) == {
        "input_tokens": 2500,
        "output_tokens": 100,
        "cache_read_tokens": 2000,
        "total_tokens": 2600,
    }

    # 2. Resumed `agy` conversation subtracts previous cumulative snapshot for per-turn usage
    calls = [
        AdapterResult(
            ok=True,
            provider="gemini",
            model="gemini-4-neon-xhigh",
            effort="xhigh",
            output_text="Primeiro turno",
            session_id="11111111-1111-1111-1111-111111111111",
            usage={"input_tokens": 2500, "output_tokens": 100, "cache_read_tokens": 2000, "total_tokens": 2600},
        ),
        AdapterResult(
            ok=True,
            provider="gemini",
            model="gemini-4-neon-xhigh",
            effort="xhigh",
            output_text="Segundo turno curto",
            session_id="11111111-1111-1111-1111-111111111111",
            usage={"input_tokens": 3100, "output_tokens": 140, "cache_read_tokens": 2500, "total_tokens": 3240},
        ),
    ]
    monkeypatch.setattr(engine, "_is_provider_usable", lambda provider, dry_run=False: True)
    monkeypatch.setattr(engine.adapters["gemini"], "invoke", lambda **kwargs: calls.pop(0))

    tid = client.post("/api/chats", json={"provider": "gemini", "dry_run": False}).json()["thread"]["id"]
    t1 = client.post(f"/api/chats/{tid}/messages", json={"content": "oi 1"}).json()
    assert t1["messages"][-1]["metadata"]["usage"] == {
        "input_tokens": 2500,
        "output_tokens": 100,
        "cache_read_tokens": 2000,
        "total_tokens": 2600,
    }

    t2 = client.post(f"/api/chats/{tid}/messages", json={"content": "oi 2"}).json()
    assert t2["messages"][-1]["metadata"]["usage"] == {
        "input_tokens": 600,
        "output_tokens": 40,
        "cache_read_tokens": 500,
        "total_tokens": 640,
    }


def test_artifact_image_inline_csp_and_attachment_download(tmp_path: Path) -> None:
    from backend.orchestrator.artifacts import collect_outputs, output_folder

    store = StateStore(db_path=tmp_path / "artifacts_dl.db")
    engine = OrchestratorEngine(store=store, home_dir=tmp_path, dry_run_step_delay_s=0.0)
    app = create_app(store=store, engine=engine, dry_run_step_delay_s=0.0)
    client = TestClient(app)

    tid = client.post("/api/chats", json={"provider": "codex", "dry_run": True}).json()["thread"]["id"]
    mid = "msg-img-qa-1"
    folder = output_folder(store.db_path, tid, mid)
    folder.mkdir(parents=True, exist_ok=True)
    png_bytes = (
        b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
        b"\x08\x02\x00\x00\x00\x90wS\xde\x00\x00\x00\x0cIDATx\x9cc\xf8\xcf\xc0\x00\x00"
        b"\x03\x01\x01\x00\x18\xdd\x8d\xb0\x00\x00\x00\x00IEND\xaeB`\x82"
    )
    (folder / "previsao-bh-hoje.png").write_bytes(png_bytes)
    (folder / "relatorio.html").write_text("<h1>OK</h1>", encoding="utf-8")

    _, meta = collect_outputs(folder, "Pronto.", browser=False)
    store.add_chat_message(thread_id=tid, role="assistant", content="Pronto.", metadata=meta, message_id=mid)

    # Raster image inline: CSP allows 'self' (Firefox ImageDocument works) and no sandbox block
    res_inline = client.get(f"/api/chats/{tid}/artifacts/{mid}/previsao-bh-hoje.png")
    assert res_inline.status_code == 200
    assert res_inline.content == png_bytes
    assert "inline" in res_inline.headers["content-disposition"]
    assert "img-src 'self' data:" in res_inline.headers["content-security-policy"]
    assert "sandbox" not in res_inline.headers["content-security-policy"]

    # Raster image with ?download=1: triggers direct attachment download
    res_dl = client.get(f"/api/chats/{tid}/artifacts/{mid}/previsao-bh-hoje.png?download=1")
    assert res_dl.status_code == 200
    assert "attachment" in res_dl.headers["content-disposition"]
    assert "previsao-bh-hoje.png" in res_dl.headers["content-disposition"]

    # HTML artifact keeps strict sandbox CSP
    res_html = client.get(f"/api/chats/{tid}/artifacts/{mid}/relatorio.html")
    assert res_html.status_code == 200
    assert "sandbox allow-scripts" in res_html.headers["content-security-policy"]
