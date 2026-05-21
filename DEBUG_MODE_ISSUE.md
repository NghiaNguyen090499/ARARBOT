# 🐛 Debug Guide: Mode Checking Issue

## Vấn đề
Bot vẫn trả lời ngay cả khi agent đã takeover (chuyển sang chế độ human).

## Nguyên nhân có thể
1. **API conversation không hoạt động** - Widget không thể lấy được mode từ dashboard
2. **Session ID không khớp** - Widget và dashboard sử dụng session ID khác nhau
3. **Error handling che giấu lỗi** - Lỗi bị ẩn, widget fallback về mode 'bot'
4. **Network/CORS issues** - API call bị block

## Cách debug

### 1. Mở Browser Console
- Mở trang có widget chat
- Nhấn F12 → Console tab
- Gửi tin nhắn và xem logs

### 2. Kiểm tra logs quan trọng
Tìm các log này trong console:
```
🔍 Checking conversation mode for session: web:user_123456789
🌐 Fetching conversation from: https://chat.mobilecity.vn/api_dashboard/conversation/?session_id=web%3Auser_123456789
📡 Response status: 200
📋 Conversation data received: {ok: true, conversation: {mode: "human", ...}}
✅ Conversation mode detected: human
👤 Human mode: Agent is handling, waiting for reply...
```

### 3. Sử dụng debug functions
Trong console, chạy:
```javascript
// Kiểm tra session ID
console.log('Session ID:', window.debugDashboard.getSessionId());
console.log('User ID:', window.debugDashboard.getUserId());

// Test conversation API
window.debugDashboard.testConversationAPI().then(result => {
  console.log('API Result:', result);
});

// Force refresh mode
window.debugDashboard.refreshMode().then(mode => {
  console.log('Current mode:', mode);
});
```

### 4. Chạy debug script
```bash
python debug_mode_issue.py
```

## Các trường hợp lỗi thường gặp

### Case 1: API trả về 404
```
❌ Failed to get conversation: 404 Not Found
```
**Giải pháp:** Session ID không tồn tại trong database

### Case 2: API trả về 401/403
```
❌ Failed to get conversation: 401 Unauthorized
```
**Giải pháp:** API token không đúng hoặc hết hạn

### Case 3: CORS Error
```
❌ Error getting conversation: TypeError: Failed to fetch
```
**Giải pháp:** CORS policy block API call

### Case 4: Session ID không khớp
```
📱 Dashboard Session: web:user_123456789
```
Nhưng trong dashboard hiển thị session khác
**Giải pháp:** Kiểm tra session ID generation logic

## Cách sửa

### 1. Kiểm tra session ID
- Mở dashboard → conversation detail
- So sánh session ID với widget console
- Đảm bảo format giống nhau

### 2. Test API trực tiếp
```bash
curl -H "Authorization: Bearer REQUIRED_API_TOKEN_AT_RUNTIME" \
     "https://chat.mobilecity.vn/api_dashboard/conversation/?session_id=web:user_123456789"
```

### 3. Kiểm tra database
```sql
SELECT session_id, mode, channel, user_id 
FROM core_conversation 
WHERE session_id LIKE 'web:%' 
ORDER BY created_at DESC 
LIMIT 10;
```

## Test cases

### Test 1: Normal flow
1. Mở widget → gửi tin nhắn
2. Bot trả lời (mode = 'bot')
3. Dashboard → takeover
4. Widget → gửi tin nhắn
5. **Expected:** Hiển thị "Nhân viên đang xem tin nhắn..."
6. **Actual:** Bot vẫn trả lời ❌

### Test 2: API test
1. Console: `window.debugDashboard.testConversationAPI()`
2. **Expected:** Trả về `{ok: true, conversation: {mode: "human"}}`
3. **Actual:** Trả về `null` hoặc error ❌

### Test 3: Session ID test
1. Console: `window.debugDashboard.getSessionId()`
2. Dashboard: Kiểm tra session ID trong URL
3. **Expected:** Giống nhau
4. **Actual:** Khác nhau ❌

## Quick fixes

### Fix 1: Force mode check
Thêm vào widget console:
```javascript
// Force check mode before sending
const checkMode = async () => {
  const mode = await window.debugDashboard.refreshMode();
  console.log('Current mode:', mode);
  return mode;
};
```

### Fix 2: Manual mode override
```javascript
// Override mode temporarily
window.forceMode = 'human'; // or 'bot'
```

### Fix 3: Disable Flowise temporarily
```javascript
// Disable bot responses
window.disableBot = true;
```

## Monitoring

### Logs để theo dõi
- `🔍 Checking conversation mode for session:`
- `📡 Response status:`
- `✅ Conversation mode detected:`
- `👤 Human mode: Agent is handling`

### Metrics
- API response time
- API success rate
- Mode detection accuracy
- User experience impact

## Next steps
1. Chạy debug script
2. Kiểm tra browser console
3. Test với session ID thực
4. Fix root cause
5. Deploy fix
6. Monitor production



