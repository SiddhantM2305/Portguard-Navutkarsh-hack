#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "$0")" && pwd)"
export PORTGUARD_DIR="$ROOT"

echo "Starting Portguard receiver on http://127.0.0.1:8000 ..."
"$ROOT/env/bin/python" "$ROOT/server.py" &
PY_PID=$!

trap 'kill "$PY_PID" ${NR_PID:-} 2>/dev/null || true' EXIT

if command -v node-red >/dev/null 2>&1; then
  echo "Starting Node-RED RFID Sender on http://127.0.0.1:1880 ..."
  node-red -p 1880 "$ROOT/node-red/flows.json" &
  NR_PID=$!
else
  echo "node-red not found; running Portguard receiver standalone (direct fallback enabled)."
fi

echo ""
echo "Open Dashboard:      http://localhost:8000"
echo "Open RFID Simulator: http://localhost:8000/sim"
echo "Open Node-RED UI:    http://localhost:1880"
wait
