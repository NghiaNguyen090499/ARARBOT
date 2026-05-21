#!/bin/bash

# Quick Fix for CSRF Issues on Production
# Run this on the server: bash quick-fix-csrf.sh

set -e

echo "🔧 ChatDash CSRF Quick Fix"
echo "=========================="
echo ""

# Colors
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
NC='\033[0m'

print_success() {
    echo -e "${GREEN}✅ $1${NC}"
}

print_info() {
    echo -e "${YELLOW}ℹ️  $1${NC}"
}

# Get server IP
SERVER_IP=$(hostname -I | awk '{print $1}')
print_info "Detected Server IP: $SERVER_IP"
echo ""

# Step 1: Check settings
echo "📋 Step 1: Checking current settings..."
python manage.py shell << EOF
from django.conf import settings
print("ALLOWED_HOSTS:", settings.ALLOWED_HOSTS)
print("CSRF_TRUSTED_ORIGINS:", getattr(settings, 'CSRF_TRUSTED_ORIGINS', 'Not set'))
EOF
echo ""

# Step 2: Create backup
echo "💾 Step 2: Creating backup..."
BACKUP_FILE="chatdash/settings.py.backup.$(date +%Y%m%d_%H%M%S)"
cp chatdash/settings.py "$BACKUP_FILE"
print_success "Backup created: $BACKUP_FILE"
echo ""

# Step 3: Check if CSRF_TRUSTED_ORIGINS exists
echo "🔍 Step 3: Checking CSRF configuration..."
if grep -q "CSRF_TRUSTED_ORIGINS" chatdash/settings.py; then
    print_success "CSRF_TRUSTED_ORIGINS already configured"
else
    print_info "Adding CSRF_TRUSTED_ORIGINS configuration..."
    
    # Add CSRF_TRUSTED_ORIGINS after ALLOWED_HOSTS
    sed -i "/ALLOWED_HOSTS/a\\
\\
# CSRF Settings for Production\\
CSRF_TRUSTED_ORIGINS = [\\
    'http://localhost:8000',\\
    'http://127.0.0.1:8000',\\
    'http://$SERVER_IP:8004',\\
    'https://$SERVER_IP:8004',\\
]\\
\\
# Cookie settings\\
CSRF_COOKIE_HTTPONLY = False\\
CSRF_COOKIE_SAMESITE = 'Lax'\\
SESSION_COOKIE_SAMESITE = 'Lax'\\
CSRF_COOKIE_SECURE = False\\
SESSION_COOKIE_SECURE = False" chatdash/settings.py
    
    print_success "CSRF configuration added"
fi
echo ""

# Step 4: Update ALLOWED_HOSTS
echo "🌐 Step 4: Updating ALLOWED_HOSTS..."
if grep -q "$SERVER_IP" chatdash/settings.py; then
    print_success "Server IP already in ALLOWED_HOSTS"
else
    print_info "Adding $SERVER_IP to ALLOWED_HOSTS..."
    sed -i "s/ALLOWED_HOSTS = .*/ALLOWED_HOSTS = ['localhost', '127.0.0.1', '$SERVER_IP']/" chatdash/settings.py
    print_success "ALLOWED_HOSTS updated"
fi
echo ""

# Step 5: Verify changes
echo "✅ Step 5: Verifying changes..."
python manage.py shell << EOF
from django.conf import settings
print("✓ ALLOWED_HOSTS:", settings.ALLOWED_HOSTS)
print("✓ CSRF_TRUSTED_ORIGINS:", settings.CSRF_TRUSTED_ORIGINS)
EOF
echo ""

# Step 6: Restart service
echo "🔄 Step 6: Restarting service..."
if systemctl list-units --type=service | grep -q "chatdash"; then
    sudo systemctl restart chatdash
    print_success "Service restarted"
    sleep 2
    sudo systemctl status chatdash --no-pager -l
else
    print_info "Systemd service not found"
    print_info "Please restart your Django application manually"
fi
echo ""

# Step 7: Test
echo "🧪 Step 7: Testing..."
HTTP_CODE=$(curl -s -o /dev/null -w "%{http_code}" http://localhost:8004/)
if [ "$HTTP_CODE" = "200" ] || [ "$HTTP_CODE" = "302" ]; then
    print_success "Application is responding (HTTP $HTTP_CODE)"
else
    print_info "Application returned HTTP $HTTP_CODE"
fi
echo ""

# Success
echo "=========================="
print_success "CSRF Fix Applied!"
echo ""
echo "📋 What was changed:"
echo "  • Added CSRF_TRUSTED_ORIGINS"
echo "  • Updated ALLOWED_HOSTS with $SERVER_IP"
echo "  • Configured cookie settings"
echo "  • Restarted service"
echo ""
echo "🌐 Test your application:"
echo "  • URL: http://$SERVER_IP:8004/"
echo "  • Try login again"
echo ""
echo "⚠️  If still not working:"
echo "  1. Clear browser cache (Ctrl+Shift+Delete)"
echo "  2. Hard reload page (Ctrl+F5)"
echo "  3. Check logs: sudo journalctl -u chatdash -f"
echo ""
echo "📁 Backup saved at: $BACKUP_FILE"
echo ""
print_success "Done! 🎉"



