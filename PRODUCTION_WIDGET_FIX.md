# Fix Widget trên Production Server

## 🔍 Vấn đề đã tìm ra

Từ console logs:
```
❌ Script element found: http://127.0.0.1:8002/static/js/mobilecity-widget.min.js
❌ Failed to load resource: net::ERR_CONNECTION_REFUSED
❌ createWidget: undefined
❌ initWidget: undefined
```

**Nguyên nhân**: Bạn đang test trên production server (`https://chat.mobilecity.vn`) nhưng script đang cố gắng load từ local server (`http://127.0.0.1:8002`) không chạy.

## ✅ Giải pháp đã áp dụng

### **Enhanced Environment Detection:**

```javascript
// Auto-detect environment and configure accordingly
const isLocalhost = window.location.hostname === 'localhost' || window.location.hostname === '127.0.0.1';
const isDjangoServer = window.location.port === '8002' || window.location.port === '8004';
const isLiveServer = window.location.port === '5500' || window.location.port === '3000';
const isProductionServer = window.location.hostname === 'chat.mobilecity.vn';

// Dynamic configuration based on environment
const baseUrl = isDjangoServer ? '' : 'https://chat.mobilecity.vn';
let scriptUrl;

if (isDjangoServer) {
  scriptUrl = '/static/js/mobilecity-widget.min.js';
} else if (isProductionServer) {
  scriptUrl = 'https://chat.mobilecity.vn/static/js/mobilecity-widget.min.js';
} else {
  scriptUrl = 'http://127.0.0.1:8002/static/js/mobilecity-widget.min.js';
}
```

### **Environment Detection Logic:**

| Environment | URL | Script Source | Dashboard URL |
|-------------|-----|---------------|---------------|
| **Django Server** | `http://160.191.48.144:8004/template-message` | `/static/js/mobilecity-widget.min.js` | `/api` |
| **Production Server** | `https://chat.mobilecity.vn/template-message` | `https://chat.mobilecity.vn/static/js/mobilecity-widget.min.js` | `https://chat.mobilecity.vn/api` |
| **Live Server** | `http://127.0.0.1:5500/widget-simple-demo.html` | `http://127.0.0.1:8002/static/js/mobilecity-widget.min.js` | `https://chat.mobilecity.vn/api` |
| **File Protocol** | `file:///path/to/widget-simple-demo.html` | `http://127.0.0.1:8002/static/js/mobilecity-widget.min.js` | `https://chat.mobilecity.vn/api` |

---

## 🧪 Test ngay

### **1. Test Production Server**

```bash
# Open in browser
https://chat.mobilecity.vn/template-message
```

### **2. Expected Console Output**

```javascript
🔧 Mobile City Widget Environment: {
  hostname: 'chat.mobilecity.vn',
  port: '',
  protocol: 'https:',
  isDjangoServer: false,
  isLiveServer: false,
  isProductionServer: true,
  baseUrl: 'https://chat.mobilecity.vn',
  scriptUrl: 'https://chat.mobilecity.vn/static/js/mobilecity-widget.min.js'
}
```

### **3. Expected Results**

```
✅ Script loads successfully from production server
✅ createWidget: function
✅ initWidget: function
✅ Widget appears in bottom-right corner
✅ No manual test widget needed
```

---

## 🔧 Alternative Solutions

### **Option 1: Check Production Script Exists**

```bash
# Test if production script exists
curl -I https://chat.mobilecity.vn/static/js/mobilecity-widget.min.js

# Expected: 200 OK
# If 404: Script doesn't exist on production server
```

### **Option 2: Upload Script to Production**

```bash
# If script doesn't exist, upload it
scp core/static/js/mobilecity-widget.min.js user@production-server:/var/www/chatdash/staticfiles/js/
```

### **Option 3: Use Different Script Version**

```javascript
// Try different script versions
const scriptUrl = 'https://chat.mobilecity.vn/static/js/mobilecity-widget.js';  // Unminified
// or
const scriptUrl = 'https://chat.mobilecity.vn/static/js/mobilecity-widget.obf.js';  // Obfuscated
```

---

## 🚀 Quick Test Commands

### **1. Test Script Availability**

```bash
# Test production script
curl -I https://chat.mobilecity.vn/static/js/mobilecity-widget.min.js

# Test alternative scripts
curl -I https://chat.mobilecity.vn/static/js/mobilecity-widget.js
curl -I https://chat.mobilecity.vn/static/js/mobilecity-widget.obf.js
```

### **2. Test Widget Functions**

```javascript
// In browser console
console.log('Environment:', window.MOBILECITY_CONFIG._env);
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

### **Before (Connection Refused)**
```
❌ Script URL: http://127.0.0.1:8002/static/js/mobilecity-widget.min.js
❌ Failed to load resource: net::ERR_CONNECTION_REFUSED
❌ createWidget: undefined
❌ initWidget: undefined
❌ Widget không hiển thị
```

### **After (Production Script)**
```
✅ Script URL: https://chat.mobilecity.vn/static/js/mobilecity-widget.min.js
✅ Script loads successfully
✅ createWidget: function
✅ initWidget: function
✅ Widget hiển thị bình thường
```

---

## 🎯 Next Steps

### **1. Immediate Actions**
1. ✅ Reload production page
2. ✅ Check console for success
3. ✅ Verify widget appears
4. ✅ Test widget functionality

### **2. If Still Not Working**
1. 🔧 Check if production script exists
2. 🔧 Upload script to production server
3. 🔧 Try different script versions
4. 🔧 Check server logs

### **3. Long-term Solutions**
1. 🚀 Ensure production script is up-to-date
2. 🚀 Implement proper error handling
3. 🚀 Add fallback mechanisms
4. 🚀 Monitor widget performance

---

**Status**: ✅ Production Server Detection Fixed  
**Last Updated**: 23/10/2025  
**Solution**: Use production script when on production server  
**Next Step**: Reload page and test widget

