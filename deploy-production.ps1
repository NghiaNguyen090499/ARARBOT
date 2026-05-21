# ChatDash Production Deployment Script for Windows
# Usage: .\deploy-production.ps1

param(
    [string]$ServerIP = "160.191.48.144",
    [string]$ProjectPath = "/var/www/chatdash",
    [string]$ServiceName = "chatdash"
)

Write-Host "🚀 ChatDash Production Deployment" -ForegroundColor Blue
Write-Host "=================================" -ForegroundColor Blue
Write-Host "Server: $ServerIP" -ForegroundColor Yellow
Write-Host "Path: $ProjectPath" -ForegroundColor Yellow
Write-Host ""

# Step 1: Generate secure secret key
Write-Host "🔧 Generating secure Django secret key..." -ForegroundColor Blue
try {
    $SecretKey = python -c "from django.core.management.utils import get_random_secret_key; print(get_random_secret_key())"
    Write-Host "✅ Secret key generated" -ForegroundColor Green
} catch {
    Write-Host "❌ Failed to generate secret key. Using default." -ForegroundColor Red
    $SecretKey = "django-insecure-production-key-change-this-to-secure-random-key-50-chars-minimum"
}

# Step 2: Create production environment file
Write-Host "🔧 Creating production environment file..." -ForegroundColor Blue
$EnvContent = @"
# Production Environment Variables
ENVIRONMENT=production
DEBUG=False
DJANGO_SECRET_KEY=$SecretKey
ALLOWED_HOSTS=replace-with-your-domain,$ServerIP,localhost,127.0.0.1
CSRF_TRUSTED_ORIGINS=https://replace-with-your-domain

# API Tokens - CẦN THAY ĐỔI
API_BEARER_TOKEN=production-token-$(Get-Date -Format "yyyyMMddHHmmss")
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
"@

$EnvContent | Out-File -FilePath "production.env" -Encoding UTF8
Write-Host "✅ Environment file created" -ForegroundColor Green

# Step 3: Create deployment commands
Write-Host "🔧 Creating deployment commands..." -ForegroundColor Blue
$DeployCommands = @"
#!/bin/bash

# Commands to run on production server
set -e

echo "🚀 Starting production deployment..."

# Navigate to project
cd $ProjectPath

# Backup current database
echo "💾 Backing up database..."
cp db.sqlite3 db.sqlite3.backup.`$(date +%Y%m%d_%H%M%S)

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
sudo chown -R www-data:www-data $ProjectPath
sudo chmod -R 755 $ProjectPath

# Restart service
echo "🔄 Restarting service..."
sudo systemctl restart $ServiceName
sudo systemctl restart chatdash-celery || true

# Wait for service to start
sleep 3

# Check service status
if systemctl is-active --quiet $ServiceName; then
    echo "✅ Service is running"
else
    echo "❌ Service failed to start"
    sudo journalctl -u $ServiceName -n 20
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
"@

$DeployCommands | Out-File -FilePath "deploy-commands.sh" -Encoding UTF8
Write-Host "✅ Deployment commands created" -ForegroundColor Green

# Step 4: Create systemd service file
Write-Host "🔧 Creating systemd service configuration..." -ForegroundColor Blue
$ServiceContent = @"
[Unit]
Description=ChatDash Django Application
After=network.target

[Service]
Type=simple
User=www-data
Group=www-data
WorkingDirectory=$ProjectPath
EnvironmentFile=$ProjectPath/.env
Environment="ENVIRONMENT=production"
Environment="DEBUG=False"
Environment="PATH=$ProjectPath/dashboard-env/bin"
ExecStart=/bin/bash -lc '$ProjectPath/dashboard-env/bin/gunicorn chatdash.asgi:application --worker-class uvicorn.workers.UvicornWorker --bind 127.0.0.1:8000 --workers ${WEB_CONCURRENCY:-4} --keep-alive ${GUNICORN_KEEPALIVE:-5} --timeout ${GUNICORN_TIMEOUT:-60} --graceful-timeout ${GUNICORN_GRACEFUL_TIMEOUT:-30} --max-requests ${GUNICORN_MAX_REQUESTS:-2000} --max-requests-jitter ${GUNICORN_MAX_REQUESTS_JITTER:-200} --worker-tmp-dir /dev/shm'
ExecReload=/bin/kill -s HUP `$MAINPID
TimeoutStopSec=30
KillSignal=SIGTERM
NoNewPrivileges=true
PrivateTmp=true
Restart=always
RestartSec=5

[Install]
WantedBy=multi-user.target
"@

$ServiceContent | Out-File -FilePath "chatdash.service" -Encoding UTF8
Write-Host "✅ Systemd service file created" -ForegroundColor Green

# Step 5: Create SCP commands
Write-Host "🔧 Creating SCP upload commands..." -ForegroundColor Blue
$SCPCommands = @"
# Upload files to server
scp production.env user@$ServerIP`:$ProjectPath/
scp deploy-commands.sh user@$ServerIP`:$ProjectPath/
scp chatdash.service user@$ServerIP`:/tmp/

# SSH to server and setup
ssh user@$ServerIP
cd $ProjectPath
chmod +x deploy-commands.sh
./deploy-commands.sh

# Setup systemd service (if needed)
sudo cp /tmp/chatdash.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable $ServiceName
sudo systemctl start $ServiceName
"@

$SCPCommands | Out-File -FilePath "upload-to-server.sh" -Encoding UTF8
Write-Host "✅ Upload commands created" -ForegroundColor Green

# Display instructions
Write-Host ""
Write-Host "📋 DEPLOYMENT INSTRUCTIONS:" -ForegroundColor Yellow
Write-Host "==========================" -ForegroundColor Yellow
Write-Host ""
Write-Host "1️⃣ Upload files to server:" -ForegroundColor Cyan
Write-Host "   scp production.env user@$ServerIP`:$ProjectPath/" -ForegroundColor White
Write-Host "   scp deploy-commands.sh user@$ServerIP`:$ProjectPath/" -ForegroundColor White
Write-Host ""
Write-Host "2️⃣ SSH to server and run:" -ForegroundColor Cyan
Write-Host "   ssh user@$ServerIP" -ForegroundColor White
Write-Host "   cd $ProjectPath" -ForegroundColor White
Write-Host "   chmod +x deploy-commands.sh" -ForegroundColor White
Write-Host "   ./deploy-commands.sh" -ForegroundColor White
Write-Host ""
Write-Host "3️⃣ Test deployment:" -ForegroundColor Cyan
Write-Host "   curl http://127.0.0.1:8000/healthz/" -ForegroundColor White
Write-Host "   Browser: https://replace-with-your-domain/" -ForegroundColor White
Write-Host ""

Write-Host "📁 Files created:" -ForegroundColor Yellow
Write-Host "  • production.env - Environment variables" -ForegroundColor White
Write-Host "  • deploy-commands.sh - Deployment script" -ForegroundColor White
Write-Host "  • chatdash.service - Systemd service file" -ForegroundColor White
Write-Host "  • upload-to-server.sh - Upload commands" -ForegroundColor White
Write-Host ""

Write-Host "✅ Deployment preparation completed! 🎉" -ForegroundColor Green
