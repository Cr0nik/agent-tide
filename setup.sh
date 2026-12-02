#!/usr/bin/env bash
# Agent Tide — Bootstrap 100% autoconfigurável para macOS / Linux (clone-ready, zero download manual).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$REPO_ROOT"

FIX_GEMINI_OAUTH=0
SKIP_TOOL_INSTALL=0
for arg in "$@"; do
  case "$arg" in
    --fix-gemini-oauth) FIX_GEMINI_OAUTH=1 ;;
    --skip-tool-install|--no-install) SKIP_TOOL_INSTALL=1 ;;
  esac
done

echo ""
echo "=== Agent Tide — Setup Portátil Autoconfigurável ==="
echo "Diretório: $REPO_ROOT"

PYTHON_BIN=""
if command -v python3 >/dev/null 2>&1; then
  PYTHON_BIN="python3"
elif command -v python >/dev/null 2>&1; then
  PYTHON_BIN="python"
else
  echo "Erro: Python 3.11+ ausente no PATH." >&2
  exit 1
fi

for tool in node npm; do
  if ! command -v "$tool" >/dev/null 2>&1; then
    echo "Erro: pré-requisito ausente no PATH: $tool." >&2
    exit 1
  fi
done

VENV_PYTHON="$REPO_ROOT/.venv/bin/python"
if [ ! -x "$VENV_PYTHON" ]; then
  echo ""
  echo "[1/5] Criando ambiente virtual .venv..."
  if command -v uv >/dev/null 2>&1; then
    uv venv .venv
  else
    "$PYTHON_BIN" -m venv .venv
  fi
else
  echo ""
  echo "[1/5] Ambiente virtual .venv já existe."
fi

echo "[2/5] Instalando dependências Python (backend/requirements.txt)..."
if command -v uv >/dev/null 2>&1; then
  uv pip install --python "$VENV_PYTHON" -r "$REPO_ROOT/backend/requirements.txt"
else
  "$VENV_PYTHON" -m pip install --upgrade pip
  "$VENV_PYTHON" -m pip install -r "$REPO_ROOT/backend/requirements.txt"
fi

echo ""
echo "[3/5] Instalando dependências Frontend (npm install)..."
(cd "$REPO_ROOT/frontend" && npm install --no-audit --no-fund)

echo ""
echo "[4/5] Inicializando banco SQLite WAL (data/agent_tide.db)..."
"$VENV_PYTHON" -c "from backend.db.store import StateStore; s = StateStore(); print('SQLite pronto | journal_mode =', s.get_journal_mode())"

echo ""
echo "[5/5] Autoconfigurando stack (CodeGraph, Context Mode, Playwright MCP, RTK, Skills, Regras e MCPs)..."
BOOT_ARGS=("$REPO_ROOT/backend/scripts/bootstrap_economy.py" "--workspace" "$REPO_ROOT")
[ "$FIX_GEMINI_OAUTH" -eq 1 ] && BOOT_ARGS+=("--fix-gemini-oauth")
[ "$SKIP_TOOL_INSTALL" -eq 1 ] && BOOT_ARGS+=("--no-install")
"$VENV_PYTHON" "${BOOT_ARGS[@]}"

echo ""
echo "=== Diagnóstico Final de Provedores ==="
"$VENV_PYTHON" -c "
from backend.orchestrator.engine import OrchestratorEngine
eng = OrchestratorEngine()
for p in eng.list_providers_status(refresh=True, include_quota=False):
    eco = ', '.join(f'{k}={v}' for k, v in p['economy'].items())
    active = sum(1 for v in p['economy'].values() if v == 'active')
    total = len(p['economy'])
    print(f\"- {p['display_name']:8s} | status={p['status']:13s} | eco={active}/{total} ({eco})\")
"

echo ""
echo "Setup concluído! Execute ./start.sh para abrir o Agent Tide."
