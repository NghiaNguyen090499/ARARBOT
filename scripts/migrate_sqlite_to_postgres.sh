#!/usr/bin/env bash
set -euo pipefail

usage() {
  cat <<'EOF'
Migrate all Django data from SQLite to PostgreSQL.

Usage:
  scripts/migrate_sqlite_to_postgres.sh \
    --database-url "postgresql://user:pass@127.0.0.1:5432/chatdash"

Optional:
  --project-root PATH        Default: current repo root
  --python-bin PATH          Default: ./venv/bin/python
  --sqlite-path PATH         Default: <project-root>/db.sqlite3
  --out-dir PATH             Default: <project-root>/backups/postgres_migration_<timestamp>
  --force                    Allow loading into non-empty target database
  -h, --help                 Show this help

Notes:
  - Script does NOT modify .env automatically.
  - Script keeps SQLite backup + fixture dump for rollback.
EOF
}

PROJECT_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PYTHON_BIN=""
SQLITE_PATH=""
OUT_DIR=""
DATABASE_URL="${DATABASE_URL:-}"
FORCE_LOAD="0"

while [[ $# -gt 0 ]]; do
  case "$1" in
    --database-url)
      DATABASE_URL="${2:-}"
      shift 2
      ;;
    --project-root)
      PROJECT_ROOT="${2:-}"
      shift 2
      ;;
    --python-bin)
      PYTHON_BIN="${2:-}"
      shift 2
      ;;
    --sqlite-path)
      SQLITE_PATH="${2:-}"
      shift 2
      ;;
    --out-dir)
      OUT_DIR="${2:-}"
      shift 2
      ;;
    --force)
      FORCE_LOAD="1"
      shift
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    *)
      echo "Unknown argument: $1" >&2
      usage
      exit 1
      ;;
  esac
done

cd "$PROJECT_ROOT"

if [[ -z "$PYTHON_BIN" ]]; then
  PYTHON_BIN="./venv/bin/python"
fi

if [[ -z "$SQLITE_PATH" ]]; then
  SQLITE_PATH="${PROJECT_ROOT}/db.sqlite3"
fi

if [[ -z "$DATABASE_URL" ]]; then
  echo "Missing required --database-url" >&2
  usage
  exit 1
fi

if [[ ! -x "$PYTHON_BIN" ]]; then
  echo "Python executable not found or not executable: $PYTHON_BIN" >&2
  exit 1
fi

if [[ ! -f "$SQLITE_PATH" ]]; then
  echo "SQLite database file not found: $SQLITE_PATH" >&2
  exit 1
fi

TIMESTAMP="$(date -u +%Y%m%d_%H%M%S)"
if [[ -z "$OUT_DIR" ]]; then
  OUT_DIR="${PROJECT_ROOT}/backups/postgres_migration_${TIMESTAMP}"
fi
mkdir -p "$OUT_DIR"

SQLITE_BACKUP="${OUT_DIR}/db.sqlite3.backup"
DUMP_FILE="${OUT_DIR}/sqlite_dump.json"
SOURCE_COUNTS_FILE="${OUT_DIR}/source_counts.json"
TARGET_COUNTS_FILE="${OUT_DIR}/target_counts.json"

echo "[1/7] Backup SQLite: $SQLITE_PATH -> $SQLITE_BACKUP"
cp "$SQLITE_PATH" "$SQLITE_BACKUP"

echo "[2/7] Dump data from SQLite to fixture: $DUMP_FILE"
ENVIRONMENT=development \
DEBUG=True \
DATABASE_URL= \
"$PYTHON_BIN" manage.py dumpdata \
  --natural-foreign \
  --natural-primary \
  --exclude admin.logentry \
  --exclude contenttypes \
  --exclude auth.permission \
  --exclude sessions.session \
  --output "$DUMP_FILE"

if [[ ! -s "$DUMP_FILE" ]]; then
  echo "Fixture dump is empty: $DUMP_FILE" >&2
  exit 1
fi

TARGET_ENV=(
  "ENVIRONMENT=production"
  "DEBUG=False"
  "DATABASE_URL=${DATABASE_URL}"
  "DJANGO_SECRET_KEY=${DJANGO_SECRET_KEY:-migration-temporary-secret-key-change-before-prod-0123456789}"
  "ALLOWED_HOSTS=${ALLOWED_HOSTS:-localhost,127.0.0.1}"
  "CSRF_TRUSTED_ORIGINS=${CSRF_TRUSTED_ORIGINS:-http://localhost,http://127.0.0.1}"
  "CORS_ALLOWED_ORIGINS=${CORS_ALLOWED_ORIGINS:-http://localhost,http://127.0.0.1}"
  "SECURE_SSL_REDIRECT=${SECURE_SSL_REDIRECT:-True}"
  "SESSION_COOKIE_SECURE=${SESSION_COOKIE_SECURE:-True}"
  "CSRF_COOKIE_SECURE=${CSRF_COOKIE_SECURE:-True}"
  "REDIS_URL=${REDIS_URL:-redis://127.0.0.1:6379/0}"
  "CACHE_URL=${CACHE_URL:-redis://127.0.0.1:6379/1}"
  "FLOWISE_ALLOWED_HOSTS=${FLOWISE_ALLOWED_HOSTS:-flowise.example.com}"
)

MODEL_COUNTS_SNIPPET='
import json
from django.apps import apps

labels = [
    "core.Conversation",
    "core.Message",
    "core.Customer",
    "core.ApiToken",
    "core.Label",
    "core.BotConfig",
    "core.BotDocument",
    "core.FlowiseLog",
    "core.FlowiseIntentRecord",
    "core.Product",
    "core.ProductConfig",
    "core.ProductSpec",
    "core.CustomerProductInterest",
    "core.Company",
    "core.UserRole",
    "core.ChannelPermission",
    "core.AuditLog",
]

counts = {}
for label in labels:
    app_label, model_name = label.split(".", 1)
    model = apps.get_model(app_label, model_name)
    counts[label] = model.objects.count()
print(json.dumps(counts, sort_keys=True))
'

echo "[3/7] Capture source row counts (SQLite)"
ENVIRONMENT=development \
DEBUG=True \
DATABASE_URL= \
"$PYTHON_BIN" manage.py shell --no-imports -c "$MODEL_COUNTS_SNIPPET" > "$SOURCE_COUNTS_FILE"

echo "[4/7] Ensure PostgreSQL schema is migrated"
env "${TARGET_ENV[@]}" "$PYTHON_BIN" manage.py migrate --noinput

echo "[5/7] Verify target DB is empty enough for load"
TARGET_TOTAL="$(env "${TARGET_ENV[@]}" "$PYTHON_BIN" manage.py shell --no-imports -c 'from core.models import Conversation, Message; print(Conversation.objects.count() + Message.objects.count())' | tr -d '\r' | tail -n 1)"
if [[ "${TARGET_TOTAL}" != "0" && "${FORCE_LOAD}" != "1" ]]; then
  echo "Target DB already has data (Conversation+Message total=${TARGET_TOTAL})." >&2
  echo "Re-run with --force if you intentionally want to load into a non-empty DB." >&2
  exit 1
fi

echo "[6/7] Load fixture into PostgreSQL"
env "${TARGET_ENV[@]}" "$PYTHON_BIN" manage.py loaddata "$DUMP_FILE"

echo "[7/7] Capture target row counts + compare"
env "${TARGET_ENV[@]}" "$PYTHON_BIN" manage.py shell --no-imports -c "$MODEL_COUNTS_SNIPPET" > "$TARGET_COUNTS_FILE"

"$PYTHON_BIN" - "$SOURCE_COUNTS_FILE" "$TARGET_COUNTS_FILE" <<'PY'
import json
import sys

source_path, target_path = sys.argv[1], sys.argv[2]
with open(source_path, "r", encoding="utf-8") as src:
    source = json.load(src)
with open(target_path, "r", encoding="utf-8") as dst:
    target = json.load(dst)

mismatch = []
for key in sorted(set(source) | set(target)):
    if source.get(key, 0) != target.get(key, 0):
        mismatch.append((key, source.get(key, 0), target.get(key, 0)))

if mismatch:
    print("Count mismatches detected:")
    for key, src_count, dst_count in mismatch:
        print(f"- {key}: sqlite={src_count} postgres={dst_count}")
    sys.exit(1)

print("Row counts match for tracked models.")
PY

echo "Migration completed successfully."
echo "Artifacts:"
echo "  - SQLite backup: $SQLITE_BACKUP"
echo "  - Data dump:      $DUMP_FILE"
echo "  - Source counts:  $SOURCE_COUNTS_FILE"
echo "  - Target counts:  $TARGET_COUNTS_FILE"
