#!/bin/bash

# Script setup cron job tự động refresh token cho ChatDash
# Usage: ./setup_token_refresh_cron.sh [project_path] [python_path]

set -e

# Colors
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
BLUE='\033[0;34m'
NC='\033[0m' # No Color

# Default values
PROJECT_PATH=${1:-$(pwd)}
PYTHON_PATH=${2:-$(which python3)}

echo -e "${BLUE}🔧 Setup Cron Job Auto-Refresh Token cho ChatDash${NC}"
echo "=========================================="
echo ""

# Check if project path exists
if [ ! -d "$PROJECT_PATH" ]; then
    echo -e "${RED}❌ Project path không tồn tại: $PROJECT_PATH${NC}"
    exit 1
fi

# Check if manage.py exists
if [ ! -f "$PROJECT_PATH/manage.py" ]; then
    echo -e "${RED}❌ Không tìm thấy manage.py trong: $PROJECT_PATH${NC}"
    exit 1
fi

# Check if Python exists
if [ ! -f "$PYTHON_PATH" ]; then
    echo -e "${RED}❌ Python không tồn tại: $PYTHON_PATH${NC}"
    exit 1
fi

echo -e "${GREEN}✅ Project path: $PROJECT_PATH${NC}"
echo -e "${GREEN}✅ Python path: $PYTHON_PATH${NC}"
echo ""

# Create log directory
LOG_DIR="/var/log/chatdash"
if [ ! -d "$LOG_DIR" ]; then
    echo -e "${YELLOW}📁 Tạo thư mục log: $LOG_DIR${NC}"
    sudo mkdir -p "$LOG_DIR"
    sudo chmod 755 "$LOG_DIR"
fi

# Create cron job entry
CRON_ENTRY="0 3 * * * cd $PROJECT_PATH && $PYTHON_PATH manage.py auto_refresh_tokens --send-email >> $LOG_DIR/token_refresh.log 2>&1"

# Check if cron job already exists
if crontab -l 2>/dev/null | grep -q "auto_refresh_tokens"; then
    echo -e "${YELLOW}⚠️  Cron job đã tồn tại. Bạn có muốn cập nhật không? (y/n)${NC}"
    read -r response
    if [[ "$response" =~ ^([yY][eE][sS]|[yY])$ ]]; then
        # Remove old cron job
        crontab -l 2>/dev/null | grep -v "auto_refresh_tokens" | crontab -
        # Add new cron job
        (crontab -l 2>/dev/null; echo "$CRON_ENTRY") | crontab -
        echo -e "${GREEN}✅ Cron job đã được cập nhật${NC}"
    else
        echo -e "${YELLOW}⚠️  Giữ nguyên cron job cũ${NC}"
        exit 0
    fi
else
    # Add new cron job
    (crontab -l 2>/dev/null; echo "$CRON_ENTRY") | crontab -
    echo -e "${GREEN}✅ Cron job đã được thêm${NC}"
fi

echo ""
echo -e "${BLUE}📋 Cron job đã được setup:${NC}"
echo -e "${YELLOW}$CRON_ENTRY${NC}"
echo ""
echo -e "${GREEN}✅ Hoàn tất! Cron job sẽ chạy mỗi ngày lúc 3h sáng${NC}"
echo ""
echo -e "${BLUE}💡 Để kiểm tra cron job:${NC}"
echo "  crontab -l"
echo ""
echo -e "${BLUE}💡 Để xem log:${NC}"
echo "  tail -f $LOG_DIR/token_refresh.log"
echo ""
echo -e "${BLUE}💡 Để test cron job thủ công:${NC}"
echo "  cd $PROJECT_PATH && $PYTHON_PATH manage.py auto_refresh_tokens --send-email"


