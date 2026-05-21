#!/bin/bash

# ChatDash Deployment Script
# Usage: ./deploy.sh

set -e  # Exit on error

echo "🚀 ChatDash Deployment Script"
echo "=============================="
echo ""

# Colors
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
NC='\033[0m' # No Color

# Project directory
PROJECT_DIR="/var/www/chatdash"
VENV_DIR="$PROJECT_DIR/dashboard-env"
SERVICE_NAME="chatdash"

# Functions
print_success() {
    echo -e "${GREEN}✅ $1${NC}"
}

print_error() {
    echo -e "${RED}❌ $1${NC}"
}

print_info() {
    echo -e "${YELLOW}ℹ️  $1${NC}"
}

# Check if running as root or with sudo
if [ "$EUID" -ne 0 ]; then 
    print_info "Some commands may require sudo password"
fi

# Step 1: Pull latest code
echo "📥 Step 1: Pulling latest code..."
cd "$PROJECT_DIR" || exit
git pull origin main
if [ $? -eq 0 ]; then
    print_success "Code pulled successfully"
else
    print_error "Failed to pull code"
    exit 1
fi
echo ""

# Step 2: Activate virtual environment
echo "🔧 Step 2: Activating virtual environment..."
if [ -f "$VENV_DIR/bin/activate" ]; then
    source "$VENV_DIR/bin/activate"
    print_success "Virtual environment activated"
else
    print_error "Virtual environment not found at $VENV_DIR"
    exit 1
fi
echo ""

# Step 3: Install/Update dependencies
echo "📦 Step 3: Installing dependencies..."
pip install -r requirements.txt --quiet
print_success "Dependencies installed"
echo ""

# Step 4: Run migrations
echo "🗄️  Step 4: Running database migrations..."
python manage.py migrate --noinput
print_success "Migrations completed"
echo ""

# Step 5: Collect static files
echo "📁 Step 5: Collecting static files..."
python manage.py collectstatic --noinput
print_success "Static files collected"
echo ""

# Step 6: Check Django configuration
echo "🔍 Step 6: Checking Django configuration..."
python manage.py check
if [ $? -eq 0 ]; then
    print_success "Django check passed"
else
    print_error "Django check failed"
    exit 1
fi
echo ""

# Step 7: Restart service
echo "🔄 Step 7: Restarting service..."
if systemctl list-units --type=service | grep -q "$SERVICE_NAME"; then
    sudo systemctl restart "$SERVICE_NAME"
    print_success "Service restarted"
    
    # Check service status
    sleep 2
    if systemctl is-active --quiet "$SERVICE_NAME"; then
        print_success "Service is running"
    else
        print_error "Service failed to start"
        echo ""
        echo "📋 Service logs:"
        sudo journalctl -u "$SERVICE_NAME" -n 20
        exit 1
    fi
else
    print_info "Systemd service not found, skipping restart"
    print_info "You may need to restart manually"
fi
echo ""

# Step 8: Test deployment
echo "🧪 Step 8: Testing deployment..."
sleep 2
if curl -s -o /dev/null -w "%{http_code}" http://localhost:8004/ | grep -q "200\|301\|302"; then
    print_success "Application is responding"
else
    print_error "Application is not responding"
    echo ""
    echo "📋 Recent logs:"
    sudo journalctl -u "$SERVICE_NAME" -n 20
    exit 1
fi
echo ""

# Success summary
echo "=============================="
print_success "Deployment completed successfully!"
echo ""
echo "📊 Deployment Summary:"
echo "  • Code:        Updated ✅"
echo "  • Dependencies: Installed ✅"
echo "  • Database:    Migrated ✅"
echo "  • Static files: Collected ✅"
echo "  • Service:     Restarted ✅"
echo "  • Health check: Passed ✅"
echo ""
echo "🌐 Access your application:"
echo "  • URL: http://160.191.48.144:8004/"
echo ""
echo "📋 Useful commands:"
echo "  • View logs:     sudo journalctl -u $SERVICE_NAME -f"
echo "  • Service status: sudo systemctl status $SERVICE_NAME"
echo "  • Restart service: sudo systemctl restart $SERVICE_NAME"
echo ""
print_success "All done! 🎉"



