# Widget không hiển thị - No Console Errors

## 🔍 Vấn đề

- ✅ Console không có lỗi
- ✅ Script có thể đã load thành công
- ❌ Widget không hiển thị

## 🧪 Debug Steps

### **1. Check Widget Container**

```javascript
// In browser console
console.log('Widget container:', document.getElementById('mc-container'));
console.log('All elements with mc- prefix:', document.querySelectorAll('[id^="mc-"]'));
```

**Expected:**
```
✅ Widget container: <div id="mc-container">...</div>
✅ Elements found: NodeList with widget elements
```

**If null:**
```
❌ Widget container: null
❌ Elements found: NodeList(0)
```

### **2. Check Widget Functions**

```javascript
// In browser console
console.log('createWidget function:', typeof createWidget);
console.log('initWidget function:', typeof initWidget);
console.log('MOBILECITY_CONFIG:', window.MOBILECITY_CONFIG);
```

**Expected:**
```
✅ createWidget function: function
✅ initWidget function: function
✅ MOBILECITY_CONFIG: {object with config}
```

**If undefined:**
```
❌ createWidget function: undefined
❌ initWidget function: undefined
```

### **3. Check CSS Visibility**

```javascript
// In browser console
const widget = document.getElementById('mc-container');
if (widget) {
  console.log('Widget display:', window.getComputedStyle(widget).display);
  console.log('Widget visibility:', window.getComputedStyle(widget).visibility);
  console.log('Widget opacity:', window.getComputedStyle(widget).opacity);
  console.log('Widget z-index:', window.getComputedStyle(widget).zIndex);
}
```

**Expected:**
```
✅ Widget display: block
✅ Widget visibility: visible
✅ Widget opacity: 1
✅ Widget z-index: 9999
```

**If hidden:**
```
❌ Widget display: none
❌ Widget visibility: hidden
❌ Widget opacity: 0
```

### **4. Check Script Loading**

```javascript
// In browser console
console.log('Script loaded:', document.querySelector('script[src*="mobilecity-widget"]'));
console.log('Script src:', document.querySelector('script[src*="mobilecity-widget"]')?.src);
```

**Expected:**
```
✅ Script loaded: <script src="...">
✅ Script src: https://chat.mobilecity.vn/static/js/mobilecity-widget.min.js
```

### **5. Check Environment Detection**

```javascript
// In browser console
console.log('Environment:', window.MOBILECITY_CONFIG?._env);
```

**Expected:**
```
✅ Environment: {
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

## 🔧 Manual Widget Test

### **Test 1: Create Manual Widget**

```javascript
// In browser console
const manualWidget = document.createElement('div');
manualWidget.id = 'manual-widget';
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
  box-shadow: 0 4px 12px rgba(0,0,0,0.3);
`;
manualWidget.innerHTML = '💬 Manual Widget';
manualWidget.onclick = () => alert('Manual widget clicked!');
document.body.appendChild(manualWidget);
```

**Expected:**
```
✅ Manual widget appears in bottom-right corner
✅ Click shows alert
```

### **Test 2: Check Widget Initialization**

```javascript
// In browser console
if (typeof initWidget === 'function') {
  console.log('Calling initWidget...');
  initWidget();
} else {
  console.log('initWidget function not found');
}
```

**Expected:**
```
✅ Widget appears after calling initWidget
```

### **Test 3: Check Widget Creation**

```javascript
// In browser console
if (typeof createWidget === 'function') {
  console.log('Calling createWidget...');
  createWidget();
} else {
  console.log('createWidget function not found');
}
```

**Expected:**
```
✅ Widget appears after calling createWidget
```

---

## 🚀 Quick Fixes

### **Fix 1: Force Widget Creation**

```javascript
// In browser console
if (window.MOBILECITY_CONFIG) {
  // Force create widget
  const widget = document.createElement('div');
  widget.id = 'mc-container';
  widget.style.cssText = `
    position: fixed;
    bottom: 20px;
    right: 20px;
    z-index: 9999;
  `;
  widget.innerHTML = `
    <div style="background: #007bff; color: white; padding: 15px; border-radius: 10px; cursor: pointer; box-shadow: 0 4px 12px rgba(0,0,0,0.3);">
      💬 Chat
    </div>
  `;
  document.body.appendChild(widget);
  console.log('Widget created manually');
}
```

### **Fix 2: Check Script Content**

```javascript
// In browser console
const script = document.querySelector('script[src*="mobilecity-widget"]');
if (script) {
  console.log('Script src:', script.src);
  // Try to load script content
  fetch(script.src)
    .then(response => response.text())
    .then(content => {
      console.log('Script content length:', content.length);
      console.log('Script contains createWidget:', content.includes('createWidget'));
      console.log('Script contains initWidget:', content.includes('initWidget'));
    })
    .catch(error => console.error('Error loading script:', error));
}
```

### **Fix 3: Reload Script**

```javascript
// In browser console
const script = document.querySelector('script[src*="mobilecity-widget"]');
if (script) {
  const newScript = document.createElement('script');
  newScript.src = script.src;
  newScript.async = true;
  document.head.appendChild(newScript);
  console.log('Script reloaded');
}
```

---

## 📊 Debug Checklist

### **✅ Script Loading**
- [ ] Script element exists in DOM
- [ ] Script src is correct
- [ ] Script loads without errors

### **✅ Widget Functions**
- [ ] createWidget function defined
- [ ] initWidget function defined
- [ ] MOBILECITY_CONFIG object exists

### **✅ Widget Container**
- [ ] mc-container element exists
- [ ] Widget is visible (display: block)
- [ ] Widget has correct z-index
- [ ] Widget is not hidden by CSS

### **✅ Environment**
- [ ] Environment detection works
- [ ] Script URL is correct
- [ ] Base URL is correct

---

## 🎯 Next Steps

### **1. Immediate Actions**
1. ✅ Check widget container exists
2. ✅ Check widget functions defined
3. ✅ Check CSS visibility
4. ✅ Create manual widget test

### **2. If Widget Functions Not Found**
1. 🔧 Check script content
2. 🔧 Reload script
3. 🔧 Use different script version
4. 🔧 Check server logs

### **3. If Widget Container Not Visible**
1. 🔧 Check CSS styles
2. 🔧 Force widget creation
3. 🔧 Check z-index conflicts
4. 🔧 Check viewport size

---

**Status**: 🔧 Debugging Widget Visibility  
**Last Updated**: 23/10/2025  
**Current Issue**: Widget không hiển thị, không có console errors  
**Next Step**: Check widget container and functions

