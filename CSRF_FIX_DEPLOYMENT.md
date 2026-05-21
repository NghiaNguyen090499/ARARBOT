# Fix lỗi CSRF trên Production

## ❌ Lỗi gặp phải

```
Forbidden (403)
CSRF verification failed. Request aborted.
Reason: CSRF token from POST incorrect.
```

Lỗi này xảy ra khi deploy lên server production tại `http://160.191.48.144:8004/login`

---

## ✅ Giải pháp đã áp dụng

### 1. Cập nhật ALLOWED_HOSTS

**File**: `chatdash/settings.py`

```python
ALLOWED_HOSTS = [
    'localhost',
    '127.0.0.1',
    '160.191.48.144',  # ← Thêm IP production
]
```

### 2. Thêm CSRF_TRUSTED_ORIGINS

**File**: `chatdash/settings.py`

```python
# CSRF Settings for Production
CSRF_TRUSTED_ORIGINS = [
    'http://localhost:8000',
    'http://127.0.0.1:8000',
    'http://160.191.48.144:8004',   # ← Production URL
    'https://160.191.48.144:8004',  # ← HTTPS nếu có
]
```

### 3. Cookie Settings

```python
# Cookie settings
CSRF_COOKIE_HTTPONLY = False  # Allow JavaScript to read CSRF token
CSRF_COOKIE_SAMESITE = 'Lax'
SESSION_COOKIE_SAMESITE = 'Lax'

# Only use secure cookies in production with HTTPS
CSRF_COOKIE_SECURE = False  # Set to True nếu dùng HTTPS
SESSION_COOKIE_SECURE = False  # Set to True nếu dùng HTTPS
```

---

## 🚀 Deploy lên Production

### Bước 1: Cập nhật code

```bash
# Trên local
git add .
git commit -m "Fix CSRF for production"
git push origin main
```

### Bước 2: Pull code trên server

```bash
# SSH vào server production
ssh user@160.191.48.144

# Di chuyển đến thư mục project
cd /path/to/chatdash

# Pull code mới
git pull origin main
```

### Bước 3: Restart server

#### Nếu dùng Gunicorn:
```bash
sudo systemctl restart gunicorn
sudo systemctl restart nginx
```

#### Nếu dùng systemd service:
```bash
sudo systemctl restart chatdash
```

#### Nếu chạy manual:
```bash
# Kill process cũ
pkill -f "python manage.py runserver"

# Chạy lại
python manage.py runserver 0.0.0.0:8004
```

### Bước 4: Clear browser cache

Trên browser:
1. Mở DevTools (F12)
2. Right-click vào nút Refresh
3. Chọn "Empty Cache and Hard Reload"

Hoặc:
- Chrome: Ctrl + Shift + Delete
- Firefox: Ctrl + Shift + Delete
- Edge: Ctrl + Shift + Delete

✅ Check cookies enabled

---

## 🧪 Kiểm tra

### 1. Test CSRF Token

Mở http://160.191.48.144:8004/ và check console (F12):

```javascript
// Check cookie có CSRF token không
document.cookie
// Phải thấy: csrftoken=...
```

### 2. Test Login

1. Mở http://160.191.48.144:8004/
2. Click "Đăng nhập"
3. Nhập username/password
4. Submit

**Expected**: Login thành công, không có lỗi CSRF

### 3. Check Response Headers

Trong DevTools > Network tab:
```
Set-Cookie: csrftoken=...; Path=/; SameSite=Lax
Set-Cookie: sessionid=...; Path=/; SameSite=Lax
```

---

## ⚠️ Troubleshooting

### Vẫn bị lỗi CSRF?

#### 1. Check CSRF_TRUSTED_ORIGINS

```bash
# Trên server
python manage.py shell
```

```python
from django.conf import settings
print(settings.CSRF_TRUSTED_ORIGINS)
# Phải thấy: ['http://160.191.48.144:8004', ...]
```

#### 2. Check ALLOWED_HOSTS

```python
print(settings.ALLOWED_HOSTS)
# Phải thấy: ['160.191.48.144', ...]
```

#### 3. Check cookies

Trong browser DevTools > Application > Cookies:
- `csrftoken` phải tồn tại
- Domain: `160.191.48.144`
- Path: `/`
- SameSite: `Lax`

#### 4. Hard reload page

CSRF token có thể bị cached. Thử:
```
Ctrl + F5 (Windows)
Cmd + Shift + R (Mac)
```

#### 5. Check server logs

```bash
# Gunicorn logs
sudo journalctl -u gunicorn -f

# Nginx logs
sudo tail -f /var/log/nginx/error.log

# Django logs
tail -f /path/to/chatdash/logs/django.log
```

#### 6. Disable CSRF (Temporary - DEBUG ONLY)

**KHÔNG DÙNG TRONG PRODUCTION!** Chỉ để test:

```python
# core/views.py
from django.views.decorators.csrf import csrf_exempt

@csrf_exempt  # ← Chỉ để test
def login_view(request):
    ...
```

---

## 🔧 Environment Variables

Tạo file `.env` trên production:

```bash
# .env
DEBUG=False
DJANGO_SECRET_KEY=your-secret-key-here-change-me
ALLOWED_HOSTS=160.191.48.144,localhost,127.0.0.1
API_BEARER_TOKEN=your-production-token
```

Load trong `settings.py`:

```python
from dotenv import load_dotenv
load_dotenv()

DEBUG = os.getenv('DEBUG', 'False') == 'True'
SECRET_KEY = os.getenv('DJANGO_SECRET_KEY')
ALLOWED_HOSTS = os.getenv('ALLOWED_HOSTS').split(',')
```

---

## 🌐 Nếu dùng Nginx Proxy

**File**: `/etc/nginx/sites-available/chatdash`

```nginx
server {
    listen 8004;
    server_name 160.191.48.144;

    location / {
        proxy_pass http://127.0.0.1:8000;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
    }

    location /static/ {
        alias /path/to/chatdash/staticfiles/;
    }
}
```

Restart Nginx:
```bash
sudo nginx -t
sudo systemctl restart nginx
```

---

## 🔐 Production Security Checklist

Khi deploy production, đảm bảo:

- [x] `DEBUG = False`
- [x] `SECRET_KEY` unique và secure
- [x] `ALLOWED_HOSTS` chỉ có domains cần thiết
- [x] `CSRF_TRUSTED_ORIGINS` chính xác
- [ ] `CSRF_COOKIE_SECURE = True` (nếu dùng HTTPS)
- [ ] `SESSION_COOKIE_SECURE = True` (nếu dùng HTTPS)
- [ ] Firewall rules
- [ ] SSL/TLS certificate (Let's Encrypt)
- [ ] Database backups
- [ ] Log monitoring

---

## 📋 Quick Fix Checklist

Làm theo thứ tự:

1. ✅ Update `ALLOWED_HOSTS` with `160.191.48.144`
2. ✅ Add `CSRF_TRUSTED_ORIGINS` with `http://160.191.48.144:8004`
3. ✅ Set cookie settings (SameSite, HttpOnly, Secure)
4. ⚙️ Restart server
5. 🔄 Hard reload browser (Ctrl+F5)
6. 🧪 Test login
7. ✅ Check console for errors
8. 📊 Monitor logs

---

## 🎯 Kết quả mong đợi

Sau khi fix:

```
✅ http://160.191.48.144:8004/ → Load OK
✅ Modal login hiển thị
✅ Nhập username/password → Submit
✅ Login thành công
✅ Redirect đến dashboard
✅ Không có lỗi CSRF
```

---

## 🆘 Cần hỗ trợ thêm?

### Các lỗi thường gặp:

| Lỗi | Nguyên nhân | Giải pháp |
|-----|------------|-----------|
| CSRF token missing | Template không có {% csrf_token %} | Check base.html dòng 532 |
| CSRF token incorrect | Token bị rotate sau login | Hard reload page (Ctrl+F5) |
| Cookies blocked | Browser không accept cookies | Enable cookies in settings |
| Wrong origin | CSRF_TRUSTED_ORIGINS sai | Check URL trong settings |
| Connection refused | Server không chạy | Restart server |

### Check list debug:

```bash
# 1. Server running?
ps aux | grep python

# 2. Port open?
netstat -tuln | grep 8004

# 3. Firewall?
sudo ufw status

# 4. Settings loaded?
python manage.py shell
>>> from django.conf import settings
>>> settings.CSRF_TRUSTED_ORIGINS

# 5. Static files collected?
python manage.py collectstatic --noinput
```

---

## 📚 Tài liệu tham khảo

- [Django CSRF Protection](https://docs.djangoproject.com/en/5.0/ref/csrf/)
- [Django Deployment Checklist](https://docs.djangoproject.com/en/5.0/howto/deployment/checklist/)
- [CSRF_TRUSTED_ORIGINS](https://docs.djangoproject.com/en/5.0/ref/settings/#csrf-trusted-origins)

---

**Version**: 1.0  
**Last Updated**: 23/10/2025  
**Server**: http://160.191.48.144:8004/  
**Status**: ✅ Fixed



