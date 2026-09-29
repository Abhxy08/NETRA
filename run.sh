#!/usr/bin/env bash
# Start the demo. Usage:  ./run.sh
set -euo pipefail
cd "$(dirname "$0")"

if [ ! -x .venv/bin/python ]; then
  echo "No virtualenv found. Creating one and installing dependencies..."
  python -m venv .venv
  .venv/bin/pip install -q -r backend/requirements.txt
  .venv/bin/python -m spacy download en_core_web_sm
fi

PORT="${PORT:-8000}"
if command -v ss >/dev/null && ss -ltn 2>/dev/null | grep -q ":$PORT "; then
  echo "Port $PORT is already in use. Either open http://localhost:$PORT/app"
  echo "or stop the old server:  pkill -f 'uvicorn app.main:app'"
  exit 1
fi

echo
echo "  NETRA  ->  http://localhost:$PORT/app"
echo "  Ctrl+C to stop"
echo
exec .venv/bin/python -m uvicorn app.main:app --app-dir backend \
     --host 127.0.0.1 --port "$PORT"
