#!/usr/bin/env bash
# Agent Tide — Autoconfigura no 1º uso e inicia backend FastAPI (8420) + frontend Vite (5173).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BACKEND_PORT="${BACKEND_PORT:-8420}"
FRONTEND_PORT="${FRONTEND_PORT:-5173}"
VENV_PYTHON="$REPO_ROOT/.venv/bin/python"
FRONTEND_DIR="$REPO_ROOT/frontend"

if [ ! -x "$VENV_PYTHON" ] || [ ! -d "$FRONTEND_DIR/node_modules" ]; then
  echo "Primeiro uso detectado — executando autoconfiguração completa (setup.sh)..."
  bash "$REPO_ROOT/setup.sh"
fi

echo "Iniciando Agent Tide..."
echo "  Backend : http://127.0.0.1:$BACKEND_PORT"
echo "  Frontend: http://127.0.0.1:$FRONTEND_PORT"

cd "$REPO_ROOT"
"$VENV_PYTHON" -m uvicorn backend.app:app --host 127.0.0.1 --port "$BACKEND_PORT" &
BACKEND_PID=$!

(cd "$FRONTEND_DIR" && npm run dev -- --port "$FRONTEND_PORT" --host 127.0.0.1) &
FRONTEND_PID=$!

cleanup() {
  echo ""
  echo "Encerrando Agent Tide..."
  kill "$FRONTEND_PID" "$BACKEND_PID" 2>/dev/null || true
}
trap cleanup EXIT INT TERM

for _ in $(seq 1 25); do
  sleep 0.4
  if curl -fsS "http://127.0.0.1:$BACKEND_PORT/api/health" >/dev/null 2>&1; then
    echo ""
    echo "Agent Tide ativo em http://127.0.0.1:$FRONTEND_PORT (Ctrl+C para encerrar)."
    break
  fi
done

wait "$BACKEND_PID" "$FRONTEND_PID"
