# Debug Widget không hiển thị

## 🔍 Vấn đề

Widget không hiển thị có thể do:
1. **Script obfuscated bị lỗi**
2. **Script không load được**
3. **JavaScript errors**
4. **CSS không load**

## ✅ Đã thay đổi

**File**: `core/templates/core/widget-simple-demo.html`

### **Thay đổi từ obfuscated sang minified:**

```javascript
// Trước (Obfuscated - có thể bị lỗi)
const scriptUrl = isDjangoServer ? '/static/js/mobilecity-widget.obf.js' : 'https://chat.mobilecity.vn/static/js/mobilecity-widget.obf.js';

// Sau (Minified - dễ debug hơn)
const scriptUrl = isDjangoServer ? '/static/js/mobilecity-widget.min.js' : 'https://chat.mobilecity.vn/static/js/mobilecity-widget.min.js';
```

---

## 🧪 Debug Steps

### **1. Check Console Errors**

```bash
# Mở F12 → Console
# Tìm các lỗi JavaScript:
```

**Common errors:**
```
❌ Failed to load resource: net::ERR_FAILED
❌ Uncaught SyntaxError: Unexpected token
❌ Uncaught ReferenceError: function is not defined
❌ CORS policy: No 'Access-Control-Allow-Origin' header
```

### **2. Check Network Tab**

```bash
# F12 → Network tab
# Reload page
# Tìm:
```

**Expected:**
```
✅ mobilecity-widget.min.js - Status: 200 OK
✅ Size: ~50-100KB
✅ Type: application/javascript
```

**If failed:**
```
❌ mobilecity-widget.min.js - Status: 404 Not Found
❌ mobilecity-widget.min.js - Status: 403 Forbidden
❌ mobilecity-widget.min.js - Status: 500 Internal Server Error
```

### **3. Test Direct URL**

```bash
# Test script URL trực tiếp:
https://chat.mobilecity.vn/static/js/mobilecity-widget.min.js

# Expected: Download JavaScript file
# If 404: Script không tồn tại
# If 403: Permission denied
# If 500: Server error
```

### **4. Check Environment Detection**

```javascript
// Console should show:
console.log(window.MOBILECITY_CONFIG._env);

// Expected:
{
  hostname: 'chat.mobilecity.vn',
  port: '',
  protocol: 'https:',
  isDjangoServer: false,
  isLiveServer: false,
  baseUrl: 'https://chat.mobilecity.vn',
  scriptUrl: 'https://chat.mobilecity.vn/static/js/mobilecity-widget.min.js'
}
```

---

## 🔧 Alternative Solutions

### **Option 1: Use Local Script**

```javascript
// Thay đổi để dùng local script
const scriptUrl = isDjangoServer ? '/static/js/mobilecity-widget.min.js' : '/static/js/mobilecity-widget.min.js';
```

### **Option 2: Use Unminified Script**

```javascript
// Thay đổi để dùng script chưa minify
const scriptUrl = isDjangoServer ? '/static/js/mobilecity-widget.js' : 'https://chat.mobilecity.vn/static/js/mobilecity-widget.js';
```

### **Option 3: Inline Script**

```html
<!-- Thay vì load external script, inline script -->
<script>
  // Copy nội dung mobilecity-widget.min.js vào đây
  // ... widget code ...
</script>
```

---

## 🚀 Quick Fix

### **1. Test với Local Script**

```bash
# Copy mobilecity-widget.min.js lên server
scp core/static/js/mobilecity-widget.min.js user@160.191.48.144:/var/www/chatdash/staticfiles/js/

# Test local script
https://160.191.48.144:8004/static/js/mobilecity-widget.min.js
```

### **2. Test với Different Script**

```javascript
// Thử script khác
const scriptUrl = 'https://chat.mobilecity.vn/static/js/mobilecity-widget.js';  // Unminified
// hoặc
const scriptUrl = '/static/js/mobilecity-widget.min.js';  // Local
```

### **3. Manual Widget Creation**

```html
<!-- Tạo widget manual để test -->
<div id="mc-container" style="position: fixed; bottom: 20px; right: 20px; z-index: 9999;">
  <div style="background: #007bff; color: white; padding: 15px; border-radius: 10px; cursor: pointer;">
    💬 Chat
  </div>
</div>

<script>
document.getElementById('mc-container').onclick = function() {
  alert('Widget clicked! Script is working.');
};
</script>
```

---

## 📊 Debug Checklist

### **✅ Environment Detection**
- [ ] Console shows environment info
- [ ] scriptUrl is correct
- [ ] baseUrl is correct

### **✅ Script Loading**
- [ ] Network tab shows script request
- [ ] Script returns 200 OK
- [ ] Script size > 0 bytes

### **✅ JavaScript Execution**
- [ ] No console errors
- [ ] Widget functions defined
- [ ] Event listeners attached

### **✅ DOM Elements**
- [ ] Widget container created
- [ ] CSS styles applied
- [ ] Widget visible on page

---

## 🔍 Common Issues & Solutions

### **Issue 1: Script 404 Not Found**

```bash
# Solution: Check file exists
ls -la /var/www/chatdash/staticfiles/js/mobilecity-widget.min.js

# If not exists, copy from local:
scp core/static/js/mobilecity-widget.min.js user@160.191.48.144:/var/www/chatdash/staticfiles/js/
```

### **Issue 2: CORS Error**

```bash
# Solution: Check CORS headers
curl -I https://chat.mobilecity.vn/static/js/mobilecity-widget.min.js

# Should see:
# Access-Control-Allow-Origin: *
```

### **Issue 3: JavaScript Syntax Error**

```bash
# Solution: Use unminified version
const scriptUrl = 'https://chat.mobilecity.vn/static/js/mobilecity-widget.js';
```

### **Issue 4: Widget Container Not Created**

```javascript
// Solution: Check if widget functions are defined
console.log(typeof createWidget);  // Should be 'function'
console.log(typeof initWidget);    // Should be 'function'
```

---

## 🧪 Test Commands

### **1. Test Script URL**

```bash
# Test production script
curl -I https://chat.mobilecity.vn/static/js/mobilecity-widget.min.js

# Test local script
curl -I http://160.191.48.144:8004/static/js/mobilecity-widget.min.js
```

### **2. Test Widget Functions**

```javascript
// In browser console
console.log('MOBILECITY_CONFIG:', window.MOBILECITY_CONFIG);
console.log('Widget functions:', typeof createWidget, typeof initWidget);
```

### **3. Test Manual Widget**

```html
<!-- Add this to test widget manually -->
<div id="test-widget" style="position: fixed; bottom: 20px; right: 20px; background: red; color: white; padding: 10px;">
  TEST WIDGET
</div>
```

---

## 📚 Next Steps

### **1. Immediate Actions**
1. ✅ Check console for errors
2. ✅ Check network tab for script loading
3. ✅ Test direct script URL
4. ✅ Try different script versions

### **2. If Still Not Working**
1. 🔧 Use local script instead of production
2. 🔧 Use unminified script for debugging
3. 🔧 Create manual widget for testing
4. 🔧 Check server logs for errors

### **3. Long-term Solutions**
1. 🚀 Fix production script issues
2. 🚀 Implement proper error handling
3. 🚀 Add fallback mechanisms
4. 🚀 Monitor widget performance

---

**Status**: 🔧 Debugging Widget Issues  
**Last Updated**: 23/10/2025  
**Current Script**: mobilecity-widget.min.js  
**Next Step**: Check console errors and network tab

