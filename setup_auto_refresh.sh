#!/bin/bash
# Script để setup auto-refresh tokens cho ChatDash
# Usage: bash setup_auto_refresh.sh

set -e

echo "🚀 ChatDash - Setup Auto Refresh Tokens"
echo "========================================"
echo ""

# Colors
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
RED='\033[0;31m'
NC='\033[0m' # No Color

# Get current directory
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

# Use system Python directly
PYTHON="python3"
echo -e "${GREEN}✓${NC} Using system Python: $PYTHON"

echo ""
echo "📝 Current setup:"
echo "   Project dir: $SCRIPT_DIR"
echo "   Python: $PYTHON"
echo ""

# Test command
echo "🧪 Testing auto-refresh command..."
if $PYTHON manage.py auto_refresh_tokens --dry-run > /dev/null 2>&1; then
    echo -e "${GREEN}✓${NC} Command works!"
else
    echo -e "${RED}✗${NC} Command failed. Please check your Django setup."
    exit 1
fi

echo ""
read -p "❓ Do you want to setup cron job? (y/n) " -n 1 -r
echo ""

if [[ $REPLY =~ ^[Yy]$ ]]; then
    # Create log directory
    LOG_DIR="/var/log/chatdash"
    if [ ! -d "$LOG_DIR" ]; then
        echo "📁 Creating log directory: $LOG_DIR"
        if sudo mkdir -p "$LOG_DIR"; then
            sudo chown $USER:$USER "$LOG_DIR"
            echo -e "${GREEN}✓${NC} Log directory created"
        else
            echo -e "${RED}✗${NC} Failed to create log directory"
            LOG_DIR="$SCRIPT_DIR/logs"
            mkdir -p "$LOG_DIR"
            echo -e "${YELLOW}⚠${NC} Using local log directory: $LOG_DIR"
        fi
    else
        echo -e "${GREEN}✓${NC} Log directory exists: $LOG_DIR"
    fi

    # Create cron job
    CRON_CMD="0 3 * * * cd $SCRIPT_DIR && $PYTHON manage.py auto_refresh_tokens --send-email >> $LOG_DIR/token_refresh.log 2>&1"
    
    echo ""
    echo "📋 Cron job to be added:"
    echo "   $CRON_CMD"
    echo ""
    read -p "❓ Confirm? (y/n) " -n 1 -r
    echo ""
    
    if [[ $REPLY =~ ^[Yy]$ ]]; then
        # Check if cron job already exists
        if crontab -l 2>/dev/null | grep -q "auto_refresh_tokens"; then
            echo -e "${YELLOW}⚠${NC} Cron job already exists!"
            read -p "❓ Replace it? (y/n) " -n 1 -r
            echo ""
            if [[ $REPLY =~ ^[Yy]$ ]]; then
                # Remove old cron job
                crontab -l 2>/dev/null | grep -v "auto_refresh_tokens" | crontab -
                echo -e "${GREEN}✓${NC} Old cron job removed"
            else
                echo -e "${YELLOW}⚠${NC} Keeping existing cron job"
                exit 0
            fi
        fi
        
        # Add new cron job
        (crontab -l 2>/dev/null; echo "# ChatDash Auto Refresh Tokens"; echo "$CRON_CMD") | crontab -
        echo -e "${GREEN}✓${NC} Cron job added!"
        echo ""
        echo "📅 Cron schedule: Every day at 3:00 AM"
        echo "📝 Log file: $LOG_DIR/token_refresh.log"
    else
        echo -e "${YELLOW}⚠${NC} Cron job setup cancelled"
    fi
fi

echo ""
read -p "❓ Do you want to test email notification? (y/n) " -n 1 -r
echo ""

if [[ $REPLY =~ ^[Yy]$ ]]; then
    echo "📧 Testing email configuration..."
    echo ""
    echo "⚠️  Note: Make sure you have configured email settings in settings.py:"
    echo "   - EMAIL_HOST"
    echo "   - EMAIL_PORT"
    echo "   - EMAIL_HOST_USER"
    echo "   - EMAIL_HOST_PASSWORD"
    echo "   - ADMIN_EMAIL"
    echo ""
    read -p "❓ Continue with email test? (y/n) " -n 1 -r
    echo ""
    
    if [[ $REPLY =~ ^[Yy]$ ]]; then
        $PYTHON manage.py auto_refresh_tokens --send-email --dry-run
    else
        echo -e "${YELLOW}⚠${NC} Email test skipped"
    fi
fi

echo ""
echo "============================================"
echo -e "${GREEN}✅ Setup completed!${NC}"
echo "============================================"
echo ""
echo "📋 Next steps:"
echo "   1. Configure email settings in settings.py (if not done)"
echo "   2. Check cron job: crontab -l"
echo "   3. Monitor logs: tail -f $LOG_DIR/token_refresh.log"
echo "   4. Manual test: $PYTHON manage.py auto_refresh_tokens"
echo ""
echo "📚 Documentation: TOKEN_AUTO_REFRESH_SETUP.md"
echo ""

