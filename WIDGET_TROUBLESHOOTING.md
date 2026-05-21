# Widget không hiển thị - Troubleshooting

## 🔍 Vấn đề hiện tại

Từ web search results, tôi thấy:
- ✅ Trang `https://chat.mobilecity.vn/template-message` load thành công
- ✅ HTML content hiển thị đầy đủ
- ❌ **Widget chat không hiển thị** (không có nút chat ở góc dưới phải)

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
# Tìm: mobilecity-widget.min.js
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

### **3. Test Script URL**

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
// In browser console
console.log(window.MOBILECITY_CONFIG);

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

## 🔧 Possible Issues & Solutions

### **Issue 1: Script không tồn tại**

```bash
# Check if script exists
curl -I https://chat.mobilecity.vn/static/js/mobilecity-widget.min.js

# If 404, script không tồn tại
# Solution: Upload script lên server
```

### **Issue 2: Script load nhưng không execute**

```javascript
// Check if widget functions are defined
console.log(typeof createWidget);  // Should be 'function'
console.log(typeof initWidget);    // Should be 'function'

// If undefined, script có lỗi syntax
```

### **Issue 3: Widget container không được tạo**

```javascript
// Check if widget container exists
console.log(document.getElementById('mc-container'));

// If null, widget không được tạo
```

### **Issue 4: CSS không load**

```css
/* Widget có thể bị ẩn do CSS */
#mc-container {
  display: none !important;  /* Check if this exists */
}
```

---

## 🚀 Quick Fixes

### **Fix 1: Use Local Script**

```javascript
// Thay đổi script URL để dùng local
const scriptUrl = '/static/js/mobilecity-widget.min.js';
```

### **Fix 2: Use Unminified Script**

```javascript
// Thay đổi để dùng script chưa minify
const scriptUrl = 'https://chat.mobilecity.vn/static/js/mobilecity-widget.js';
```

### **Fix 3: Manual Widget Creation**

```html
<!-- Thêm vào cuối body để test -->
<div id="mc-container" style="position: fixed; bottom: 20px; right: 20px; z-index: 9999;">
  <div style="background: #007bff; color: white; padding: 15px; border-radius: 10px; cursor: pointer; box-shadow: 0 4px 12px rgba(0,0,0,0.3);">
    💬 Chat
  </div>
</div>

<script>
document.getElementById('mc-container').onclick = function() {
  alert('Widget clicked! JavaScript is working.');
};
</script>
```

### **Fix 4: Check Script Content**

```bash
# Download script để check content
curl https://chat.mobilecity.vn/static/js/mobilecity-widget.min.js > widget.js

# Check if file is valid JavaScript
node -c widget.js
```

---

## 🧪 Test Commands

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
console.log('MOBILECITY_CONFIG:', window.MOBILECITY_CONFIG);
console.log('Script URL:', window.MOBILECITY_CONFIG._env.scriptUrl);
console.log('Widget functions:', typeof createWidget, typeof initWidget);
```

### **3. Test Manual Widget**

```html
<!-- Add this to test widget manually -->
<div id="test-widget" style="position: fixed; bottom: 20px; right: 20px; background: red; color: white; padding: 10px; z-index: 9999;">
  💬 TEST WIDGET
</div>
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
# Solution: Check file exists on server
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

## 🎯 Next Steps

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

**Status**: 🔧 Debugging Widget Not Displaying  
**Last Updated**: 23/10/2025  
**Current Issue**: Widget không hiển thị trên https://chat.mobilecity.vn/template-message  
**Next Step**: Check console errors and network tab

