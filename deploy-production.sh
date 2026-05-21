#!/bin/bash

# ChatDash Production Deployment Script
# Usage: ./deploy-production.sh [server_ip] [project_path]

set -e  # Exit on error

# Colors for output
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
BLUE='\033[0;34m'
NC='\033[0m' # No Color

# Default values
SERVER_IP=${1:-"160.191.48.144"}
PROJECT_PATH=${2:-"/var/www/chatdash"}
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

print_step() {
    echo -e "${BLUE}🔧 $1${NC}"
}

# Header
echo "🚀 ChatDash Production Deployment"
echo "================================="
echo "Server: $SERVER_IP"
echo "Path: $PROJECT_PATH"
echo ""

# Step 1: Generate secure secret key
print_step "Generating secure Django secret key..."
SECRET_KEY=$(python3 -c "from django.core.management.utils import get_random_secret_key; print(get_random_secret_key())")
print_success "Secret key generated"

# Step 2: Create production environment file
print_step "Creating production environment file..."
cat > production.env << EOF
# Production Environment Variables
ENVIRONMENT=production
DEBUG=False
DJANGO_SECRET_KEY=$SECRET_KEY
ALLOWED_HOSTS=replace-with-your-domain,$SERVER_IP,localhost,127.0.0.1
CSRF_TRUSTED_ORIGINS=https://replace-with-your-domain

# API Tokens - CẦN THAY ĐỔI
API_BEARER_TOKEN=production-token-$(date +%s)
FB_PAGE_TOKEN=your-facebook-page-token
ZALO_OA_TOKEN=your-zalo-oa-token

# Production Security Settings
CSRF_COOKIE_SECURE=True
SESSION_COOKIE_SECURE=True
SECURE_SSL_REDIRECT=True
SECURE_HSTS_SECONDS=31536000
SECURE_HSTS_INCLUDE_SUBDOMAINS=True
SECURE_HSTS_PRELOAD=True
SECURE_REFERRER_POLICY=strict-origin-when-cross-origin
SECURE_CROSS_ORIGIN_EMBEDDER_POLICY=unsafe-none
PERMISSIONS_POLICY=geolocation=(),microphone=(),camera=(),payment=()
CROSS_ORIGIN_RESOURCE_POLICY=same-origin

# CORS Configuration
CORS_ALLOW_ALL_ORIGINS=False
CORS_ALLOWED_ORIGINS=https://replace-with-your-domain

# Database (PostgreSQL required in production mode)
DATABASE_URL=postgresql://chatdash:replace-password@127.0.0.1:5432/chatdash
DB_SSLMODE=prefer
DB_CONN_MAX_AGE=60

# Redis Configuration
REDIS_URL=redis://127.0.0.1:6379/0
CACHE_URL=redis://127.0.0.1:6379/1
WS_MAX_MESSAGE_BYTES=16384
WS_IDLE_TIMEOUT_SECONDS=120
WS_PING_INTERVAL_SECONDS=25
WS_MAX_CONNECTIONS_PER_PROCESS=4000
CELERY_BROKER_URL=redis://127.0.0.1:6379/2
CELERY_RESULT_BACKEND=redis://127.0.0.1:6379/3
CELERY_TASK_ACKS_LATE=True
CELERY_WORKER_PREFETCH_MULTIPLIER=1
CELERY_BROKER_CONNECTION_RETRY_ON_STARTUP=True
PRODUCT_SYNC_ASYNC=True

# Flowise outbound allowlist / timeout
FLOWISE_REQUEST_TIMEOUT=60
FLOWISE_ALLOWED_HOSTS=replace-with-flowise-domain
FLOWISE_ALLOW_PRIVATE_HOSTS=False

# API and readiness controls
RATE_LIMIT_TRUST_X_FORWARDED_FOR=False
API_TOKEN_LAST_USED_UPDATE_INTERVAL=60
READINESS_CHECK_CACHE=True
READINESS_CHECK_REDIS=True
READINESS_CHECK_CELERY=False
EOF
print_success "Environment file created"

# Step 3: Create deployment commands
print_step "Creating deployment commands..."
cat > deploy-commands.sh << 'EOF'
#!/bin/bash

# Commands to run on production server
set -e

echo "🚀 Starting production deployment..."

# Navigate to project
cd /var/www/chatdash

# Backup current database
echo "💾 Backing up database..."
cp db.sqlite3 db.sqlite3.backup.$(date +%Y%m%d_%H%M%S)

# Pull latest code
echo "📥 Pulling latest code..."
git pull origin main

# Activate virtual environment
echo "🔧 Activating virtual environment..."
source dashboard-env/bin/activate

# Install/Update dependencies
echo "📦 Installing dependencies..."
pip install -r requirements.txt --quiet

# Copy production environment
echo "⚙️ Setting up environment..."
cp production.env .env

# Run migrations
echo "🗄️ Running migrations..."
python manage.py migrate --noinput

# Collect static files
echo "📁 Collecting static files..."
python manage.py collectstatic --noinput --clear

# Check Django configuration
echo "🔍 Checking Django configuration..."
python manage.py check

# Create superuser if not exists
echo "👤 Checking superuser..."
python manage.py shell << 'PYTHON_EOF'
import os
from django.contrib.auth.models import User
initial_password = os.getenv("ADMIN_INITIAL_PASSWORD", "").strip()
if not User.objects.filter(username='admin').exists() and initial_password:
    User.objects.create_superuser('admin', 'admin@example.com', initial_password)
    print("Superuser 'admin' created from ADMIN_INITIAL_PASSWORD")
elif not User.objects.filter(username='admin').exists():
    print("Skipped superuser creation: ADMIN_INITIAL_PASSWORD not set")
else:
    print("Superuser 'admin' already exists")
PYTHON_EOF

# Set proper permissions
echo "🔐 Setting permissions..."
sudo chown -R www-data:www-data /var/www/chatdash
sudo chmod -R 755 /var/www/chatdash

# Restart service
echo "🔄 Restarting service..."
sudo systemctl restart chatdash
sudo systemctl restart chatdash-celery || true

# Wait for service to start
sleep 3

# Check service status
if systemctl is-active --quiet chatdash; then
    echo "✅ Service is running"
else
    echo "❌ Service failed to start"
    sudo journalctl -u chatdash -n 20
    exit 1
fi

# Test deployment
echo "🧪 Testing deployment..."
if curl -s -o /dev/null -w "%{http_code}" http://localhost:8000/healthz/ | grep -q "200"; then
    echo "✅ Application is responding"
else
    echo "❌ Application is not responding"
    exit 1
fi

echo "🎉 Deployment completed successfully!"
echo "🌐 Access: https://replace-with-your-domain/"
echo "👤 Admin: https://replace-with-your-domain/admin/ (set ADMIN_INITIAL_PASSWORD before first deploy)"
EOF

chmod +x deploy-commands.sh
print_success "Deployment commands created"

# Step 4: Instructions for manual deployment
echo ""
echo "📋 DEPLOYMENT INSTRUCTIONS:"
echo "=========================="
echo ""
echo "1️⃣ Upload files to server:"
echo "   scp production.env user@$SERVER_IP:$PROJECT_PATH/"
echo "   scp deploy-commands.sh user@$SERVER_IP:$PROJECT_PATH/"
echo ""
echo "2️⃣ SSH to server and run:"
echo "   ssh user@$SERVER_IP"
echo "   cd $PROJECT_PATH"
echo "   chmod +x deploy-commands.sh"
echo "   ./deploy-commands.sh"
echo ""
echo "3️⃣ Or run commands manually:"
echo "   - Copy production.env to .env"
echo "   - git pull origin main"
echo "   - source dashboard-env/bin/activate"
echo "   - pip install -r requirements.txt"
echo "   - python manage.py migrate"
echo "   - python manage.py collectstatic --noinput"
echo "   - sudo systemctl restart chatdash"
echo "   - sudo systemctl restart chatdash-celery"
echo ""
echo "4️⃣ Test deployment:"
echo "   curl http://127.0.0.1:8000/healthz/"
echo "   Browser: https://replace-with-your-domain/"
echo ""

# Step 5: Create systemd service file
print_step "Creating systemd service configuration..."
cat > chatdash.service << EOF
[Unit]
Description=ChatDash Django Application
After=network.target

[Service]
Type=simple
User=www-data
Group=www-data
WorkingDirectory=$PROJECT_PATH
EnvironmentFile=$PROJECT_PATH/.env
Environment="ENVIRONMENT=production"
Environment="DEBUG=False"
Environment="PATH=$PROJECT_PATH/dashboard-env/bin"
ExecStart=/bin/bash -lc '$PROJECT_PATH/dashboard-env/bin/gunicorn chatdash.asgi:application --worker-class uvicorn.workers.UvicornWorker --bind 127.0.0.1:8000 --workers ${WEB_CONCURRENCY:-4} --keep-alive ${GUNICORN_KEEPALIVE:-5} --timeout ${GUNICORN_TIMEOUT:-60} --graceful-timeout ${GUNICORN_GRACEFUL_TIMEOUT:-30} --max-requests ${GUNICORN_MAX_REQUESTS:-2000} --max-requests-jitter ${GUNICORN_MAX_REQUESTS_JITTER:-200} --worker-tmp-dir /dev/shm'
ExecReload=/bin/kill -s HUP \$MAINPID
TimeoutStopSec=30
KillSignal=SIGTERM
NoNewPrivileges=true
PrivateTmp=true
Restart=always
RestartSec=5

[Install]
WantedBy=multi-user.target
EOF
print_success "Systemd service file created"

echo ""
echo "📁 Files created:"
echo "  • production.env - Environment variables"
echo "  • deploy-commands.sh - Deployment script"
echo "  • chatdash.service - Systemd service file"
echo ""
echo "🔧 Next steps:"
echo "  1. Upload these files to your server"
echo "  2. Run the deployment script"
echo "  3. Configure systemd service (if needed)"
echo "  4. Test the application"
echo ""
print_success "Deployment preparation completed! 🎉"
