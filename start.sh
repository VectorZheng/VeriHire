#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "$0")" && pwd)"
cd "$ROOT"

HOST="${HOST:-127.0.0.1}"
PORT="${PORT:-8812}"

if [ -x "/Users/zhengyongqi/Desktop/工作/dsh-artifacts/tmp/ict-mcp.1WnJst/venv/bin/python" ]; then
  PY="/Users/zhengyongqi/Desktop/工作/dsh-artifacts/tmp/ict-mcp.1WnJst/venv/bin/python"
elif [ -x "$ROOT/.venv/bin/python" ]; then
  PY="$ROOT/.venv/bin/python"
else
  PY="$(command -v python3)"
fi

echo "启动明鉴智聘 VeriHire 工作台：http://${HOST}:${PORT}/workspace"
exec "$PY" -m uvicorn app.demo:app --host "$HOST" --port "$PORT"
