#!/usr/bin/env bash
set -euo pipefail

PROJECT_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$PROJECT_ROOT"

if [[ -x "./venv/bin/python" ]]; then
  VENV_BIN="./venv/bin"
elif [[ -x "./dashboard-env/bin/python" ]]; then
  VENV_BIN="./dashboard-env/bin"
else
  echo "Missing project virtualenv. Expected ./venv/bin/python or ./dashboard-env/bin/python." >&2
  exit 1
fi

if [[ ! -x "$VENV_BIN/celery" ]]; then
  echo "Missing celery binary at $VENV_BIN/celery." >&2
  exit 1
fi

usage() {
  cat <<'EOF'
Usage:
  ./scripts/gsheet_local.sh worker
  ./scripts/gsheet_local.sh worker-batch
  ./scripts/gsheet_local.sh worker-realtime
  ./scripts/gsheet_local.sh auto-sync [minutes]
  ./scripts/gsheet_local.sh recent [minutes]
  ./scripts/gsheet_local.sh daily
  ./scripts/gsheet_local.sh daily-full
  ./scripts/gsheet_local.sh targets
  ./scripts/gsheet_local.sh status

Commands:
  worker      Run one foreground worker that consumes both realtime + batch queues.
  worker-batch
              Run the batch Google Sheet worker only.
  worker-realtime
              Run the realtime Google Sheet worker only.
  auto-sync   Queue recent master catch-up + current daily tab refresh.
  recent      Queue recent master catch-up only. Default window: 15 minutes.
  daily       Queue daily sync without historical backfill.
  daily-full  Queue daily sync with missing historical backfill.
  targets     Queue full master + daily sync.
  status      Print the latest Google Sheet sync status files.
EOF
}

print_status_file() {
  local label="$1"
  local path="$2"
  if [[ -f "$path" ]]; then
    echo "=== $label: $path ==="
    cat "$path"
    echo
  else
    echo "=== $label: missing ($path) ==="
  fi
}

command_name="${1:-help}"
shift || true

case "$command_name" in
  worker)
    exec "$VENV_BIN/celery" -A chatdash worker \
      --loglevel="${GSHEET_CELERY_LOG_LEVEL:-INFO}" \
      --concurrency="${GSHEET_CELERY_CONCURRENCY:-1}" \
      --prefetch-multiplier=1 \
      --max-tasks-per-child="${GSHEET_CELERY_MAX_TASKS_PER_CHILD:-500}" \
      -Q "${GSHEET_REALTIME_SYNC_QUEUE:-gsheet_sync_realtime},${GSHEET_SYNC_QUEUE:-gsheet_sync}"
    ;;
  worker-batch)
    exec "$VENV_BIN/celery" -A chatdash worker \
      --loglevel="${GSHEET_CELERY_LOG_LEVEL:-INFO}" \
      --concurrency="${GSHEET_CELERY_CONCURRENCY:-1}" \
      --prefetch-multiplier=1 \
      --max-tasks-per-child="${GSHEET_CELERY_MAX_TASKS_PER_CHILD:-500}" \
      -Q "${GSHEET_SYNC_QUEUE:-gsheet_sync}"
    ;;
  worker-realtime)
    exec "$VENV_BIN/celery" -A chatdash worker \
      --loglevel="${GSHEET_REALTIME_CELERY_LOG_LEVEL:-${GSHEET_CELERY_LOG_LEVEL:-INFO}}" \
      --concurrency="${GSHEET_REALTIME_CELERY_CONCURRENCY:-1}" \
      --prefetch-multiplier=1 \
      --max-tasks-per-child="${GSHEET_REALTIME_CELERY_MAX_TASKS_PER_CHILD:-500}" \
      -Q "${GSHEET_REALTIME_SYNC_QUEUE:-gsheet_sync_realtime}"
    ;;
  auto-sync)
    exec "$VENV_BIN/python" manage.py enqueue_gsheet_auto_sync \
      --minutes "${1:-${GSHEET_AUTO_SYNC_WINDOW_MINUTES:-15}}"
    ;;
  recent)
    exec "$VENV_BIN/python" manage.py enqueue_gsheet_recent_sync \
      --minutes "${1:-15}"
    ;;
  daily)
    exec "$VENV_BIN/python" manage.py enqueue_gsheet_daily_sync \
      --scope daily \
      --no-backfill
    ;;
  daily-full)
    exec "$VENV_BIN/python" manage.py enqueue_gsheet_daily_sync \
      --scope daily
    ;;
  targets)
    exec "$VENV_BIN/python" manage.py enqueue_gsheet_daily_sync \
      --scope targets
    ;;
  status)
    print_status_file "Daily" "$PROJECT_ROOT/logs/gsheet_sync/daily_status.json"
    print_status_file "Targets" "$PROJECT_ROOT/logs/gsheet_sync/targets_status.json"
    print_status_file "LegacyDaily" "$PROJECT_ROOT/logs/gsheet_daily_sync_status.json"
    ;;
  help|--help|-h)
    usage
    ;;
  *)
    echo "Unknown command: $command_name" >&2
    echo >&2
    usage >&2
    exit 1
    ;;
esac
