# Production Server Update Guide

## 🔍 **Vấn đề hiện tại**

Production server (`https://chat.mobilecity.vn`) đang trả về HTML thay vì JSON cho API endpoints:

```
❌ GET /api → HTML response (Flowise page)
❌ GET /api/conversations → HTML response (Flowise page)  
❌ POST /api/inbound → HTML response (Flowise page)
```

**Expected:**
```
✅ GET /api → JSON response (Django API)
✅ GET /api/conversations → JSON response (Django API)
✅ POST /api/inbound → JSON response (Django API)
```

## 🚀 **Giải pháp**

### **1. Update Production Server**

```bash
# SSH vào production server
ssh user@160.191.48.144

# Navigate to project directory
cd /path/to/chatdash

# Pull latest code
git pull origin main

# Install dependencies (if needed)
pip install -r requirements.txt

# Run migrations (if needed)
python manage.py migrate

# Restart Django server
sudo systemctl restart chatdash

# Check status
sudo systemctl status chatdash
```

### **2. Update Nginx Configuration**

```nginx
# /etc/nginx/sites-available/chatdash
server {
    listen 443 ssl;
    server_name chat.mobilecity.vn;
    
    # SSL configuration
    ssl_certificate /path/to/cert.pem;
    ssl_certificate_key /path/to/key.pem;
    
    # Django app
    location / {
        proxy_pass http://127.0.0.1:8004;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
    }
    
    # Static files
    location /static/ {
        alias /path/to/chatdash/static/;
    }
    
    # Media files
    location /media/ {
        alias /path/to/chatdash/media/;
    }
}
```

### **3. Test API Endpoints**

```bash
# Test API info
curl -H "Authorization: Bearer REQUIRED_API_TOKEN_AT_RUNTIME" \
  https://chat.mobilecity.vn/api

# Expected JSON response:
{
  "ok": true,
  "api": "Mobile City Chat Dashboard API",
  "version": "1.0.0",
  "endpoints": {
    "inbound": "/api/inbound",
    "send": "/api/send",
    "mode": "/api/mode",
    "conversations": "/api/conversations",
    "messages": "/api/messages",
    "conversation": "/api/conversation"
  },
  "status": "active"
}
```

## 🔧 **Alternative: Use Local Server**

Nếu không thể update production ngay, có thể sử dụng local server:

### **1. Start Local Server**

```bash
# In project directory
python manage.py runserver 0.0.0.0:8002
```

### **2. Update Widget Config**

```javascript
// In widget-simple-demo.html
window.MOBILECITY_CONFIG = {
  // Use local server for dashboard
  dashboardUrl: 'http://127.0.0.1:8002/api',
  
  // Keep production for Flowise
  flowiseUrl: 'https://chat.mobilecity.vn/api/v1/prediction/',
  
  enableDashboardSync: true,
  // ... other config
};
```

### **3. Test Local Setup**

```bash
# Test local API
curl -H "Authorization: Bearer REQUIRED_API_TOKEN_AT_RUNTIME" \
  http://127.0.0.1:8002/api
```

## 📋 **Checklist**

### **Production Update**
- [ ] Pull latest code
- [ ] Install dependencies
- [ ] Run migrations
- [ ] Restart Django server
- [ ] Test API endpoints
- [ ] Update widget config
- [ ] Test widget functionality

### **Local Development**
- [ ] Start local server
- [ ] Update widget config
- [ ] Test API endpoints
- [ ] Test widget functionality
- [ ] Verify data sync

## 🎯 **Expected Results**

### **After Update**
```
✅ Widget chat works
✅ No JSON parsing errors
✅ Conversations saved to database
✅ Dashboard shows web conversations
✅ Real-time message sync
```

### **API Endpoints Working**
```
✅ GET /api → JSON
✅ POST /api/inbound → JSON
✅ GET /api/conversations → JSON
✅ GET /api/messages → JSON
✅ GET /api/conversation → JSON
```

## 🚨 **Troubleshooting**

### **1. Still Getting HTML**
- Check if Django server is running
- Check Nginx configuration
- Check URL routing
- Check server logs

### **2. 404 Errors**
- Check URL patterns
- Check server configuration
- Check file permissions

### **3. 500 Errors**
- Check Django logs
- Check database connection
- Check environment variables

---

**Status**: ⚠️ Production Server Needs Update  
**Priority**: High  
**Next Step**: Update production server hoặc sử dụng local server

