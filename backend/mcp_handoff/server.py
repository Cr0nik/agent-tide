"""Local MCP stdio server exposing Agent Tide's 5 Handoff tools."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

# Ensure repository root is importable when launched directly as a script
_REPO_ROOT = Path(__file__).resolve().parent.parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

try:
    from mcp.server.mcpserver import MCPServer
except ImportError:  # pragma: no cover - fallback for mcp v1
    from mcp.server.fastmcp import FastMCP as MCPServer  # type: ignore[no-redef]

from backend.db.store import StateStore
from backend.mcp_handoff.tools import HandoffToolbox


def build_mcp_server(db_path: Path | str | None = None) -> MCPServer:
    store = StateStore(db_path=db_path)
    toolbox = HandoffToolbox(store)
    mcp = MCPServer(
        name="agent-tide-handoff",
        instructions=(
            "Servidor MCP de Handoff do Agent Tide. Sempre inicie por read_state(run_id), "
            "respeite active_decisions, feche checkpoints com save_checkpoint e use "
            "flag_premise_flaw ao encontrar premissa quebrada no código."
        ),
    )

    @mcp.tool()
    def read_state(run_id: str) -> str:
        """Retorna payload mínimo: objetivo, checkpoint atual, último resumo, decisões ativas, itens [NÃO VERIFICADO] em aberto e arquivos alterados."""
        return json.dumps(toolbox.read_state(run_id), ensure_ascii=False)

    @mcp.tool()
    def save_checkpoint(
        checkpoint_id: str, summary: str, files_changed: list[str]
    ) -> str:
        """Valida critérios básicos e fecha a etapa/checkpoint atual."""
        return json.dumps(
            toolbox.save_checkpoint(checkpoint_id, summary, files_changed),
            ensure_ascii=False,
        )

    @mcp.tool()
    def log_decision(run_id: str, provider: str, topic: str, rationale: str) -> str:
        """Registra decisão arquitetural/técnica para o próximo provedor não desfazer escolhas anteriores."""
        return json.dumps(
            toolbox.log_decision(run_id, provider, topic, rationale),
            ensure_ascii=False,
        )

    @mcp.tool()
    def record_failure(checkpoint_id: str, error_summary: str) -> str:
        """Incrementa tentativas e sinaliza escalonamento automático ao atingir 2 falhas iguais."""
        return json.dumps(
            toolbox.record_failure(checkpoint_id, error_summary),
            ensure_ascii=False,
        )

    @mcp.tool()
    def flag_premise_flaw(
        run_id: str,
        checkpoint_id: str,
        finding: str,
        unverified_items: list[str] | None = None,
    ) -> str:
        """Interrompe a execução e reporta premissa quebrada ou contradição real encontrada no código."""
        return json.dumps(
            toolbox.flag_premise_flaw(
                run_id, checkpoint_id, finding, unverified_items or []
            ),
            ensure_ascii=False,
        )

    return mcp


def main() -> None:
    server = build_mcp_server()
    server.run(transport="stdio")


if __name__ == "__main__":
    main()
