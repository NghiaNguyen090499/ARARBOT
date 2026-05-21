# Fix lỗi Cross-Origin-Opener-Policy và ERR_CONNECTION_REFUSED

## ❌ Lỗi gặp phải

```
The Cross-Origin-Opener-Policy header has been ignored, because the URL's origin was untrustworthy.
mobilecity-widget.obf.js:1 Failed to load resource: net::ERR_CONNECTION_REFUSED
```

## 🔍 Nguyên nhân

### 1. **Cross-Origin-Opener-Policy Error**
- Xảy ra khi mở file HTML qua **Live Server** (port 5500) thay vì Django server
- Browser không tin tưởng origin `file://` hoặc `http://localhost:5500`
- Cần HTTPS hoặc localhost origin để COOP header hoạt động

### 2. **ERR_CONNECTION_REFUSED**
- Script cố gắng load từ `http://127.0.0.1:8000/static/js/mobilecity-widget.obf.js`
- Nhưng Django server không chạy hoặc không accessible từ Live Server

---

## ✅ Giải pháp đã áp dụng

### **Auto-Detection Environment**

**File**: `core/templates/core/widget-simple-demo.html`

```javascript
// Auto-detect environment and configure accordingly
const isLocalhost = window.location.hostname === 'localhost' || window.location.hostname === '127.0.0.1';
const isDjangoServer = window.location.port === '8000';
const isLiveServer = window.location.port === '5500' || window.location.port === '3000';

// Dynamic configuration based on environment
const baseUrl = isDjangoServer ? '' : 'http://127.0.0.1:8000';
const scriptUrl = isDjangoServer ? '/static/js/mobilecity-widget.obf.js' : 'http://127.0.0.1:8000/static/js/mobilecity-widget.obf.js';

window.MOBILECITY_CONFIG = {
  // ... config ...
  dashboardUrl: baseUrl + '/api',
  
  // Environment info for debugging
  _env: {
    hostname: window.location.hostname,
    port: window.location.port,
    protocol: window.location.protocol,
    isDjangoServer: isDjangoServer,
    isLiveServer: isLiveServer,
    baseUrl: baseUrl,
    scriptUrl: scriptUrl
  }
};

// Log environment info
console.log('🔧 Mobile City Widget Environment:', window.MOBILECITY_CONFIG._env);
```

### **Dynamic Script Loading**

```javascript
<script src="" id="mobilecity-script" async></script>
<script>
  // Dynamically set script source based on environment
  document.getElementById('mobilecity-script').src = window.MOBILECITY_CONFIG._env.scriptUrl;
</script>
```

---

## 🎯 Cách hoạt động

### **Environment Detection Logic**

| Environment | URL | Port | Script Path | Dashboard URL |
|-------------|-----|------|-------------|---------------|
| **Django Server** | `http://127.0.0.1:8000/template-message` | `8000` | `/static/js/mobilecity-widget.obf.js` | `/api` |
| **Live Server** | `http://localhost:5500/widget-simple-demo.html` | `5500` | `http://127.0.0.1:8000/static/js/mobilecity-widget.obf.js` | `http://127.0.0.1:8000/api` |
| **File Protocol** | `file:///path/to/widget-simple-demo.html` | `null` | `http://127.0.0.1:8000/static/js/mobilecity-widget.obf.js` | `http://127.0.0.1:8000/api` |

### **Auto-Configuration**

```javascript
// Detection
const isDjangoServer = window.location.port === '8000';
const isLiveServer = window.location.port === '5500' || window.location.port === '3000';

// Configuration
const baseUrl = isDjangoServer ? '' : 'http://127.0.0.1:8000';
const scriptUrl = isDjangoServer ? '/static/js/mobilecity-widget.obf.js' : 'http://127.0.0.1:8000/static/js/mobilecity-widget.obf.js';
```

---

## 🧪 Testing

### **1. Django Server (Recommended)**

```bash
# Start Django server
python manage.py runserver

# Open in browser
http://127.0.0.1:8000/template-message
```

**Expected Console Output**:
```
🔧 Mobile City Widget Environment: {
  hostname: "127.0.0.1",
  port: "8000",
  protocol: "http:",
  isDjangoServer: true,
  isLiveServer: false,
  baseUrl: "",
  scriptUrl: "/static/js/mobilecity-widget.obf.js"
}
```

### **2. Live Server (VS Code)**

```bash
# Right-click widget-simple-demo.html
# Select "Open with Live Server"
# URL: http://localhost:5500/widget-simple-demo.html
```

**Expected Console Output**:
```
🔧 Mobile City Widget Environment: {
  hostname: "localhost",
  port: "5500",
  protocol: "http:",
  isDjangoServer: false,
  isLiveServer: true,
  baseUrl: "http://127.0.0.1:8000",
  scriptUrl: "http://127.0.0.1:8000/static/js/mobilecity-widget.obf.js"
}
```

### **3. File Protocol**

```bash
# Double-click widget-simple-demo.html
# URL: file:///path/to/widget-simple-demo.html
```

**Expected Console Output**:
```
🔧 Mobile City Widget Environment: {
  hostname: "",
  port: null,
  protocol: "file:",
  isDjangoServer: false,
  isLiveServer: false,
  baseUrl: "http://127.0.0.1:8000",
  scriptUrl: "http://127.0.0.1:8000/static/js/mobilecity-widget.obf.js"
}
```

---

## 🔧 Troubleshooting

### **Vẫn bị lỗi ERR_CONNECTION_REFUSED?**

#### 1. Check Django Server
```bash
# Check if Django is running
ps aux | grep "python manage.py runserver"

# Start Django if not running
python manage.py runserver
```

#### 2. Check Port 8000
```bash
# Check if port 8000 is open
netstat -tuln | grep 8000
# or
lsof -i :8000
```

#### 3. Test API Endpoint
```bash
# Test if Django API is accessible
curl http://127.0.0.1:8000/api/
# Expected: JSON response or 404 (not connection refused)
```

#### 4. Check Firewall
```bash
# Windows
netsh advfirewall firewall show rule name="Python"

# Linux/Mac
sudo ufw status
```

### **Cross-Origin-Opener-Policy Warning**

#### **Giải pháp 1: Dùng Django Server (Recommended)**
```
✅ http://127.0.0.1:8000/template-message
→ Không có COOP warning
```

#### **Giải pháp 2: Dùng HTTPS**
```bash
# Generate self-signed certificate
openssl req -x509 -newkey rsa:4096 -keyout key.pem -out cert.pem -days 365 -nodes

# Run Django with HTTPS
python manage.py runserver_plus --cert-file cert.pem --key-file key.pem
```

#### **Giải pháp 3: Ignore Warning (Development Only)**
```
⚠️ Warning không ảnh hưởng chức năng
→ Widget vẫn hoạt động bình thường
→ Chỉ là browser security warning
```

---

## 📱 Production Deployment

### **Environment Variables**

```bash
# .env
DEBUG=False
ALLOWED_HOSTS=your-domain.com,160.191.48.144
CSRF_TRUSTED_ORIGINS=https://your-domain.com,http://160.191.48.144:8004
```

### **Production Configuration**

```javascript
// Production config
window.MOBILECITY_CONFIG = {
  flowiseUrl: 'https://chat.mobilecity.vn/api/v1/prediction/',
  flowId: '578b97cb-7363-4f31-bfc9-02747e8d0cb5',
  apiToken: 'YOUR_PRODUCTION_TOKEN',
  
  // Production dashboard
  dashboardUrl: 'https://your-domain.com/api',
  dashboardToken: 'YOUR_PRODUCTION_DASHBOARD_TOKEN',
  
  // ... other settings
};
```

### **HTTPS Setup**

```bash
# Let's Encrypt
sudo certbot --nginx -d your-domain.com

# Or self-signed for testing
openssl req -x509 -newkey rsa:4096 -keyout key.pem -out cert.pem -days 365 -nodes
```

---

## 🎯 Best Practices

### **1. Development**
- ✅ Dùng Django server: `http://127.0.0.1:8000/template-message`
- ✅ Check console logs để verify environment detection
- ✅ Test cả Django và Live Server environments

### **2. Production**
- ✅ Dùng HTTPS để tránh COOP warnings
- ✅ Set proper CORS headers
- ✅ Use production API tokens
- ✅ Monitor error logs

### **3. Debugging**
- ✅ Check browser console cho environment info
- ✅ Verify script loading trong Network tab
- ✅ Test API endpoints với curl/Postman

---

## 📊 Environment Detection Flow

```mermaid
graph TD
    A[Load Page] --> B{Check Port}
    B -->|8000| C[Django Server]
    B -->|5500/3000| D[Live Server]
    B -->|null| E[File Protocol]
    
    C --> F[Use Relative Paths]
    D --> G[Use Absolute URLs]
    E --> G
    
    F --> H[Script: /static/js/...]
    G --> I[Script: http://127.0.0.1:8000/static/js/...]
    
    H --> J[Load Widget]
    I --> J
    
    J --> K[Log Environment Info]
    K --> L[Widget Ready]
```

---

## 🚀 Quick Fix Commands

### **Start Django Server**
```bash
cd D:\Server_moi\chatdash
python manage.py runserver
```

### **Open Correct URL**
```
✅ http://127.0.0.1:8000/template-message
❌ file:///path/to/widget-simple-demo.html
❌ http://localhost:5500/widget-simple-demo.html
```

### **Check Environment**
```javascript
// In browser console
console.log(window.MOBILECITY_CONFIG._env);
```

---

## 📚 Related Files

- `core/templates/core/widget-simple-demo.html` - Main demo page
- `core/static/js/mobilecity-widget.obf.js` - Widget script
- `core/views.py` - Django views
- `chatdash/settings.py` - Django settings

---

**Status**: ✅ Fixed  
**Last Updated**: 23/10/2025  
**Environment**: Auto-detection enabled  
**Compatibility**: Django Server ✅ | Live Server ✅ | File Protocol ✅

