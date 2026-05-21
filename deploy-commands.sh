#!/bin/bash

# Commands to run on production server
set -e

echo "🚀 Starting production deployment..."

# Navigate to project
cd /home/nghia/chatdash_v2/chatdash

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
from django.contrib.auth.models import User
if not User.objects.filter(username='admin').exists():
    User.objects.create_superuser('admin', 'admin@example.com', 'admin123')
    print("Superuser 'admin' created with password 'admin123'")
else:
    print("Superuser 'admin' already exists")
PYTHON_EOF

# Set proper permissions
echo "🔐 Setting permissions..."
sudo chown -R www-data:www-data /home/nghia/chatdash_v2/chatdash
sudo chmod -R 755 /home/nghia/chatdash_v2/chatdash

# Restart service
echo "🔄 Restarting service..."
sudo systemctl restart chatdash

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
if curl -s -o /dev/null -w "%{http_code}" http://localhost:8004/ | grep -q "200\|301\|302"; then
    echo "✅ Application is responding"
else
    echo "❌ Application is not responding"
    exit 1
fi

echo "🎉 Deployment completed successfully!"
echo "🌐 Access: http://$SERVER_IP:8004/"
echo "👤 Admin: http://$SERVER_IP:8004/admin/ (admin/admin123)"
