# Fix API JSON Error - HTML Response

## 🔍 Vấn đề hiện tại

```
❌ Send error: SyntaxError: Unexpected token '<', "<!DOCTYPE "... is not valid JSON
❌ Polling error: SyntaxError: Unexpected token '<', "<!DOCTYPE "... is not valid JSON
```

**Nguyên nhân**: Widget đang cố gắng parse HTML response như JSON. API đang trả về HTML page thay vì JSON data.

## 🧪 Debug Steps

### **1. Check Console for API Debug Info**

Mở F12 → Console và tìm:
```
🔧 API Debug Info:
  - Flowise URL: https://chat.mobilecity.vn/api/v1/prediction/
  - Dashboard URL: https://chat.mobilecity.vn/api
  - API Token: REQUIRED_FLOWISE_TOKEN_AT_RUNTIME
  - Dashboard Token: REQUIRED_API_TOKEN_AT_RUNTIME
🔧 Testing API endpoints...
🔧 Flowise API response status: ???
🔧 Flowise API response data: ???
🔧 Dashboard API response status: ???
🔧 Dashboard API response data: ???
```

### **2. Check Response Status**

**Expected:**
```
✅ Flowise API response status: 200
✅ Dashboard API response status: 200
```

**If Error:**
```
❌ Flowise API response status: 404/401/500
❌ Dashboard API response status: 404/401/500
```

### **3. Check Response Data**

**Expected:**
```
✅ Flowise API response data: {"text": "Hello! How can I help you?"}
✅ Dashboard API response data: {"conversations": []}
```

**If HTML:**
```
❌ Flowise API response data: <!DOCTYPE html><html>...
❌ Dashboard API response data: <!DOCTYPE html><html>...
```

---

## 🔧 Common Issues & Solutions

### **Issue 1: API Endpoint Not Found (404)**

```
❌ Flowise API response status: 404
❌ Dashboard API response status: 404
```

**Solution:**
```javascript
// Check if API endpoints exist
console.log('Flowise URL:', 'https://chat.mobilecity.vn/api/v1/prediction/578b97cb-7363-4f31-bfc9-02747e8d0cb5');
console.log('Dashboard URL:', 'https://chat.mobilecity.vn/api');
```

### **Issue 2: Unauthorized (401)**

```
❌ Flowise API response status: 401
❌ Dashboard API response status: 401
```

**Solution:**
```javascript
// Check API tokens
console.log('API Token:', 'REQUIRED_FLOWISE_TOKEN_AT_RUNTIME');
console.log('Dashboard Token:', 'REQUIRED_API_TOKEN_AT_RUNTIME');
```

### **Issue 3: Server Error (500)**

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

## 🚀 Quick Fixes

### **Fix 1: Test API Endpoints Manually**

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

### **Fix 2: Check API Response in Browser**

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
.then(response => {
  console.log('Response status:', response.status);
  console.log('Response headers:', response.headers);
  return response.text();
})
.then(data => {
  console.log('Response data:', data);
})
.catch(error => {
  console.error('Error:', error);
});
```

### **Fix 3: Check Dashboard API**

```javascript
// In browser console
fetch('https://chat.mobilecity.vn/api/', {
  method: 'GET',
  headers: {
    'Authorization': 'Bearer REQUIRED_API_TOKEN_AT_RUNTIME'
  }
})
.then(response => {
  console.log('Dashboard response status:', response.status);
  console.log('Dashboard response headers:', response.headers);
  return response.text();
})
.then(data => {
  console.log('Dashboard response data:', data);
})
.catch(error => {
  console.error('Dashboard error:', error);
});
```

---

## 🔧 Alternative Solutions

### **Option 1: Use Local API**

```javascript
// Change API URLs to local
window.MOBILECITY_CONFIG = {
  flowiseUrl: 'http://127.0.0.1:8002/api/v1/prediction/',
  dashboardUrl: 'http://127.0.0.1:8002/api',
  // ... other config
};
```

### **Option 2: Disable API Calls**

```javascript
// Disable API calls for testing
window.MOBILECITY_CONFIG = {
  // ... other config
  enableDashboardSync: false,
  enableFlowise: false,
};
```

### **Option 3: Mock API Responses**

```javascript
// Mock API responses for testing
window.MOBILECITY_CONFIG = {
  // ... other config
  mockMode: true,
  mockResponses: {
    flowise: { text: "Hello! This is a mock response." },
    dashboard: { conversations: [] }
  }
};
```

---

## 📊 Expected Results

### **✅ Working API**
```
✅ Flowise API response status: 200
✅ Flowise API response data: {"text": "Hello! How can I help you?"}
✅ Dashboard API response status: 200
✅ Dashboard API response data: {"conversations": []}
✅ Widget works without JSON errors
```

### **❌ Broken API**
```
❌ Flowise API response status: 404/401/500
❌ Flowise API response data: <!DOCTYPE html>...
❌ Dashboard API response status: 404/401/500
❌ Dashboard API response data: <!DOCTYPE html>...
❌ Widget shows JSON parsing errors
```

---

## 🎯 Next Steps

### **1. Immediate Actions**
1. ✅ Check console for API debug info
2. ✅ Test API endpoints manually
3. ✅ Check response status and data
4. ✅ Identify specific API issue

### **2. If API Broken**
1. 🔧 Fix API endpoints
2. 🔧 Update API tokens
3. 🔧 Check server configuration
4. 🔧 Contact server administrator

### **3. If API Working**
1. 🔧 Check widget configuration
2. 🔧 Update API URLs
3. 🔧 Test widget functionality
4. 🔧 Monitor performance

---

**Status**: 🔧 API JSON Error Debugging  
**Last Updated**: 23/10/2025  
**Current Issue**: API returns HTML instead of JSON  
**Next Step**: Check console for API debug info

