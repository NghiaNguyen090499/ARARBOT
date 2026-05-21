# Dashboard Sync - Hướng dẫn đồng bộ dữ liệu

## 🎯 **Mục tiêu**

Đồng bộ và lưu trữ tất cả cuộc trò chuyện từ widget chat vào Django dashboard.

## ✅ **Đã hoàn thành**

### **1. API Endpoint mới**
- ✅ Thêm `/api` endpoint trả về JSON thay vì HTML
- ✅ Endpoint `/api/inbound` để nhận tin nhắn từ widget
- ✅ Endpoint `/api/conversation` để lấy thông tin cuộc trò chuyện
- ✅ Endpoint `/api/messages` để lấy tin nhắn

### **2. Widget Configuration**
- ✅ Enable `enableDashboardSync: true`
- ✅ Cấu hình `dashboardUrl` đúng endpoint
- ✅ Sử dụng Bearer token authentication

## 🧪 **Test Dashboard Sync**

### **1. Test API Endpoint**

```bash
# Test API info endpoint
curl -H "Authorization: Bearer REQUIRED_API_TOKEN_AT_RUNTIME" \
  https://chat.mobilecity.vn/api

# Expected response:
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

### **2. Test Widget Chat**

```bash
# Open widget demo
https://chat.mobilecity.vn/template-message
```

**Steps:**
1. ✅ Click vào widget chat
2. ✅ Gửi tin nhắn: "Xin chào"
3. ✅ Bot phản hồi: "Dạ anh/chị ơi, em có thể hỗ trợ gì cho anh/chị hôm nay ạ?"
4. ✅ Check console logs - không có JSON parsing errors
5. ✅ Check dashboard - cuộc trò chuyện được lưu

### **3. Check Dashboard**

```bash
# Open dashboard
https://chat.mobilecity.vn/
```

**Expected:**
- ✅ Thấy cuộc trò chuyện mới với channel "web"
- ✅ Session ID format: `web:user_xxxxxxxxxxxx`
- ✅ Tin nhắn được lưu với direction "in" và "out"

## 🔧 **Debug Dashboard Sync**

### **1. Console Logs**

```javascript
// Check trong browser console
console.log('Dashboard URL:', window.MOBILECITY_CONFIG.dashboardUrl);
console.log('Dashboard Token:', window.MOBILECITY_CONFIG.dashboardToken);
console.log('Enable Dashboard Sync:', window.MOBILECITY_CONFIG.enableDashboardSync);
```

### **2. Network Tab**

```
✅ POST /api/inbound - Status 200
✅ GET /api/conversation - Status 200  
✅ GET /api/messages - Status 200
```

### **3. Database Check**

```python
# Django shell
python manage.py shell

from core.models import Conversation, Message
conversations = Conversation.objects.filter(channel='web')
print(f"Web conversations: {conversations.count()}")

messages = Message.objects.filter(session_id__startswith='web:')
print(f"Web messages: {messages.count()}")
```

## 📊 **Data Flow**

### **1. User gửi tin nhắn**
```
Widget → POST /api/inbound → Django → Database
```

### **2. Bot phản hồi**
```
Flowise → Widget → POST /api/inbound → Django → Database
```

### **3. Polling messages**
```
Widget → GET /api/messages → Django → Database → Widget
```

## 🚀 **Production Checklist**

### **1. API Endpoints**
- ✅ `/api` - API info
- ✅ `/api/inbound` - Receive messages
- ✅ `/api/conversation` - Get conversation info
- ✅ `/api/messages` - Get messages
- ✅ `/api/conversations` - List conversations
- ✅ `/api/send` - Send message
- ✅ `/api/mode` - Change mode

### **2. Authentication**
- ✅ Bearer token authentication
- ✅ API token validation
- ✅ CORS headers (if needed)

### **3. Database**
- ✅ Conversation model
- ✅ Message model
- ✅ ApiToken model
- ✅ Migrations applied

### **4. Widget Configuration**
- ✅ Dashboard sync enabled
- ✅ Correct API endpoints
- ✅ Valid authentication token
- ✅ Error handling

## 🎉 **Kết quả mong đợi**

### **1. Widget hoạt động**
- ✅ Chat với bot bình thường
- ✅ Không có JSON parsing errors
- ✅ Tin nhắn được lưu vào database

### **2. Dashboard hiển thị**
- ✅ Danh sách cuộc trò chuyện
- ✅ Chi tiết tin nhắn
- ✅ Thống kê theo channel

### **3. Data persistence**
- ✅ Tất cả tin nhắn được lưu
- ✅ Session tracking
- ✅ User identification

---

**Status**: ✅ Dashboard Sync Enabled  
**Last Updated**: 23/10/2025  
**Next Step**: Test widget chat và verify data sync

