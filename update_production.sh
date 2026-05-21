#!/bin/bash

# Safe production update script.
# This script intentionally DOES NOT overwrite application source files.

set -euo pipefail

PROJECT_PATH=${1:-"/var/www/chatdash"}
SERVICE_NAME=${2:-"chatdash"}
BRANCH=${3:-"main"}

cd "$PROJECT_PATH"

if [ ! -f ".env" ]; then
  echo "❌ Missing .env in $PROJECT_PATH"
  exit 1
fi

echo "💾 Creating sqlite backup (if db.sqlite3 exists)..."
if [ -f "db.sqlite3" ]; then
  cp "db.sqlite3" "db.sqlite3.backup.$(date +%Y%m%d_%H%M%S)"
fi

echo "📥 Pulling latest code from branch $BRANCH..."
git fetch origin
# Keep local changes untouched; fast-forward only for production safety.
git merge --ff-only "origin/$BRANCH"

echo "🐍 Installing dependencies..."
if [ -d "venv" ]; then
  source venv/bin/activate
elif [ -d "dashboard-env" ]; then
  source dashboard-env/bin/activate
else
  echo "❌ No virtualenv found (expected venv/ or dashboard-env/)"
  exit 1
fi

pip install -r requirements.txt --quiet

echo "🗄️ Running migrations..."
python manage.py migrate --noinput

echo "📁 Collecting static files..."
python manage.py collectstatic --noinput --clear

echo "🔍 Running system checks..."
python manage.py check --deploy

echo "🔄 Restarting service $SERVICE_NAME..."
sudo systemctl restart "$SERVICE_NAME"

if systemctl list-unit-files | grep -q '^chatdash-celery-gsheet\.service'; then
  echo "🔄 Restarting service chatdash-celery-gsheet..."
  sudo systemctl restart chatdash-celery-gsheet
fi

if systemctl list-unit-files | grep -q '^chatdash-celery-gsheet-realtime\.service'; then
  echo "🔄 Restarting service chatdash-celery-gsheet-realtime..."
  sudo systemctl restart chatdash-celery-gsheet-realtime
fi

sleep 3
if systemctl is-active --quiet "$SERVICE_NAME"; then
  echo "✅ Service is running"
else
  echo "❌ Service failed to start"
  sudo journalctl -u "$SERVICE_NAME" -n 50
  exit 1
fi

echo "✅ Safe production update completed"
