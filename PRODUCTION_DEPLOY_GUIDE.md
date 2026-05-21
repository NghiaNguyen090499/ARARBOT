# Hướng dẫn Deploy Production

## 🎯 Thông tin Server

- **URL**: http://160.191.48.144:8004/
- **Server IP**: 160.191.48.144
- **Port**: 8004
- **Status**: ✅ Đã fix CSRF issues

---

## 🚀 Deploy Steps

### 1️⃣ Chuẩn bị Code trên Local

```bash
cd D:\Server_moi\chatdash

# Commit thay đổi
git add .
git commit -m "Fix CSRF for production deployment"
git push origin main
```

### 2️⃣ SSH vào Server Production

```bash
ssh user@160.191.48.144
# Hoặc
ssh root@160.191.48.144
```

### 3️⃣ Pull Code mới

```bash
# Di chuyển đến thư mục project
cd /var/www/chatdash
# hoặc
cd /home/user/chatdash

# Pull code
git pull origin main
```

### 4️⃣ Cấu hình Environment

```bash
# Tạo file .env từ template
cp env.production.example .env

# Chỉnh sửa
nano .env
```

Nội dung `.env`:

```bash
DEBUG=False
DJANGO_SECRET_KEY=your-secret-key-here
ALLOWED_HOSTS=160.191.48.144,localhost
API_BEARER_TOKEN=your-secure-token
```

**Generate SECRET_KEY**:
```bash
python -c "from django.core.management.utils import get_random_secret_key; print(get_random_secret_key())"
```

### 5️⃣ Cài đặt Dependencies

```bash
# Activate virtual environment
source dashboard-env/bin/activate

# Install/Update packages
pip install -r requirements.txt
```

### 6️⃣ Collect Static Files

```bash
python manage.py collectstatic --noinput
```

### 7️⃣ Run Migrations

```bash
python manage.py migrate
```

### 8️⃣ Create Admin User (First time only)

```bash
python manage.py createsuperuser
# Username: admin
# Email: admin@example.com
# Password: ******
```

### 9️⃣ Restart Server

#### Option A: Systemd Service (Recommended)

```bash
sudo systemctl restart chatdash
sudo systemctl status chatdash
```

#### Option B: Gunicorn + Nginx

```bash
sudo systemctl restart gunicorn
sudo systemctl restart nginx
```

#### Option C: Manual (Development)

```bash
# Kill old process
pkill -f "python manage.py runserver"

# Run new process
nohup python manage.py runserver 0.0.0.0:8004 > /var/log/chatdash.log 2>&1 &
```

### 🔟 Verify Deployment

```bash
# Check if running
ps aux | grep python

# Check port
netstat -tuln | grep 8004

# Test URL
curl http://160.191.48.144:8004/
```

---

## 🔐 Systemd Service Setup (Production)

### Tạo Service File

**File**: `/etc/systemd/system/chatdash.service`

```ini
[Unit]
Description=ChatDash Django Application
After=network.target

[Service]
Type=notify
User=www-data
Group=www-data
WorkingDirectory=/var/www/chatdash
Environment="PATH=/var/www/chatdash/dashboard-env/bin"
ExecStart=/var/www/chatdash/dashboard-env/bin/gunicorn \
    --workers 3 \
    --bind 0.0.0.0:8004 \
    --timeout 120 \
    --access-logfile /var/log/chatdash/access.log \
    --error-logfile /var/log/chatdash/error.log \
    chatdash.wsgi:application

Restart=always
RestartSec=10

[Install]
WantedBy=multi-user.target
```

### Enable và Start Service

```bash
# Create log directory
sudo mkdir -p /var/log/chatdash
sudo chown www-data:www-data /var/log/chatdash

# Reload systemd
sudo systemctl daemon-reload

# Enable service (start on boot)
sudo systemctl enable chatdash

# Start service
sudo systemctl start chatdash

# Check status
sudo systemctl status chatdash
```

### Useful Commands

```bash
# Start
sudo systemctl start chatdash

# Stop
sudo systemctl stop chatdash

# Restart
sudo systemctl restart chatdash

# Status
sudo systemctl status chatdash

# View logs
sudo journalctl -u chatdash -f

# Last 100 lines
sudo journalctl -u chatdash -n 100
```

---

## 🌐 Nginx Configuration (Optional but Recommended)

### Config File

**File**: `/etc/nginx/sites-available/chatdash`

```nginx
server {
    listen 8004;
    server_name 160.191.48.144;

    client_max_body_size 10M;

    location / {
        proxy_pass http://127.0.0.1:8000;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
        proxy_redirect off;
    }

    location /static/ {
        alias /var/www/chatdash/staticfiles/;
        expires 30d;
        add_header Cache-Control "public, immutable";
    }

    location /media/ {
        alias /var/www/chatdash/media/;
    }

    # Logging
    access_log /var/log/nginx/chatdash_access.log;
    error_log /var/log/nginx/chatdash_error.log;
}
```

### Enable Site

```bash
# Create symlink
sudo ln -s /etc/nginx/sites-available/chatdash /etc/nginx/sites-enabled/

# Test config
sudo nginx -t

# Restart Nginx
sudo systemctl restart nginx
```

---

## 🔥 Firewall Configuration

```bash
# Allow port 8004
sudo ufw allow 8004/tcp

# Check status
sudo ufw status

# Expected output:
# 8004/tcp    ALLOW    Anywhere
```

---

## 🧪 Testing Checklist

### 1. Basic Access
```bash
curl -I http://160.191.48.144:8004/
# Expected: HTTP/1.1 200 OK
```

### 2. Static Files
```bash
curl http://160.191.48.144:8004/static/css/chat-widget.css
# Expected: CSS content
```

### 3. API Endpoint
```bash
curl -H "Authorization: Bearer your-token" \
     http://160.191.48.144:8004/api/conversation?session_id=test
```

### 4. Login Page
```
Browser: http://160.191.48.144:8004/
Click "Đăng nhập"
Expected: Modal hiển thị, không có lỗi CSRF
```

### 5. Dashboard
```
Login với admin account
Expected: Dashboard hiển thị danh sách conversations
```

---

## 📊 Monitoring

### Server Health

```bash
# CPU & Memory usage
top
htop

# Disk usage
df -h

# Django processes
ps aux | grep gunicorn
ps aux | grep python
```

### Application Logs

```bash
# Gunicorn logs
sudo tail -f /var/log/chatdash/error.log
sudo tail -f /var/log/chatdash/access.log

# Systemd logs
sudo journalctl -u chatdash -f

# Nginx logs
sudo tail -f /var/log/nginx/chatdash_error.log
sudo tail -f /var/log/nginx/chatdash_access.log
```

### Django Logs (Optional)

Add to `settings.py`:

```python
LOGGING = {
    'version': 1,
    'disable_existing_loggers': False,
    'handlers': {
        'file': {
            'level': 'INFO',
            'class': 'logging.FileHandler',
            'filename': '/var/log/chatdash/django.log',
        },
    },
    'loggers': {
        'django': {
            'handlers': ['file'],
            'level': 'INFO',
            'propagate': True,
        },
    },
}
```

---

## 🔄 Update Workflow

Khi có code mới:

```bash
# 1. SSH to server
ssh user@160.191.48.144

# 2. Go to project
cd /var/www/chatdash

# 3. Pull code
git pull origin main

# 4. Install new dependencies (if any)
source dashboard-env/bin/activate
pip install -r requirements.txt

# 5. Run migrations (if any)
python manage.py migrate

# 6. Collect static files
python manage.py collectstatic --noinput

# 7. Restart service
sudo systemctl restart chatdash

# 8. Check logs
sudo journalctl -u chatdash -n 50
```

---

## 🛡️ Security Checklist

- [x] `DEBUG = False` in production
- [x] Strong `SECRET_KEY`
- [x] `ALLOWED_HOSTS` configured
- [x] `CSRF_TRUSTED_ORIGINS` set
- [ ] HTTPS/SSL enabled (Let's Encrypt)
- [ ] Firewall rules (ufw/iptables)
- [ ] Database backups automated
- [ ] Log rotation configured
- [ ] Fail2ban for SSH
- [ ] Regular security updates
- [ ] Strong passwords
- [ ] SSH key authentication only

---

## 🆘 Troubleshooting

### Service won't start

```bash
# Check logs
sudo journalctl -u chatdash -n 50

# Check syntax
python manage.py check

# Test manually
cd /var/www/chatdash
source dashboard-env/bin/activate
python manage.py runserver 0.0.0.0:8004
```

### CSRF errors

See: `CSRF_FIX_DEPLOYMENT.md`

```bash
# Check settings
python manage.py shell
>>> from django.conf import settings
>>> print(settings.CSRF_TRUSTED_ORIGINS)
>>> print(settings.ALLOWED_HOSTS)
```

### Static files not loading

```bash
# Collect again
python manage.py collectstatic --clear --noinput

# Check permissions
ls -la /var/www/chatdash/staticfiles/
sudo chown -R www-data:www-data /var/www/chatdash/staticfiles/

# Check Nginx config
sudo nginx -t
```

### Port already in use

```bash
# Find process
sudo lsof -i :8004

# Kill process
sudo kill -9 <PID>

# Or kill all
pkill -f gunicorn
```

### Database locked

```bash
# Check processes
ps aux | grep python

# Backup database
cp db.sqlite3 db.sqlite3.backup

# Restart service
sudo systemctl restart chatdash
```

---

## 📈 Performance Tuning

### Gunicorn Workers

```bash
# Rule of thumb: (2 x CPU cores) + 1
# For 2 cores: 5 workers
# For 4 cores: 9 workers

--workers 5
```

### Database Optimization

```python
# settings.py
DATABASES = {
    'default': {
        'ENGINE': 'django.db.backends.sqlite3',
        'NAME': BASE_DIR / 'db.sqlite3',
        'OPTIONS': {
            'timeout': 20,
        }
    }
}
```

### Caching (Redis)

```bash
sudo apt install redis-server

pip install django-redis
```

```python
# settings.py
CACHES = {
    'default': {
        'BACKEND': 'django_redis.cache.RedisCache',
        'LOCATION': 'redis://127.0.0.1:6379/1',
    }
}
```

---

## 📱 Mobile Testing

Test trên mobile devices:
```
http://160.191.48.144:8004/
```

Widget test:
```
http://160.191.48.144:8004/template-message
```

---

## 🎯 Quick Commands Cheatsheet

```bash
# Status check
sudo systemctl status chatdash

# Restart
sudo systemctl restart chatdash

# Logs
sudo journalctl -u chatdash -f

# Django shell
python manage.py shell

# Create user
python manage.py createsuperuser

# Database backup
cp db.sqlite3 db.sqlite3.$(date +%Y%m%d_%H%M%S).backup

# Pull and restart
git pull && python manage.py migrate && python manage.py collectstatic --noinput && sudo systemctl restart chatdash
```

---

## 📚 Resources

- [Django Deployment Checklist](https://docs.djangoproject.com/en/5.0/howto/deployment/checklist/)
- [Gunicorn Deployment](https://docs.gunicorn.org/en/stable/deploy.html)
- [Nginx Configuration](https://nginx.org/en/docs/)
- [Let's Encrypt SSL](https://letsencrypt.org/)

---

**Server**: http://160.191.48.144:8004/  
**Version**: 1.0  
**Last Updated**: 23/10/2025  
**Status**: ✅ Ready for Production



