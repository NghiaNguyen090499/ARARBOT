#!/usr/bin/env bash
set -euo pipefail

PROJECT_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$PROJECT_ROOT"

if [[ -x "./venv/bin/python" ]]; then
  VENV_BIN="./venv/bin"
elif [[ -x "./dashboard-env/bin/python" ]]; then
  VENV_BIN="./dashboard-env/bin"
else
  echo "Missing virtualenv. Expected ./venv or ./dashboard-env." >&2
  exit 1
fi

PYTHON="$VENV_BIN/python"
GUNICORN="$VENV_BIN/gunicorn"
CELERY="$VENV_BIN/celery"

if [[ ! -x "$GUNICORN" ]]; then
  echo "Missing gunicorn at $GUNICORN. Run: $PYTHON -m pip install -r requirements.txt" >&2
  exit 1
fi

if [[ ! -x "$CELERY" ]]; then
  echo "Missing celery at $CELERY. Run: $PYTHON -m pip install -r requirements.txt" >&2
  exit 1
fi

mapfile -t ENV_CONFIG < <("$PYTHON" - <<'PY'
from dotenv import load_dotenv
import os

load_dotenv()
print(os.getenv("REDIS_URL", "redis://127.0.0.1:6379/0").strip() or "redis://127.0.0.1:6379/0")
print(os.getenv("GSHEET_SYNC_QUEUE", "gsheet_sync").strip() or "gsheet_sync")
print(os.getenv("GSHEET_REALTIME_SYNC_QUEUE", "gsheet_sync_realtime").strip() or "gsheet_sync_realtime")
PY
)

REDIS_URL="${REDIS_URL:-${ENV_CONFIG[0]}}"
GSHEET_SYNC_QUEUE="${GSHEET_SYNC_QUEUE:-${ENV_CONFIG[1]}}"
GSHEET_REALTIME_SYNC_QUEUE="${GSHEET_REALTIME_SYNC_QUEUE:-${ENV_CONFIG[2]}}"

BIND="${BIND:-0.0.0.0:8002}"
WEB_CONCURRENCY="${WEB_CONCURRENCY:-4}"
CELERY_CONCURRENCY="${CELERY_CONCURRENCY:-2}"
CELERY_LOG_LEVEL="${CELERY_LOG_LEVEL:-INFO}"
CELERY_QUEUES="${CELERY_QUEUES:-celery,${GSHEET_SYNC_QUEUE},${GSHEET_REALTIME_SYNC_QUEUE}}"
LOG_DIR="${LOG_DIR:-$PROJECT_ROOT/logs/runtime}"

mkdir -p "$LOG_DIR/redis"

PIDS=()
REDIS_PID=""

redis_ping() {
  "$PYTHON" - "$REDIS_URL" <<'PY' >/dev/null 2>&1
import socket
import sys
from urllib.parse import urlparse

url = urlparse(sys.argv[1])
host = url.hostname or "127.0.0.1"
port = url.port or 6379

with socket.create_connection((host, port), timeout=1.5) as sock:
    sock.sendall(b"*1\r\n$4\r\nPING\r\n")
    response = sock.recv(64)

if not response.startswith(b"+PONG"):
    raise SystemExit(1)
PY
}

redis_endpoint() {
  "$PYTHON" - "$REDIS_URL" <<'PY'
import sys
from urllib.parse import urlparse

url = urlparse(sys.argv[1])
print(url.hostname or "127.0.0.1")
print(url.port or 6379)
PY
}

cleanup() {
  local status=$?
  echo ""
  echo "Stopping ChatDash stack..."
  for pid in "${PIDS[@]}"; do
    if kill -0 "$pid" >/dev/null 2>&1; then
      kill "$pid" >/dev/null 2>&1 || true
    fi
  done
  for pid in "${PIDS[@]}"; do
    wait "$pid" >/dev/null 2>&1 || true
  done
  exit "$status"
}

trap cleanup EXIT INT TERM

echo "Using virtualenv: $VENV_BIN"
echo "Running Django check..."
"$PYTHON" manage.py check

if redis_ping; then
  echo "Redis: already running at $REDIS_URL"
else
  mapfile -t REDIS_PARTS < <(redis_endpoint)
  REDIS_HOST="${REDIS_PARTS[0]}"
  REDIS_PORT="${REDIS_PARTS[1]}"

  if [[ "$REDIS_HOST" != "127.0.0.1" && "$REDIS_HOST" != "localhost" ]]; then
    echo "Redis is not reachable at $REDIS_URL and this script only auto-starts local Redis." >&2
    exit 1
  fi

  if ! command -v redis-server >/dev/null 2>&1; then
    echo "Redis is not running and redis-server is not installed." >&2
    echo "Install Redis, then rerun this script." >&2
    exit 1
  fi

  echo "Starting local Redis on ${REDIS_HOST}:${REDIS_PORT}..."
  redis-server \
    --bind "$REDIS_HOST" \
    --port "$REDIS_PORT" \
    --dir "$LOG_DIR/redis" \
    --dbfilename "dump.rdb" \
    --appendonly no \
    --save "" \
    > "$LOG_DIR/redis.log" 2>&1 &
  REDIS_PID=$!
  PIDS+=("$REDIS_PID")

  sleep 1
  if ! redis_ping; then
    echo "Redis failed to start. Check: $LOG_DIR/redis.log" >&2
    exit 1
  fi
  echo "Redis: started with pid $REDIS_PID"
fi

echo "Starting Celery worker on queues: $CELERY_QUEUES"
PYTHONUNBUFFERED=1 "$CELERY" -A chatdash worker \
  --loglevel="$CELERY_LOG_LEVEL" \
  --concurrency="$CELERY_CONCURRENCY" \
  --prefetch-multiplier="${CELERY_WORKER_PREFETCH_MULTIPLIER:-1}" \
  --max-tasks-per-child="${CELERY_MAX_TASKS_PER_CHILD:-1000}" \
  -Q "$CELERY_QUEUES" &
PIDS+=("$!")

echo "Starting Gunicorn on $BIND with $WEB_CONCURRENCY workers"
"$GUNICORN" chatdash.asgi:application \
  --worker-class uvicorn.workers.UvicornWorker \
  --workers "$WEB_CONCURRENCY" \
  --bind "$BIND" \
  --keep-alive "${GUNICORN_KEEPALIVE:-5}" \
  --timeout "${GUNICORN_TIMEOUT:-90}" \
  --graceful-timeout "${GUNICORN_GRACEFUL_TIMEOUT:-30}" \
  --max-requests "${GUNICORN_MAX_REQUESTS:-2000}" \
  --max-requests-jitter "${GUNICORN_MAX_REQUESTS_JITTER:-200}" \
  --worker-tmp-dir /dev/shm &
PIDS+=("$!")

echo ""
echo "ChatDash stack is running."
echo "Web: http://127.0.0.1:${BIND##*:}"
echo "Logs: Celery/Gunicorn print here; Redis log is $LOG_DIR/redis.log if script started Redis."
echo "Press Ctrl-C to stop processes started by this script."

wait -n "${PIDS[@]}"
echo "One process exited; shutting down the stack."
