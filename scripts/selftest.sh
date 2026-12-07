#!/usr/bin/env bash
# Full local self-test: unit tests + boot the WSGI app + HTTP e2e workflow.
# Usage: bash scripts/selftest.sh [BASE_PORT]
set -euo pipefail
cd "$(dirname "$0")/.."

PY="${PYTHON:-python3}"
if [ -x .venv/bin/python ]; then
  PY=".venv/bin/python"
fi
PORT="${1:-8000}"
BASE="http://127.0.0.1:${PORT}"

echo "== [1/3] unit tests (${PY}) =="
"$PY" -m unittest discover -s tests

echo "== [2/3] boot gunicorn on ${BASE} =="
"$PY" -m gunicorn --bind "127.0.0.1:${PORT}" --workers 1 --threads 8 \
  --timeout 60 app.wsgi:app &
SRV_PID=$!
trap 'kill "${SRV_PID}" 2>/dev/null || true' EXIT

for _ in $(seq 1 30); do
  if curl -fsS "${BASE}/api/health" >/dev/null 2>&1; then break; fi
  sleep 1
done
curl -fsS "${BASE}/api/health" || { echo "server did not become healthy"; exit 1; }
echo

echo "== [3/3] HTTP end-to-end workflow =="
"$PY" scripts/e2e_check.py "${BASE}"
