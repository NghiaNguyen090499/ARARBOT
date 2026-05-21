#!/bin/bash

# Script setup cron job tự động cleanup Flowise sessions cho ChatDash
# Usage: ./setup_flowise_cleanup_cron.sh [project_path] [python_path] [hours]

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
HOURS=${3:-6}
CRON_SCHEDULE=${4:-"0 * * * *"}  # Mỗi giờ

echo -e "${BLUE}🔧 Setup Cron Job Auto-Cleanup Flowise Sessions cho ChatDash${NC}"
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
echo -e "${GREEN}✅ Inactivity threshold: $HOURS hours${NC}"
echo -e "${GREEN}✅ Cron schedule: $CRON_SCHEDULE${NC}"
echo ""

# Create log directory
LOG_DIR="/var/log/chatdash"
if [ ! -d "$LOG_DIR" ]; then
    echo -e "${YELLOW}📁 Tạo thư mục log: $LOG_DIR${NC}"
    sudo mkdir -p "$LOG_DIR"
    sudo chmod 755 "$LOG_DIR"
    sudo chown $USER:$USER "$LOG_DIR" 2>/dev/null || true
fi

# Create log file if it doesn't exist
LOG_FILE="$LOG_DIR/flowise_cleanup.log"
touch "$LOG_FILE" 2>/dev/null || sudo touch "$LOG_FILE"
sudo chmod 644 "$LOG_FILE" 2>/dev/null || chmod 644 "$LOG_FILE"
sudo chown $USER:$USER "$LOG_FILE" 2>/dev/null || true

# Create cron job entry
CRON_ENTRY="$CRON_SCHEDULE cd $PROJECT_PATH && $PYTHON_PATH manage.py cleanup_flowise_sessions --hours $HOURS >> $LOG_FILE 2>&1"

# Check if cron job already exists
if crontab -l 2>/dev/null | grep -q "cleanup_flowise_sessions"; then
    echo -e "${YELLOW}⚠️  Cron job đã tồn tại!${NC}"
    echo ""
    echo "Cron job hiện tại:"
    crontab -l 2>/dev/null | grep "cleanup_flowise_sessions"
    echo ""
    read -p "Bạn có muốn thay thế cron job cũ? (y/n): " -n 1 -r
    echo
    if [[ $REPLY =~ ^[Yy]$ ]]; then
        # Remove old cron job
        crontab -l 2>/dev/null | grep -v "cleanup_flowise_sessions" | crontab -
        echo -e "${GREEN}✅ Đã xóa cron job cũ${NC}"
    else
        echo -e "${YELLOW}⚠️  Giữ nguyên cron job cũ${NC}"
        exit 0
    fi
fi

# Add new cron job
(crontab -l 2>/dev/null; echo "$CRON_ENTRY") | crontab -

echo -e "${GREEN}✅ Đã thêm cron job thành công!${NC}"
echo ""
echo "Cron job đã được thêm:"
echo -e "${BLUE}$CRON_ENTRY${NC}"
echo ""
echo "📋 Xem tất cả cron jobs:"
echo "   crontab -l"
echo ""
echo "📋 Xem log:"
echo "   tail -f $LOG_FILE"
echo ""
echo "🧪 Test command thủ công:"
echo "   cd $PROJECT_PATH && $PYTHON_PATH manage.py cleanup_flowise_sessions --hours $HOURS --dry-run"
echo ""
echo -e "${GREEN}✅ Hoàn tất!${NC}"

