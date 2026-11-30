#!/usr/bin/env bash
# Agent Tide — Autoconfigura no 1º uso, escolhe portas livres automaticamente e inicia backend FastAPI + frontend Vite.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REQUESTED_BACKEND_PORT="${BACKEND_PORT:-8420}"
REQUESTED_FRONTEND_PORT="${FRONTEND_PORT:-5173}"
VENV_PYTHON="$REPO_ROOT/.venv/bin/python"
FRONTEND_DIR="$REPO_ROOT/frontend"

if [ ! -x "$VENV_PYTHON" ] || [ ! -d "$FRONTEND_DIR/node_modules" ]; then
  echo "Primeiro uso detectado — executando autoconfiguração completa (setup.sh)..."
  bash "$REPO_ROOT/setup.sh"
fi

find_free_port() {
  "$VENV_PYTHON" - "$1" "${2:-0}" <<'PY'
import socket, sys
start = int(sys.argv[1])
exclude = int(sys.argv[2])
for port in range(start, start + 100):
    if port == exclude:
        continue
    # First check if anything is actively listening (including 0.0.0.0 / ::)
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.settimeout(0.15)
        if probe.connect_ex(("127.0.0.1", port)) == 0:
            continue
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        try:
            s.bind(("127.0.0.1", port))
            print(port)
            sys.exit(0)
        except OSError:
            continue
with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
    s.bind(("127.0.0.1", 0))
    print(s.getsockname()[1])
PY
}

BACKEND_PORT="$(find_free_port "$REQUESTED_BACKEND_PORT" 0)"
FRONTEND_PORT="$(find_free_port "$REQUESTED_FRONTEND_PORT" "$BACKEND_PORT")"

if [ "$BACKEND_PORT" != "$REQUESTED_BACKEND_PORT" ]; then
  echo "Porta $REQUESTED_BACKEND_PORT ocupada — backend ajustado automaticamente para $BACKEND_PORT."
fi
if [ "$FRONTEND_PORT" != "$REQUESTED_FRONTEND_PORT" ]; then
  echo "Porta $REQUESTED_FRONTEND_PORT ocupada — frontend ajustado automaticamente para $FRONTEND_PORT."
fi

export AGENT_TIDE_BACKEND_PORT="$BACKEND_PORT"
export AGENT_TIDE_BACKEND_URL="http://127.0.0.1:$BACKEND_PORT"
export AGENT_TIDE_FRONTEND_PORT="$FRONTEND_PORT"

echo "Iniciando Agent Tide..."
echo "  Backend : http://127.0.0.1:$BACKEND_PORT"
echo "  Frontend: http://127.0.0.1:$FRONTEND_PORT"

cd "$REPO_ROOT"
UVICORN_ARGS=(-m uvicorn backend.app:app --host 127.0.0.1 --port "$BACKEND_PORT")
if [ "${AGENT_TIDE_NO_RELOAD:-0}" != "1" ]; then
  UVICORN_ARGS+=(--reload --reload-dir backend)
fi

"$VENV_PYTHON" "${UVICORN_ARGS[@]}" &
BACKEND_PID=$!

(cd "$FRONTEND_DIR" && npm run dev -- --port "$FRONTEND_PORT" --host 127.0.0.1 --strictPort) &
FRONTEND_PID=$!

cleanup() {
  echo ""
  echo "Encerrando Agent Tide..."
  pkill -P "$FRONTEND_PID" 2>/dev/null || true
  pkill -P "$BACKEND_PID" 2>/dev/null || true
  kill "$FRONTEND_PID" "$BACKEND_PID" 2>/dev/null || true
}
trap cleanup EXIT INT TERM

for _ in $(seq 1 35); do
  if ! kill -0 "$BACKEND_PID" 2>/dev/null; then
    echo "Backend encerrou inesperadamente."
    exit 1
  fi
  sleep 0.4
  if curl -fsS "http://127.0.0.1:$BACKEND_PORT/api/health" >/dev/null 2>&1; then
    echo ""
    echo "Agent Tide ativo em http://127.0.0.1:$FRONTEND_PORT (Ctrl+C para encerrar)."
    break
  fi
done

wait "$BACKEND_PID" "$FRONTEND_PID"
