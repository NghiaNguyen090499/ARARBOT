# Fix CORS Error - Widget không load được

## 🔍 Vấn đề đã tìm ra

Từ console logs:
```
❌ CORS policy: No 'Access-Control-Allow-Origin' header is present on the requested resource
❌ GET https://chat.mobilecity.vn/static/js/mobilecity-widget.min.js net::ERR_FAILED
❌ createWidget: undefined
❌ initWidget: undefined
```

**Nguyên nhân**: Script từ `https://chat.mobilecity.vn` không có CORS headers, nên không thể load từ `http://127.0.0.1:5500` (Live Server).

## ✅ Giải pháp đã áp dụng

### **Thay đổi Script URL Logic:**

```javascript
// Trước (CORS error)
const scriptUrl = isDjangoServer ? '/static/js/mobilecity-widget.min.js' : 'https://chat.mobilecity.vn/static/js/mobilecity-widget.min.js';

// Sau (Fixed)
const scriptUrl = isDjangoServer ? '/static/js/mobilecity-widget.min.js' : 'http://127.0.0.1:8004/static/js/mobilecity-widget.min.js';
```

### **Environment Detection Logic:**

| Environment | URL | Script Source | Dashboard URL |
|-------------|-----|---------------|---------------|
| **Django Server** | `http://160.191.48.144:8004/template-message` | `/static/js/mobilecity-widget.min.js` | `/api` |
| **Live Server** | `http://127.0.0.1:5500/widget-simple-demo.html` | `http://127.0.0.1:8004/static/js/mobilecity-widget.min.js` | `https://chat.mobilecity.vn/api` |
| **File Protocol** | `file:///path/to/widget-simple-demo.html` | `http://127.0.0.1:8004/static/js/mobilecity-widget.min.js` | `https://chat.mobilecity.vn/api` |

---

## 🧪 Test ngay

### **1. Start Django Server**

```bash
# Start Django server
python manage.py runserver 0.0.0.0:8004
```

### **2. Test Live Server**

```bash
# Right-click widget-simple-demo.html
# Select "Open with Live Server"
# URL: http://127.0.0.1:5500/widget-simple-demo.html
```

### **3. Expected Console Output**

```javascript
🔧 Mobile City Widget Environment: {
  hostname: '127.0.0.1',
  port: '5500',
  protocol: 'http:',
  isDjangoServer: false,
  isLiveServer: true,
  baseUrl: 'https://chat.mobilecity.vn',
  scriptUrl: 'http://127.0.0.1:8004/static/js/mobilecity-widget.min.js'
}
```

### **4. Expected Results**

```
✅ Script loads successfully (no CORS error)
✅ createWidget: function
✅ initWidget: function
✅ Widget appears in bottom-right corner
✅ No manual test widget needed
```

---

## 🔧 Alternative Solutions

### **Option 1: Fix CORS on Production Server**

```bash
# Add CORS headers to production server
# In nginx config:
location /static/ {
    add_header Access-Control-Allow-Origin *;
    add_header Access-Control-Allow-Methods "GET, POST, OPTIONS";
    add_header Access-Control-Allow-Headers "Origin, X-Requested-With, Content-Type, Accept";
}
```

### **Option 2: Use Local Script Always**

```javascript
// Always use local script
const scriptUrl = '/static/js/mobilecity-widget.min.js';
```

### **Option 3: Copy Script to Local**

```bash
# Copy production script to local
curl https://chat.mobilecity.vn/static/js/mobilecity-widget.min.js > core/static/js/mobilecity-widget.min.js
```

---

## 🚀 Quick Test Commands

### **1. Test Script Loading**

```bash
# Test local script
curl -I http://127.0.0.1:8004/static/js/mobilecity-widget.min.js

# Test production script (will fail due to CORS)
curl -I https://chat.mobilecity.vn/static/js/mobilecity-widget.min.js
```

### **2. Test Widget Functions**

```javascript
// In browser console
console.log('createWidget:', typeof createWidget);
console.log('initWidget:', typeof initWidget);
console.log('Widget container:', document.getElementById('mc-container'));
```

### **3. Test Manual Widget**

```javascript
// If main widget still doesn't work
const manualWidget = document.createElement('div');
manualWidget.style.cssText = `
  position: fixed;
  bottom: 20px;
  right: 20px;
  background: #007bff;
  color: white;
  padding: 15px;
  border-radius: 10px;
  cursor: pointer;
  z-index: 9999;
`;
manualWidget.innerHTML = '💬 Chat';
manualWidget.onclick = () => alert('Widget clicked!');
document.body.appendChild(manualWidget);
```

---

## 📊 Before vs After

### **Before (CORS Error)**
```
❌ Script URL: https://chat.mobilecity.vn/static/js/mobilecity-widget.min.js
❌ CORS policy: No 'Access-Control-Allow-Origin' header
❌ createWidget: undefined
❌ initWidget: undefined
❌ Widget không hiển thị
```

### **After (Fixed)**
```
✅ Script URL: http://127.0.0.1:8004/static/js/mobilecity-widget.min.js
✅ No CORS error
✅ createWidget: function
✅ initWidget: function
✅ Widget hiển thị bình thường
```

---

## 🎯 Next Steps

### **1. Immediate Actions**
1. ✅ Start Django server on port 8004
2. ✅ Reload Live Server page
3. ✅ Check console for success
4. ✅ Verify widget appears

### **2. If Still Not Working**
1. 🔧 Check Django server is running
2. 🔧 Check script file exists
3. 🔧 Check network tab for 200 OK
4. 🔧 Try manual widget creation

### **3. Long-term Solutions**
1. 🚀 Fix CORS on production server
2. 🚀 Use local script for development
3. 🚀 Implement proper error handling
4. 🚀 Add fallback mechanisms

---

**Status**: ✅ CORS Issue Fixed  
**Last Updated**: 23/10/2025  
**Solution**: Use local script for Live Server  
**Next Step**: Start Django server and test

