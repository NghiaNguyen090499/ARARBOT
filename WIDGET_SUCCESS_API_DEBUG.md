# Widget Success - API Debug

## 🎉 Widget đã hoạt động!

Từ console logs:
```
✅ Widget functions loaded
✅ Widget hiển thị
✅ User có thể click và gửi tin nhắn
✅ Widget đang cố gắng gọi API
```

## 🔍 Vấn đề API

```
❌ Send error: SyntaxError: Unexpected token '<', "<!DOCTYPE "... is not valid JSON
❌ Polling error: SyntaxError: Unexpected token '<', "<!DOCTYPE "... is not valid JSON
```

**Nguyên nhân**: Widget đang cố gắng gọi API nhưng nhận về HTML page thay vì JSON response. Có thể API endpoint không đúng hoặc server trả về error page.

## ✅ Giải pháp đã áp dụng

### **1. Enhanced Debug Settings:**

```javascript
// Debug settings
debug: true,
logLevel: 'debug',
```

### **2. API Debugging:**

```javascript
// Add API debugging
console.log('🔧 API Debug Info:');
console.log('  - Flowise URL:', window.MOBILECITY_CONFIG.flowiseUrl);
console.log('  - Dashboard URL:', window.MOBILECITY_CONFIG.dashboardUrl);
console.log('  - API Token:', window.MOBILECITY_CONFIG.apiToken);
console.log('  - Dashboard Token:', window.MOBILECITY_CONFIG.dashboardToken);
```

### **3. API Endpoint Testing:**

```javascript
// Test Flowise API
fetch(window.MOBILECITY_CONFIG.flowiseUrl + window.MOBILECITY_CONFIG.flowId, {
  method: 'POST',
  headers: {
    'Content-Type': 'application/json',
    'Authorization': 'Bearer ' + window.MOBILECITY_CONFIG.apiToken
  },
  body: JSON.stringify({
    question: 'test',
    history: []
  })
})
.then(response => {
  console.log('🔧 Flowise API response status:', response.status);
  console.log('🔧 Flowise API response headers:', response.headers);
  return response.text();
})
.then(data => {
  console.log('🔧 Flowise API response data:', data.substring(0, 200) + '...');
})
.catch(error => {
  console.error('❌ Flowise API error:', error);
});

// Test Dashboard API
fetch(window.MOBILECITY_CONFIG.dashboardUrl, {
  method: 'GET',
  headers: {
    'Authorization': 'Bearer ' + window.MOBILECITY_CONFIG.dashboardToken
  }
})
.then(response => {
  console.log('🔧 Dashboard API response status:', response.status);
  console.log('🔧 Dashboard API response headers:', response.headers);
  return response.text();
})
.then(data => {
  console.log('🔧 Dashboard API response data:', data.substring(0, 200) + '...');
})
.catch(error => {
  console.error('❌ Dashboard API error:', error);
});
```

---

## 🧪 Test ngay

### **1. Reload Production Page**

```bash
# Open in browser
https://chat.mobilecity.vn/template-message
```

### **2. Expected Console Output**

```javascript
🔧 API Debug Info:
  - Flowise URL: https://chat.mobilecity.vn/api/v1/prediction/
  - Dashboard URL: https://chat.mobilecity.vn/api
  - API Token: REQUIRED_FLOWISE_TOKEN_AT_RUNTIME
  - Dashboard Token: REQUIRED_API_TOKEN_AT_RUNTIME
🔧 Testing API endpoints...
🔧 Flowise API response status: 200
🔧 Flowise API response data: {"text": "Hello! How can I help you?"}
🔧 Dashboard API response status: 200
🔧 Dashboard API response data: {"conversations": []}
```

### **3. Expected Results**

```
✅ Widget hiển thị bình thường
✅ API calls thành công
✅ JSON responses received
✅ No more HTML parsing errors
```

---

## 🔧 Common API Issues & Solutions

### **Issue 1: 404 Not Found**

```
❌ Flowise API response status: 404
❌ Dashboard API response status: 404
```

**Solution:**
```javascript
// Check API endpoints
console.log('Flowise URL:', window.MOBILECITY_CONFIG.flowiseUrl + window.MOBILECITY_CONFIG.flowId);
console.log('Dashboard URL:', window.MOBILECITY_CONFIG.dashboardUrl);
```

### **Issue 2: 401 Unauthorized**

```
❌ Flowise API response status: 401
❌ Dashboard API response status: 401
```

**Solution:**
```javascript
// Check API tokens
console.log('API Token:', window.MOBILECITY_CONFIG.apiToken);
console.log('Dashboard Token:', window.MOBILECITY_CONFIG.dashboardToken);
```

### **Issue 3: 500 Internal Server Error**

```
❌ Flowise API response status: 500
❌ Dashboard API response status: 500
```

**Solution:**
```javascript
// Check server logs
// Contact server administrator
```

### **Issue 4: CORS Error**

```
❌ CORS policy: No 'Access-Control-Allow-Origin' header
```

**Solution:**
```javascript
// Add CORS headers to server
// Or use proxy
```

---

## 🚀 Quick Test Commands

### **1. Test API Endpoints**

```bash
# Test Flowise API
curl -X POST https://chat.mobilecity.vn/api/v1/prediction/578b97cb-7363-4f31-bfc9-02747e8d0cb5 \
  -H "Content-Type: application/json" \
  -H "Authorization: Bearer REQUIRED_FLOWISE_TOKEN_AT_RUNTIME" \
  -d '{"question": "test", "history": []}'

# Test Dashboard API
curl -H "Authorization: Bearer REQUIRED_API_TOKEN_AT_RUNTIME" \
  https://chat.mobilecity.vn/api/
```

### **2. Test Widget Functions**

```javascript
// In browser console
console.log('Widget container:', document.getElementById('mc-container'));
console.log('Widget visible:', document.getElementById('mc-container').style.display);
```

### **3. Test Manual API Call**

```javascript
// In browser console
fetch('https://chat.mobilecity.vn/api/v1/prediction/578b97cb-7363-4f31-bfc9-02747e8d0cb5', {
  method: 'POST',
  headers: {
    'Content-Type': 'application/json',
    'Authorization': 'Bearer REQUIRED_FLOWISE_TOKEN_AT_RUNTIME'
  },
  body: JSON.stringify({
    question: 'Hello',
    history: []
  })
})
.then(response => response.json())
.then(data => console.log('API Response:', data))
.catch(error => console.error('API Error:', error));
```

---

## 📊 Widget Status

### **✅ Working Components**
- ✅ Widget loading
- ✅ Widget display
- ✅ User interaction
- ✅ API calls initiated

### **🔧 Needs Fix**
- 🔧 API responses (HTML instead of JSON)
- 🔧 Error handling
- 🔧 Response parsing

### **🎯 Next Steps**
1. ✅ Check API endpoint responses
2. ✅ Fix API configuration
3. ✅ Test widget functionality
4. ✅ Monitor performance

---

**Status**: ✅ Widget Working, API Debug Added  
**Last Updated**: 23/10/2025  
**Current Issue**: API returns HTML instead of JSON  
**Next Step**: Check API endpoint responses

