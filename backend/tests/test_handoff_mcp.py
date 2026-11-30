"""Tests for SQLite WAL store and all 5 Handoff MCP tools."""

from __future__ import annotations

from pathlib import Path

from backend.db.store import StateStore
from backend.mcp_handoff.server import build_mcp_server
from backend.mcp_handoff.tools import HandoffToolbox


def test_sqlite_wal_and_handoff_tools(tmp_path: Path) -> None:
    db_file = tmp_path / "test_tide.db"
    store = StateStore(db_path=db_file)
    assert store.get_journal_mode() == "wal"

    toolbox = HandoffToolbox(store)
    run = store.create_run(goal="Implementar parser resiliente", project_dir=str(tmp_path))
    cps = store.create_checkpoints(
        run["id"],
        [
            {"seq": 1, "title": "Base", "description": "Criar base", "acceptance_criteria": "Testes verdes"},
            {"seq": 2, "title": "Integração", "description": "Integrar", "acceptance_criteria": "Sem falhas"},
        ],
    )
    cp1, cp2 = cps[0], cps[1]

    # 1. log_decision
    dec = toolbox.log_decision(run["id"], "gemini", "Schema WAL", "Usar WAL para concorrência segura.")
    assert dec["ok"] is True

    # 2. read_state minimal payload
    state = toolbox.read_state(run["id"])
    assert state["goal"] == "Implementar parser resiliente"
    assert state["current_checkpoint"]["id"] == cp1["id"]
    assert len(state["active_decisions"]) == 1
    assert state["active_decisions"][0]["topic"] == "Schema WAL"

    # 3. record_failure -> 1st failure does not escalate, 2nd identical failure escalates!
    f1 = toolbox.record_failure(cp1["id"], "TypeError: expected str got None")
    assert f1["ok"] is True
    assert f1["attempts"] == 1
    assert f1["same_error_count"] == 1
    assert f1["should_escalate"] is False

    f2 = toolbox.record_failure(cp1["id"], "  typeerror: expected str got none ")
    assert f2["ok"] is True
    assert f2["attempts"] == 2
    assert f2["same_error_count"] == 2
    assert f2["should_escalate"] is True
    assert f2["model_tier"] == "escalation"

    # 4. save_checkpoint rejects empty summary, accepts valid summary
    bad_save = toolbox.save_checkpoint(cp1["id"], "ok", [])
    assert bad_save["ok"] is False

    saved = toolbox.save_checkpoint(cp1["id"], "Base criada e validada com pytest.", ["src/base.py"])
    assert saved["ok"] is True
    assert saved["next_checkpoint_id"] == cp2["id"]

    # 5. flag_premise_flaw pauses execution and records [NÃO VERIFICADO] items
    flaw = toolbox.flag_premise_flaw(
        run["id"],
        cp2["id"],
        "Arquivo de schema real exige campo `version` obrigatório.",
        ["[NÃO VERIFICADO] Impacto em clientes v1"],
        provider="claude",
    )
    assert flaw["ok"] is True
    assert flaw["paused"] is True
    assert flaw["run_status"] == "paused_flaw"
    assert flaw["unverified_recorded"] == 1

    post_state = toolbox.read_state(run["id"])
    assert post_state["status"] == "paused_flaw"
    assert post_state["files_changed"] == ["src/base.py"]
    assert len(post_state["open_unverified"]) == 1
    assert len(post_state["open_flaws"]) == 1


def test_mcp_server_registers_all_5_tools(tmp_path: Path) -> None:
    server = build_mcp_server(db_path=tmp_path / "mcp_test.db")
    assert server is not None
    # Verify tool registry exposes all 5 expected tool names
    tools_dict = getattr(server, "_tool_manager", None)
    if tools_dict and hasattr(tools_dict, "_tools"):
        names = set(tools_dict._tools.keys())
        assert names == {
            "read_state",
            "save_checkpoint",
            "log_decision",
            "record_failure",
            "flag_premise_flaw",
        }
