# Setup HTTPS cho Production Server

## 🎯 Vấn đề hiện tại

```
The Cross-Origin-Opener-Policy header has been ignored, because the URL's origin was untrustworthy.
Please deliver the response using the HTTPS protocol.
```

**Nguyên nhân**: `http://160.191.48.144:8004` không được browser coi là "trustworthy origin"

## ✅ Giải pháp: Setup HTTPS

---

## 🔧 Option 1: Let's Encrypt SSL (Recommended)

### **Bước 1: Install Certbot**

```bash
# Ubuntu/Debian
sudo apt update
sudo apt install certbot python3-certbot-nginx

# CentOS/RHEL
sudo yum install certbot python3-certbot-nginx
```

### **Bước 2: Generate SSL Certificate**

```bash
# Generate certificate
sudo certbot --nginx -d 160.191.48.144

# Hoặc nếu không có domain name
sudo certbot certonly --standalone -d 160.191.48.144
```

### **Bước 3: Configure Nginx**

**File**: `/etc/nginx/sites-available/chatdash`

```nginx
server {
    listen 80;
    server_name 160.191.48.144;
    return 301 https://$server_name$request_uri;
}

server {
    listen 443 ssl http2;
    server_name 160.191.48.144;

    # SSL Configuration
    ssl_certificate /etc/letsencrypt/live/160.191.48.144/fullchain.pem;
    ssl_certificate_key /etc/letsencrypt/live/160.191.48.144/privkey.pem;
    
    # SSL Security
    ssl_protocols TLSv1.2 TLSv1.3;
    ssl_ciphers ECDHE-RSA-AES256-GCM-SHA512:DHE-RSA-AES256-GCM-SHA512:ECDHE-RSA-AES256-GCM-SHA384:DHE-RSA-AES256-GCM-SHA384;
    ssl_prefer_server_ciphers off;
    ssl_session_cache shared:SSL:10m;
    ssl_session_timeout 10m;

    # Security Headers
    add_header Strict-Transport-Security "max-age=31536000; includeSubDomains" always;
    add_header X-Frame-Options SAMEORIGIN always;
    add_header X-Content-Type-Options nosniff always;
    add_header X-XSS-Protection "1; mode=block" always;
    add_header Cross-Origin-Opener-Policy same-origin always;
    add_header Cross-Origin-Embedder-Policy unsafe-none always;

    # Django Application
    location / {
        proxy_pass http://127.0.0.1:8000;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
        proxy_redirect off;
    }

    # Static Files
    location /static/ {
        alias /var/www/chatdash/staticfiles/;
        expires 30d;
        add_header Cache-Control "public, immutable";
    }

    # Logging
    access_log /var/log/nginx/chatdash_ssl_access.log;
    error_log /var/log/nginx/chatdash_ssl_error.log;
}
```

### **Bước 4: Enable Site**

```bash
# Create symlink
sudo ln -s /etc/nginx/sites-available/chatdash /etc/nginx/sites-enabled/

# Test configuration
sudo nginx -t

# Restart Nginx
sudo systemctl restart nginx
```

### **Bước 5: Auto-renewal**

```bash
# Test renewal
sudo certbot renew --dry-run

# Add to crontab
sudo crontab -e
# Add this line:
0 12 * * * /usr/bin/certbot renew --quiet
```

---

## 🔧 Option 2: Self-Signed Certificate (Development)

### **Bước 1: Generate Self-Signed Certificate**

```bash
# Create certificate directory
sudo mkdir -p /etc/ssl/chatdash
cd /etc/ssl/chatdash

# Generate private key
sudo openssl genrsa -out chatdash.key 2048

# Generate certificate
sudo openssl req -new -x509 -key chatdash.key -out chatdash.crt -days 365 -subj "/C=VN/ST=HCM/L=HCM/O=MobileCity/OU=IT/CN=160.191.48.144"

# Set permissions
sudo chmod 600 chatdash.key
sudo chmod 644 chatdash.crt
```

### **Bước 2: Configure Nginx với Self-Signed**

**File**: `/etc/nginx/sites-available/chatdash`

```nginx
server {
    listen 80;
    server_name 160.191.48.144;
    return 301 https://$server_name$request_uri;
}

server {
    listen 443 ssl http2;
    server_name 160.191.48.144;

    # Self-signed SSL
    ssl_certificate /etc/ssl/chatdash/chatdash.crt;
    ssl_certificate_key /etc/ssl/chatdash/chatdash.key;
    
    # SSL Security
    ssl_protocols TLSv1.2 TLSv1.3;
    ssl_ciphers ECDHE-RSA-AES256-GCM-SHA512:DHE-RSA-AES256-GCM-SHA512;
    ssl_prefer_server_ciphers off;

    # Security Headers
    add_header Strict-Transport-Security "max-age=31536000; includeSubDomains" always;
    add_header X-Frame-Options SAMEORIGIN always;
    add_header Cross-Origin-Opener-Policy same-origin always;
    add_header Cross-Origin-Embedder-Policy unsafe-none always;

    # Django Application
    location / {
        proxy_pass http://127.0.0.1:8000;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
    }

    # Static Files
    location /static/ {
        alias /var/www/chatdash/staticfiles/;
    }
}
```

### **Bước 3: Restart Services**

```bash
# Test Nginx config
sudo nginx -t

# Restart Nginx
sudo systemctl restart nginx

# Restart Django (if using systemd)
sudo systemctl restart chatdash
```

---

## 🔧 Option 3: Django với HTTPS (Quick Fix)

### **Bước 1: Install django-extensions**

```bash
pip install django-extensions
```

### **Bước 2: Add to INSTALLED_APPS**

**File**: `chatdash/settings.py`

```python
INSTALLED_APPS = [
    'django.contrib.admin',
    'django.contrib.auth',
    'django.contrib.contenttypes',
    'django.contrib.sessions',
    'django.contrib.messages',
    'django.contrib.staticfiles',
    'corsheaders',
    'django_extensions',  # ← Add this
    'core',
]
```

### **Bước 3: Generate Self-Signed Certificate**

```bash
# In project directory
mkdir ssl
cd ssl

# Generate certificate
openssl req -x509 -newkey rsa:4096 -keyout key.pem -out cert.pem -days 365 -nodes -subj "/C=VN/ST=HCM/L=HCM/O=MobileCity/CN=160.191.48.144"
```

### **Bước 4: Run Django với HTTPS**

```bash
# Run with HTTPS
python manage.py runserver_plus --cert-file ssl/cert.pem --key-file ssl/key.pem 0.0.0.0:8004
```

### **Bước 5: Update Settings**

**File**: `chatdash/settings.py`

```python
# HTTPS Settings
CSRF_COOKIE_SECURE = True
SESSION_COOKIE_SECURE = True
SECURE_SSL_REDIRECT = True
SECURE_PROXY_SSL_HEADER = ('HTTP_X_FORWARDED_PROTO', 'https')

# Update CSRF_TRUSTED_ORIGINS
CSRF_TRUSTED_ORIGINS = [
    'http://localhost:8000',
    'http://127.0.0.1:8000',
    'http://160.191.48.144:8004',
    'https://160.191.48.144:8004',  # ← Add HTTPS
    'https://160.191.48.144',       # ← Add without port
]
```

---

## 🧪 Testing HTTPS

### **1. Test Certificate**

```bash
# Check certificate
openssl x509 -in /etc/ssl/chatdash/chatdash.crt -text -noout

# Test HTTPS connection
curl -k https://160.191.48.144:8004/
```

### **2. Browser Test**

```
✅ https://160.191.48.144:8004/template-message
✅ Không có COOP warning
✅ Green lock icon
```

### **3. Widget Test**

```javascript
// Console should show:
🔧 Mobile City Widget Environment: {
  hostname: "160.191.48.144",
  port: "8004",
  protocol: "https:",  // ← Should be https
  isDjangoServer: true,
  scriptUrl: "/static/js/mobilecity-widget.obf.js"
}
```

---

## 🔧 Update Widget Configuration

### **File**: `core/templates/core/widget-simple-demo.html`

```javascript
// Update for HTTPS
const baseUrl = isDjangoServer ? '' : 'https://160.191.48.144:8004';
const scriptUrl = isDjangoServer ? '/static/js/mobilecity-widget.obf.js' : 'https://160.191.48.144:8004/static/js/mobilecity-widget.obf.js';

window.MOBILECITY_CONFIG = {
  // ... other config ...
  dashboardUrl: baseUrl + '/api',
  
  // Environment info
  _env: {
    hostname: window.location.hostname,
    port: window.location.port,
    protocol: window.location.protocol,  // Should be "https:"
    isDjangoServer: isDjangoServer,
    isLiveServer: isLiveServer,
    baseUrl: baseUrl,
    scriptUrl: scriptUrl
  }
};
```

---

## 🚀 Quick Setup Script

**File**: `setup-https.sh`

```bash
#!/bin/bash

echo "🔒 Setting up HTTPS for ChatDash..."

# Create SSL directory
sudo mkdir -p /etc/ssl/chatdash
cd /etc/ssl/chatdash

# Generate self-signed certificate
sudo openssl genrsa -out chatdash.key 2048
sudo openssl req -new -x509 -key chatdash.key -out chatdash.crt -days 365 -subj "/C=VN/ST=HCM/L=HCM/O=MobileCity/CN=160.191.48.144"

# Set permissions
sudo chmod 600 chatdash.key
sudo chmod 644 chatdash.crt

# Create Nginx config
sudo tee /etc/nginx/sites-available/chatdash << 'EOF'
server {
    listen 80;
    server_name 160.191.48.144;
    return 301 https://$server_name$request_uri;
}

server {
    listen 443 ssl http2;
    server_name 160.191.48.144;

    ssl_certificate /etc/ssl/chatdash/chatdash.crt;
    ssl_certificate_key /etc/ssl/chatdash/chatdash.key;
    
    ssl_protocols TLSv1.2 TLSv1.3;
    ssl_prefer_server_ciphers off;

    add_header Strict-Transport-Security "max-age=31536000; includeSubDomains" always;
    add_header X-Frame-Options SAMEORIGIN always;
    add_header Cross-Origin-Opener-Policy same-origin always;

    location / {
        proxy_pass http://127.0.0.1:8000;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
    }

    location /static/ {
        alias /var/www/chatdash/staticfiles/;
    }
}
EOF

# Enable site
sudo ln -sf /etc/nginx/sites-available/chatdash /etc/nginx/sites-enabled/

# Test and restart
sudo nginx -t && sudo systemctl restart nginx

echo "✅ HTTPS setup complete!"
echo "🌐 Access: https://160.191.48.144:8004/"
echo "⚠️  Browser will show security warning for self-signed certificate"
echo "   Click 'Advanced' → 'Proceed to 160.191.48.144 (unsafe)'"
```

**Run script:**
```bash
chmod +x setup-https.sh
sudo ./setup-https.sh
```

---

## 🎯 Kết quả mong đợi

### **Before (HTTP)**
```
❌ Cross-Origin-Opener-Policy header has been ignored
❌ URL's origin was untrustworthy
❌ Browser security warning
```

### **After (HTTPS)**
```
✅ No COOP warnings
✅ Trustworthy origin
✅ Green lock icon
✅ Widget hoạt động hoàn hảo
```

---

## 📚 Tài liệu tham khảo

- [Let's Encrypt](https://letsencrypt.org/)
- [Nginx SSL Configuration](https://nginx.org/en/docs/http/configuring_https_servers.html)
- [Django HTTPS](https://docs.djangoproject.com/en/5.0/topics/security/#ssl-https)
- [Trustworthy Origins](https://www.w3.org/TR/powerful-features/#potentially-trustworthy-origin)

---

**Status**: 🔒 HTTPS Setup Guide  
**Last Updated**: 23/10/2025  
**Server**: 160.191.48.144:8004  
**Next Step**: Choose HTTPS option and implement

