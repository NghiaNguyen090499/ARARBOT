# Deployment Guide

Hướng dẫn triển khai Chat Dashboard lên production server.

## Chuẩn bị

### 1. Server Requirements

- Ubuntu 20.04+ / CentOS 8+ / Debian 11+
- Python 3.10+
- 2GB RAM minimum (4GB recommended)
- 20GB disk space
- Domain name với SSL certificate

### 2. Cài đặt dependencies

```bash
sudo apt update
sudo apt install -y python3 python3-pip python3-venv nginx supervisor
```

## Setup Application

### 1. Clone code

```bash
cd /opt
sudo git clone <your-repo-url> chatdash
cd chatdash
sudo chown -R $USER:$USER .
```

### 2. Tạo virtual environment

```bash
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt gunicorn
```

### 3. Cấu hình môi trường

```bash
cp .env.example .env
nano .env
```

**Production `.env`:**
```env
DJANGO_SECRET_KEY=<generate-strong-random-key-min-50-chars>
DEBUG=False
ALLOWED_HOSTS=your-domain.com,www.your-domain.com

FB_PAGE_TOKEN=<your-facebook-token>
ZALO_OA_TOKEN=<your-zalo-token>
API_BEARER_TOKEN=<generate-strong-api-token>

CORS_ALLOWED_ORIGINS=https://your-domain.com
```

**Tạo secret key:**
```bash
python -c "from django.core.management.utils import get_random_secret_key; print(get_random_secret_key())"
```

### 4. Migrations & Static files

```bash
python manage.py migrate
python manage.py collectstatic --noinput
python manage.py createsuperuser
python manage.py create_token "production"
```

Lưu lại token được tạo.

### 5. Test chạy thử

```bash
gunicorn chatdash.wsgi:application --bind 0.0.0.0:8000
```

Truy cập: `http://your-server-ip:8000`

Nếu OK, Ctrl+C để tắt.

## Cấu hình Supervisor

Supervisor sẽ tự động chạy và restart application.

### 1. Tạo config file

```bash
sudo nano /etc/supervisor/conf.d/chatdash.conf
```

**Nội dung:**
```ini
[program:chatdash]
command=/opt/chatdash/venv/bin/gunicorn chatdash.wsgi:application --bind 127.0.0.1:8000 --workers 3 --timeout 60
directory=/opt/chatdash
user=www-data
autostart=true
autorestart=true
redirect_stderr=true
stdout_logfile=/var/log/chatdash.log
stderr_logfile=/var/log/chatdash_error.log
environment=PATH="/opt/chatdash/venv/bin"
```

### 2. Kích hoạt

```bash
sudo supervisorctl reread
sudo supervisorctl update
sudo supervisorctl start chatdash
sudo supervisorctl status chatdash
```

## Cấu hình Nginx

### 1. Tạo config

```bash
sudo nano /etc/nginx/sites-available/chatdash
```

**Nội dung:**
```nginx
server {
    listen 80;
    server_name your-domain.com www.your-domain.com;

    # Redirect to HTTPS
    return 301 https://$server_name$request_uri;
}

server {
    listen 443 ssl http2;
    server_name your-domain.com www.your-domain.com;

    # SSL certificates (sử dụng Let's Encrypt)
    ssl_certificate /etc/letsencrypt/live/your-domain.com/fullchain.pem;
    ssl_certificate_key /etc/letsencrypt/live/your-domain.com/privkey.pem;
    ssl_protocols TLSv1.2 TLSv1.3;
    ssl_ciphers HIGH:!aNULL:!MD5;

    # Logs
    access_log /var/log/nginx/chatdash_access.log;
    error_log /var/log/nginx/chatdash_error.log;

    # Client max body size
    client_max_body_size 10M;

    # Static files
    location /static/ {
        alias /opt/chatdash/staticfiles/;
        expires 30d;
        add_header Cache-Control "public, immutable";
    }

    # Proxy to Gunicorn
    location / {
        proxy_pass http://127.0.0.1:8000;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
        proxy_redirect off;
        
        # Timeouts
        proxy_connect_timeout 60s;
        proxy_send_timeout 60s;
        proxy_read_timeout 60s;
    }
}
```

### 2. Kích hoạt

```bash
sudo ln -s /etc/nginx/sites-available/chatdash /etc/nginx/sites-enabled/
sudo nginx -t
sudo systemctl reload nginx
```

## SSL Certificate (Let's Encrypt)

### 1. Cài Certbot

```bash
sudo apt install -y certbot python3-certbot-nginx
```

### 2. Tạo certificate

```bash
sudo certbot --nginx -d your-domain.com -d www.your-domain.com
```

### 3. Auto-renewal

Certbot tự động setup cron job. Test thử:

```bash
sudo certbot renew --dry-run
```

## Firewall

```bash
sudo ufw allow 22/tcp
sudo ufw allow 80/tcp
sudo ufw allow 443/tcp
sudo ufw enable
sudo ufw status
```

## Monitoring & Logs

### Xem logs

```bash
# Application logs
sudo tail -f /var/log/chatdash.log

# Nginx logs
sudo tail -f /var/log/nginx/chatdash_access.log
sudo tail -f /var/log/nginx/chatdash_error.log

# Supervisor logs
sudo supervisorctl tail -f chatdash
```

### Restart services

```bash
# Restart application
sudo supervisorctl restart chatdash

# Restart Nginx
sudo systemctl restart nginx

# Reload Nginx config
sudo systemctl reload nginx
```

## Database Backup

### 1. Backup script

```bash
nano ~/backup_chatdash.sh
```

**Nội dung:**
```bash
#!/bin/bash
BACKUP_DIR="/opt/backups/chatdash"
DATE=$(date +%Y%m%d_%H%M%S)
mkdir -p $BACKUP_DIR

# Backup SQLite database
cp /opt/chatdash/db.sqlite3 $BACKUP_DIR/db_$DATE.sqlite3

# Keep only last 30 backups
find $BACKUP_DIR -name "db_*.sqlite3" -type f -mtime +30 -delete

echo "Backup completed: $BACKUP_DIR/db_$DATE.sqlite3"
```

```bash
chmod +x ~/backup_chatdash.sh
```

### 2. Cron job (daily backup)

```bash
crontab -e
```

Thêm dòng:
```
0 2 * * * /home/your-user/backup_chatdash.sh >> /var/log/chatdash_backup.log 2>&1
```

## Performance Tuning

### 1. Gunicorn workers

Công thức: `workers = (2 × CPU cores) + 1`

Máy 2 cores → 5 workers:
```bash
sudo nano /etc/supervisor/conf.d/chatdash.conf
```

Sửa: `--workers 5`

### 2. Database optimization

Định kỳ VACUUM (SQLite):
```bash
cd /opt/chatdash
source venv/bin/activate
python manage.py shell
```

```python
from django.db import connection
cursor = connection.cursor()
cursor.execute("VACUUM;")
```

Hoặc migrate sang PostgreSQL cho production scale lớn.

### 3. Rate limiting (Nginx)

Thêm vào nginx config:
```nginx
limit_req_zone $binary_remote_addr zone=api:10m rate=10r/s;

location /api/ {
    limit_req zone=api burst=20 nodelay;
    # ... proxy config
}
```

## Security Checklist

- [ ] `DEBUG=False` trong production
- [ ] Strong `DJANGO_SECRET_KEY`
- [ ] HTTPS enabled (SSL certificate)
- [ ] Firewall configured
- [ ] Database backups automated
- [ ] Logs rotation configured
- [ ] Strong API tokens
- [ ] File permissions secure (chown www-data)
- [ ] Keep dependencies updated
- [ ] Monitor error logs

## Health Check

Tạo endpoint health check (đã có sẵn trong Django admin):

```bash
curl https://your-domain.com/admin/
```

Hoặc thêm custom endpoint:

**core/views.py:**
```python
from django.http import JsonResponse

def health_check(request):
    return JsonResponse({'status': 'ok'})
```

**core/urls.py:**
```python
path('health/', views.health_check, name='health_check'),
```

## Troubleshooting

### Application không chạy

```bash
sudo supervisorctl status chatdash
sudo supervisorctl restart chatdash
sudo tail -f /var/log/chatdash_error.log
```

### Nginx 502 Bad Gateway

```bash
# Check Gunicorn running
ps aux | grep gunicorn

# Check port 8000
sudo netstat -tuln | grep 8000

# Restart services
sudo supervisorctl restart chatdash
sudo systemctl restart nginx
```

### Permission errors

```bash
sudo chown -R www-data:www-data /opt/chatdash
sudo chmod -R 755 /opt/chatdash
```

## Update Code

```bash
cd /opt/chatdash
git pull
source venv/bin/activate
pip install -r requirements.txt
python manage.py migrate
python manage.py collectstatic --noinput
sudo supervisorctl restart chatdash
```

---

✅ Done! Chat Dashboard đã sẵn sàng phục vụ production traffic.

