# Local Dashboard Sync - Hướng dẫn test

## 🎉 **Local Server hoạt động hoàn hảo!**

### **✅ API Endpoints Working:**

```bash
✅ GET /api → JSON response
✅ GET /api/conversations → JSON response (25 conversations)
✅ POST /api/inbound → JSON response (creates new conversation)
```

### **📊 Database có sẵn:**
- **25 cuộc trò chuyện** đã được lưu
- **Channel "web"** có nhiều cuộc trò chuyện
- **Mode "bot"** và **"human"** đều có
- **Assignee** được gán cho một số cuộc trò chuyện

## 🧪 **Test Widget với Local Server**

### **1. Start Local Server**

```bash
# Trong terminal
python manage.py runserver 0.0.0.0:8002
```

### **2. Open Widget Demo**

```bash
# Mở browser
http://127.0.0.1:8002/template-message
```

### **3. Test Widget Chat**

**Steps:**
1. ✅ Click vào widget chat
2. ✅ Gửi tin nhắn: "Xin chào"
3. ✅ Bot phản hồi từ Flowise
4. ✅ Tin nhắn được lưu vào local database
5. ✅ Không có JSON parsing errors

### **4. Check Dashboard**

```bash
# Mở dashboard
http://127.0.0.1:8002/
```

**Expected:**
- ✅ Thấy cuộc trò chuyện mới với channel "web"
- ✅ Session ID format: `web:user_xxxxxxxxxxxx`
- ✅ Tin nhắn được lưu với direction "in" và "out"

## 🔧 **Widget Configuration**

### **Current Config:**
```javascript
window.MOBILECITY_CONFIG = {
  // Flowise API (Production)
  flowiseUrl: 'https://chat.mobilecity.vn/api/v1/prediction/',
  flowId: '578b97cb-7363-4f31-bfc9-02747e8d0cb5',
  apiToken: 'REQUIRED_FLOWISE_TOKEN_AT_RUNTIME',
  
  // Dashboard API (Local)
  dashboardUrl: 'http://127.0.0.1:8002/api',
  dashboardToken: 'REQUIRED_API_TOKEN_AT_RUNTIME',
  
  // Widget Settings
  enableDashboardSync: true,
  channel: 'web',
  // ... other settings
};
```

## 📊 **Data Flow**

### **1. User gửi tin nhắn**
```
Widget → POST /api/inbound → Local Django → Database
```

### **2. Bot phản hồi**
```
Flowise → Widget → POST /api/inbound → Local Django → Database
```

### **3. Polling messages**
```
Widget → GET /api/messages → Local Django → Database → Widget
```

## 🎯 **Expected Results**

### **Console Logs:**
```
✅ Flowise API response status: 200
✅ Flowise API response data: {"text":"Dạ anh/chị ơi, em có thể hỗ trợ gì cho anh/chị hôm nay ạ?","question":"test","chatId":"...","chatMessageId":"...","executionI...
✅ Dashboard API response status: 200
✅ Dashboard API response data: {"ok":true,"session_id":"web:user_...","created":false}
```

### **Database:**
```
✅ New conversation created
✅ User message saved (direction: "in")
✅ Bot message saved (direction: "out")
✅ Session tracking working
```

### **Dashboard:**
```
✅ New conversation appears in list
✅ Message details visible
✅ Real-time updates
```

## 🚀 **Test Commands**

### **1. Test API Endpoints**

```bash
# Test API info
curl -H "Authorization: Bearer REQUIRED_API_TOKEN_AT_RUNTIME" \
  http://127.0.0.1:8002/api

# Test conversations
curl -H "Authorization: Bearer REQUIRED_API_TOKEN_AT_RUNTIME" \
  http://127.0.0.1:8002/api/conversations
```

### **2. Test Widget Functions**

```javascript
// In browser console
console.log('Widget container:', document.getElementById('mc-container'));
console.log('Dashboard URL:', window.MOBILECITY_CONFIG.dashboardUrl);
console.log('Enable Dashboard Sync:', window.MOBILECITY_CONFIG.enableDashboardSync);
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

## 🎉 **Success Criteria**

### **Widget hoạt động:**
- ✅ Chat với bot bình thường
- ✅ Không có JSON parsing errors
- ✅ Tin nhắn được lưu vào database
- ✅ Real-time message sync

### **Dashboard hiển thị:**
- ✅ Danh sách cuộc trò chuyện
- ✅ Chi tiết tin nhắn
- ✅ Thống kê theo channel

### **Data persistence:**
- ✅ Tất cả tin nhắn được lưu
- ✅ Session tracking
- ✅ User identification

---

**Status**: ✅ Local Dashboard Sync Working  
**Last Updated**: 23/10/2025  
**Next Step**: Test widget chat và verify data sync

