#!/usr/bin/env bash
set -euo pipefail

PROJECT_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$PROJECT_ROOT"

if [[ -x "./venv/bin/gunicorn" ]]; then
  VENV_BIN="./venv/bin"
elif [[ -x "./dashboard-env/bin/gunicorn" ]]; then
  VENV_BIN="./dashboard-env/bin"
else
  echo "Missing gunicorn binary. Expected ./venv/bin/gunicorn or ./dashboard-env/bin/gunicorn." >&2
  exit 1
fi

if [[ ! -x "$VENV_BIN/celery" ]]; then
  echo "Missing celery binary at $VENV_BIN/celery." >&2
  exit 1
fi

GSHEET_SYNC_QUEUE="${GSHEET_SYNC_QUEUE:-gsheet_sync}"
GSHEET_REALTIME_SYNC_QUEUE="${GSHEET_REALTIME_SYNC_QUEUE:-gsheet_sync_realtime}"
GSHEET_WORKER_QUEUES="${GSHEET_REALTIME_SYNC_QUEUE},${GSHEET_SYNC_QUEUE}"
WEB_CONCURRENCY="${WEB_CONCURRENCY:-4}"
BIND="${BIND:-0.0.0.0:8002}"
GSHEET_CELERY_CONCURRENCY="${GSHEET_CELERY_CONCURRENCY:-1}"
GSHEET_CELERY_LOG_LEVEL="${GSHEET_CELERY_LOG_LEVEL:-INFO}"
GSHEET_CELERY_MAX_TASKS_PER_CHILD="${GSHEET_CELERY_MAX_TASKS_PER_CHILD:-500}"

echo "Starting Google Sheet worker on queues: $GSHEET_WORKER_QUEUES"
"$VENV_BIN/celery" -A chatdash worker \
  --loglevel="$GSHEET_CELERY_LOG_LEVEL" \
  --concurrency="$GSHEET_CELERY_CONCURRENCY" \
  --prefetch-multiplier=1 \
  --max-tasks-per-child="$GSHEET_CELERY_MAX_TASKS_PER_CHILD" \
  -Q "$GSHEET_WORKER_QUEUES" &
GSHEET_PID=$!

echo "Starting Gunicorn on $BIND with $WEB_CONCURRENCY workers"
"$VENV_BIN/gunicorn" chatdash.asgi:application \
  --worker-class uvicorn.workers.UvicornWorker \
  --workers "$WEB_CONCURRENCY" \
  --bind "$BIND" \
  --keep-alive "${GUNICORN_KEEPALIVE:-5}" \
  --timeout "${GUNICORN_TIMEOUT:-60}" \
  --graceful-timeout "${GUNICORN_GRACEFUL_TIMEOUT:-30}" \
  --max-requests "${GUNICORN_MAX_REQUESTS:-2000}" \
  --max-requests-jitter "${GUNICORN_MAX_REQUESTS_JITTER:-200}" \
  --worker-tmp-dir /dev/shm &
GUNICORN_PID=$!

cleanup() {
  for pid in "${GUNICORN_PID:-}" "${GSHEET_PID:-}"; do
    if [[ -n "$pid" ]] && kill -0 "$pid" 2>/dev/null; then
      kill "$pid" 2>/dev/null || true
      wait "$pid" 2>/dev/null || true
    fi
  done
}

trap cleanup EXIT INT TERM

wait -n "$GUNICORN_PID" "$GSHEET_PID"
EXIT_CODE=$?

if ! kill -0 "$GUNICORN_PID" 2>/dev/null; then
  echo "Gunicorn exited"
else
  echo "Google Sheet worker exited"
fi

exit "$EXIT_CODE"
