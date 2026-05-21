# 🧪 Hướng Dẫn Test WebSocket

## ✅ Server Đã Chạy!

Server Django đang chạy tại: **http://localhost:8000**

---

## 🌐 Mở File Test

Mở browser và truy cập:
```
http://localhost:8000/test-websocket.html
```

---

## 📝 Các Bước Test

### Bước 1: Nhập Session ID
- Mặc định: `test:123`
- Bạn có thể thay đổi thành bất kỳ ID nào

### Bước 2: Nhấn "Connect"
- Nút xanh "Connect"
- Trạng thái sẽ chuyển thành "🟢 Connected"

### Bước 3: Test Ping
- Nhấn nút "Ping"
- Bạn sẽ nhận được "pong" response

### Bước 4: Gửi Message
- Nhập message vào input
- Nhấn "Send Message" hoặc Enter
- Message sẽ được broadcast

### Bước 5: Disconnect
- Nhấn nút "Disconnect"
- Trạng thái sẽ chuyển thành "⚫ Disconnected"

---

## 🎯 Kết Quả Mong Đợi

### Khi Connect:
```
✅ WebSocket Connected!
```

### Khi Ping:
```
📤 Sent: {"type":"ping"}
📨 Received: {"type":"pong","timestamp":"..."}
```

### Khi Gửi Message:
```
📤 Sent: Hello World
📨 Received: {"type":"message_update","message":{...}}
```

---

## 🔍 Kiểm Tra Console

Mở DevTools (F12) → Console để xem:
- Connection logs
- Message logs
- Error logs

---

## ⚠️ Troubleshooting

### ❌ "WebSocket connection failed"

**Nguyên nhân**: Server không chạy hoặc URL sai

**Giải pháp**:
1. Kiểm tra server đang chạy: `python manage.py runserver`
2. Kiểm tra URL: `ws://localhost:8000/ws/conversation/test:123/`
3. Kiểm tra ASGI config

### ❌ "Connection refused"

**Nguyên nhân**: Server không lắng nghe

**Giải pháp**:
1. Restart server
2. Kiểm tra port 8000 không bị chiếm

### ❌ "Message không được nhận"

**Nguyên nhân**: Channel Layer không hoạt động

**Giải pháp**:
1. Kiểm tra settings.py có CHANNEL_LAYERS
2. Kiểm tra consumers.py có message_update method
3. Restart server

---

## 📊 Test Scenarios

### Scenario 1: Basic Connection
```
1. Mở test page
2. Nhấn Connect
3. Kiểm tra status = "🟢 Connected"
✅ PASS
```

### Scenario 2: Ping/Pong
```
1. Connect
2. Nhấn Ping
3. Kiểm tra nhận được pong
✅ PASS
```

### Scenario 3: Send Message
```
1. Connect
2. Nhập "Hello"
3. Nhấn Send
4. Kiểm tra message được broadcast
✅ PASS
```

### Scenario 4: Multiple Connections
```
1. Mở 2 tab browser
2. Cả 2 connect với session_id = "test:123"
3. Tab 1 gửi message
4. Tab 2 nhận được message
✅ PASS
```

### Scenario 5: Disconnect
```
1. Connect
2. Nhấn Disconnect
3. Kiểm tra status = "⚫ Disconnected"
✅ PASS
```

---

## 🚀 Nếu Tất Cả Hoạt Động

Chúc mừng! WebSocket đã hoạt động thành công! 🎉

### Tiếp Theo:
1. Tích hợp vào frontend
2. Thêm fallback SSE
3. Deploy to production

---

## 📝 Ghi Chú

- In-Memory Channel Layer chỉ hoạt động với 1 worker
- Cho production, dùng Redis Channel Layer
- WebSocket URL: `ws://localhost:8000/ws/conversation/{session_id}/`

---

## 🔗 Liên Kết Hữu Ích

- Django Channels: https://channels.readthedocs.io/
- WebSocket API: https://developer.mozilla.org/en-US/docs/Web/API/WebSocket
- Test Page: http://localhost:8000/test-websocket.html

---

**Bắt đầu test ngay! 🚀**

