# 🚀 Hướng dẫn Triển khai ChatDash lên Production

## 📋 Tổng quan

Dự án ChatDash đã được chuẩn bị sẵn sàng cho production với:
- ✅ Django 5.0 với ASGI/WebSocket support
- ✅ Cấu hình CSRF cho production
- ✅ Script deployment tự động
- ✅ Cấu hình môi trường production
- ✅ Systemd service configuration

## 🎯 Thông tin Server Production

- **Server IP**: 160.191.48.144
- **Port**: 8004
- **URL**: http://160.191.48.144:8004/
- **Admin**: http://160.191.48.144:8004/admin/

## 🚀 Phương pháp Deployment

### **Phương pháp 1: Sử dụng Script Tự động (Khuyến nghị)**

#### Bước 1: Chạy script chuẩn bị
```powershell
# Trên Windows
.\deploy-production.ps1

# Hoặc trên Linux/Mac
./deploy-production.sh
```

#### Bước 2: Upload files lên server
```bash
# Upload các file cần thiết
scp production.env user@160.191.48.144:/var/www/chatdash/
scp deploy-commands.sh user@160.191.48.144:/var/www/chatdash/
scp chatdash.service user@160.191.48.144:/tmp/
```

#### Bước 3: SSH vào server và chạy deployment
```bash
ssh user@160.191.48.144
cd /var/www/chatdash
chmod +x deploy-commands.sh
./deploy-commands.sh
```

### **Phương pháp 2: Deployment Thủ công**

#### Bước 1: SSH vào server
```bash
ssh user@160.191.48.144
cd /var/www/chatdash
```

#### Bước 2: Pull code mới
```bash
git pull origin main
```

#### Bước 3: Cấu hình môi trường
```bash
# Tạo file .env từ template
cp env.production.example .env

# Chỉnh sửa file .env
nano .env
```

**Nội dung file `.env`:**
```env
DEBUG=False
DJANGO_SECRET_KEY=your-secure-secret-key-here
ALLOWED_HOSTS=160.191.48.144,localhost,127.0.0.1
API_BEARER_TOKEN=your-secure-api-token
FB_PAGE_TOKEN=your-facebook-token
ZALO_OA_TOKEN=your-zalo-token
```

#### Bước 4: Cài đặt dependencies
```bash
# Activate virtual environment
source dashboard-env/bin/activate

# Install/Update packages
pip install -r requirements.txt
```

#### Bước 5: Database và Static files
```bash
# Run migrations
python manage.py migrate

# Collect static files
python manage.py collectstatic --noinput

# Create superuser (nếu chưa có)
python manage.py createsuperuser
```

#### Bước 6: Restart service
```bash
# Restart systemd service
sudo systemctl restart chatdash

# Check status
sudo systemctl status chatdash
```

## 🔧 Cấu hình Systemd Service

### Tạo service file
```bash
sudo nano /etc/systemd/system/chatdash.service
```

**Nội dung:**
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
ExecStart=/var/www/chatdash/dashboard-env/bin/daphne -b 0.0.0.0 -p 8004 chatdash.asgi:application
Restart=always
RestartSec=10

[Install]
WantedBy=multi-user.target
```

### Kích hoạt service
```bash
sudo systemctl daemon-reload
sudo systemctl enable chatdash
sudo systemctl start chatdash
sudo systemctl status chatdash
```

## 🌐 Cấu hình Nginx (Tùy chọn)

### Tạo config file
```bash
sudo nano /etc/nginx/sites-available/chatdash
```

**Nội dung:**
```nginx
server {
    listen 8004;
    server_name 160.191.48.144;

    client_max_body_size 10M;

    location / {
        proxy_pass http://127.0.0.1:8004;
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

    # WebSocket support
    location /ws/ {
        proxy_pass http://127.0.0.1:8004;
        proxy_http_version 1.1;
        proxy_set_header Upgrade $http_upgrade;
        proxy_set_header Connection "upgrade";
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
    }
}
```

### Kích hoạt site
```bash
sudo ln -s /etc/nginx/sites-available/chatdash /etc/nginx/sites-enabled/
sudo nginx -t
sudo systemctl reload nginx
```

## 🔥 Cấu hình Firewall

```bash
# Allow port 8004
sudo ufw allow 8004/tcp

# Check status
sudo ufw status
```

## 🧪 Kiểm tra Deployment

### 1. Kiểm tra service
```bash
sudo systemctl status chatdash
```

### 2. Kiểm tra port
```bash
netstat -tuln | grep 8004
```

### 3. Test HTTP response
```bash
curl -I http://160.191.48.144:8004/
```

### 4. Test trong browser
- Mở: http://160.191.48.144:8004/
- Đăng nhập admin: http://160.191.48.144:8004/admin/

## 📊 Monitoring và Logs

### Xem logs
```bash
# Service logs
sudo journalctl -u chatdash -f

# Application logs
sudo tail -f /var/log/chatdash.log

# Nginx logs (nếu có)
sudo tail -f /var/log/nginx/chatdash_access.log
sudo tail -f /var/log/nginx/chatdash_error.log
```

### Restart services
```bash
# Restart application
sudo systemctl restart chatdash

# Restart Nginx (nếu có)
sudo systemctl restart nginx
```

## 🔄 Update Code

Khi có code mới:

```bash
# SSH vào server
ssh user@160.191.48.144

# Navigate to project
cd /var/www/chatdash

# Pull code
git pull origin main

# Install new dependencies (nếu có)
source dashboard-env/bin/activate
pip install -r requirements.txt

# Run migrations (nếu có)
python manage.py migrate

# Collect static files
python manage.py collectstatic --noinput

# Restart service
sudo systemctl restart chatdash

# Check logs
sudo journalctl -u chatdash -n 50
```

## 🛡️ Security Checklist

- [x] `DEBUG = False` trong production
- [x] Strong `SECRET_KEY`
- [x] `ALLOWED_HOSTS` configured
- [x] `CSRF_TRUSTED_ORIGINS` set
- [ ] HTTPS/SSL enabled (Let's Encrypt)
- [ ] Firewall rules (ufw/iptables)
- [ ] Database backups automated
- [ ] Log rotation configured
- [ ] Strong passwords
- [ ] SSH key authentication only

## 🆘 Troubleshooting

### Service không chạy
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
```bash
# Check settings
python manage.py shell
>>> from django.conf import settings
>>> print(settings.CSRF_TRUSTED_ORIGINS)
>>> print(settings.ALLOWED_HOSTS)
```

### Static files không load
```bash
# Collect lại
python manage.py collectstatic --clear --noinput

# Check permissions
ls -la /var/www/chatdash/staticfiles/
sudo chown -R www-data:www-data /var/www/chatdash/staticfiles/
```

### Port đã được sử dụng
```bash
# Find process
sudo lsof -i :8004

# Kill process
sudo kill -9 <PID>
```

## 📈 Performance Tuning

### Gunicorn workers
```bash
# Rule of thumb: (2 x CPU cores) + 1
# For 2 cores: 5 workers
--workers 5
```

### Database optimization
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

## 🎯 Quick Commands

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

## ✅ Kết quả

Sau khi deployment thành công:

- 🌐 **URL**: http://160.191.48.144:8004/
- 👤 **Admin**: http://160.191.48.144:8004/admin/
- 📱 **Widget**: http://160.191.48.144:8004/template-message/
- 🔌 **API**: http://160.191.48.144:8004/api/

**ChatDash đã sẵn sàng phục vụ production! 🎉**
