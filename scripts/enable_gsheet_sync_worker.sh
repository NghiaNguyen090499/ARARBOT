#!/bin/bash

set -euo pipefail

PROJECT_PATH=${1:-"/var/www/chatdash"}
SERVICE_NAME=${2:-"chatdash-celery-gsheet"}
ENV_FILE="$PROJECT_PATH/.env"
SERVICE_SOURCE="$PROJECT_PATH/deploy/systemd/chatdash-celery-gsheet.service"
SERVICE_TARGET="/etc/systemd/system/$SERVICE_NAME.service"
REALTIME_SERVICE_NAME="${SERVICE_NAME}-realtime"
REALTIME_SERVICE_SOURCE="$PROJECT_PATH/deploy/systemd/chatdash-celery-gsheet-realtime.service"
REALTIME_SERVICE_TARGET="/etc/systemd/system/$REALTIME_SERVICE_NAME.service"

if [ "$EUID" -ne 0 ]; then
  echo "❌ Run this script with sudo or as root"
  exit 1
fi

if [ ! -d "$PROJECT_PATH" ]; then
  echo "❌ Project path not found: $PROJECT_PATH"
  exit 1
fi

if [ ! -f "$ENV_FILE" ]; then
  echo "❌ Missing env file: $ENV_FILE"
  exit 1
fi

if [ ! -f "$SERVICE_SOURCE" ]; then
  echo "❌ Missing service template: $SERVICE_SOURCE"
  exit 1
fi

echo "🔧 Enabling dedicated Google Sheet sync worker"
echo "   Project: $PROJECT_PATH"
echo "   Service: $SERVICE_NAME"

if ! grep -q '^GSHEET_SYNC_QUEUE=' "$ENV_FILE"; then
  echo 'GSHEET_SYNC_QUEUE=gsheet_sync' >> "$ENV_FILE"
  echo "✅ Added GSHEET_SYNC_QUEUE=gsheet_sync to $ENV_FILE"
else
  echo "ℹ️ GSHEET_SYNC_QUEUE already set in $ENV_FILE"
fi

if ! grep -q '^GSHEET_REALTIME_SYNC_QUEUE=' "$ENV_FILE"; then
  echo 'GSHEET_REALTIME_SYNC_QUEUE=gsheet_sync_realtime' >> "$ENV_FILE"
  echo "✅ Added GSHEET_REALTIME_SYNC_QUEUE=gsheet_sync_realtime to $ENV_FILE"
else
  echo "ℹ️ GSHEET_REALTIME_SYNC_QUEUE already set in $ENV_FILE"
fi

install -m 0644 "$SERVICE_SOURCE" "$SERVICE_TARGET"
if [ -f "$REALTIME_SERVICE_SOURCE" ]; then
  install -m 0644 "$REALTIME_SERVICE_SOURCE" "$REALTIME_SERVICE_TARGET"
fi
systemctl daemon-reload
systemctl enable --now "$SERVICE_NAME"
if [ -f "$REALTIME_SERVICE_SOURCE" ]; then
  systemctl enable --now "$REALTIME_SERVICE_NAME"
fi
systemctl restart "$SERVICE_NAME"
if [ -f "$REALTIME_SERVICE_SOURCE" ]; then
  systemctl restart "$REALTIME_SERVICE_NAME"
fi

if systemctl is-active --quiet "$SERVICE_NAME"; then
  echo "✅ $SERVICE_NAME is active"
else
  echo "❌ $SERVICE_NAME failed to start"
  journalctl -u "$SERVICE_NAME" -n 50 --no-pager
  exit 1
fi

if [ -f "$REALTIME_SERVICE_SOURCE" ]; then
  if systemctl is-active --quiet "$REALTIME_SERVICE_NAME"; then
    echo "✅ $REALTIME_SERVICE_NAME is active"
  else
    echo "❌ $REALTIME_SERVICE_NAME failed to start"
    journalctl -u "$REALTIME_SERVICE_NAME" -n 50 --no-pager
    exit 1
  fi
fi

echo "📋 Recent worker logs:"
journalctl -u "$SERVICE_NAME" -n 20 --no-pager
if [ -f "$REALTIME_SERVICE_SOURCE" ]; then
  echo
  journalctl -u "$REALTIME_SERVICE_NAME" -n 20 --no-pager
fi

echo "✅ Google Sheet sync now runs on a separate worker queue"
