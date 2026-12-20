#!/usr/bin/env bash
# Starts the demo sites (8090, 8091), backend API (8000) and dashboard (4300). Ctrl+C stops all.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
trap 'kill 0' EXIT
(cd "$ROOT/demo-site" && python3 -m http.server 8090 --bind 127.0.0.1) &
(cd "$ROOT/demo-cinema" && python3 -m http.server 8091 --bind 127.0.0.1) &
(cd "$ROOT/backend" && uv run uvicorn app.main:app --port 8000) &
(cd "$ROOT/frontend" && npx ng serve) &
echo "Dashboard: http://localhost:4300  ·  API: http://localhost:8000/docs  ·  Demo store: http://127.0.0.1:8090  ·  Demo cinema: http://127.0.0.1:8091"
wait
