# WebSocket Implementation Guide

## Tổng quan

Đã chuyển từ polling sang WebSocket để cải thiện hiệu suất và tránh lỗi duplicate messages. WebSocket cung cấp real-time communication ổn định hơn.

## Các file đã được cập nhật

### 1. Backend Files

#### `core/consumers.py`
- ✅ Cải thiện WebSocket consumer với ping/pong mechanism
- ✅ Thêm message deduplication
- ✅ Auto-reconnection support
- ✅ Recent messages retrieval

#### `core/views.py`
- ✅ Thêm WebSocket broadcasting utilities
- ✅ Tích hợp WebSocket vào `api_inbound` và `api_send`
- ✅ Real-time message broadcasting

#### `core/routing.py`
- ✅ WebSocket routing đã có sẵn

### 2. Frontend Files

#### `core/static/core/js/websocket-client.js`
- ✅ WebSocket client class với auto-reconnection
- ✅ Message deduplication
- ✅ Connection health monitoring
- ✅ Ping/pong mechanism

#### `core/static/core/js/websocket-integration.js`
- ✅ Integration layer để thay thế polling
- ✅ Drop-in replacement cho existing polling functions

#### `core/templates/core/websocket-demo.html`
- ✅ Demo page để test WebSocket functionality

## Cách sử dụng

### 1. Test WebSocket Demo

```bash
# Truy cập demo page
http://localhost:8000/websocket-demo/
```

### 2. Tích hợp vào existing chat

Thêm vào `chat-test-demo-product.html`:

```html
<!-- Thêm vào head -->
<script src="{% static 'core/js/websocket-client.js' %}"></script>
<script src="{% static 'core/js/websocket-integration.js' %}"></script>
```

### 3. Thay thế polling code

Thay thế các function polling:

```javascript
// Thay vì:
startDashboardPolling();
stopDashboardPolling();
dashboardGetMessages();

// Sử dụng WebSocket (tự động được thay thế bởi websocket-integration.js)
```

## WebSocket API

### Connection
```javascript
const ws = new WebSocketClient('web:demo123', {
    onMessage: (message) => console.log('New message:', message),
    onConnectionChange: (connected) => console.log('Connected:', connected),
    onError: (error) => console.error('Error:', error)
});

ws.connect();
```

### Message Types

#### Client → Server
```javascript
// Ping
ws.send({ type: 'ping' });

// Get recent messages
ws.send({ type: 'get_recent_messages', since: '2024-01-01T00:00:00Z' });

// Subscribe to updates
ws.send({ type: 'subscribe' });
```

#### Server → Client
```javascript
// Connection confirmation
{ type: 'connection', status: 'connected', session_id: 'web:demo123' }

// Pong response
{ type: 'pong', timestamp: '2024-01-01T00:00:00Z' }

// New message
{ type: 'message_update', message: { id: '123', text: 'Hello', direction: 'agent' } }

// Recent messages
{ type: 'recent_messages', messages: [...] }

// Error
{ type: 'error', error: 'Error message' }
```

## Lợi ích của WebSocket

### 1. Hiệu suất
- ✅ Không cần polling mỗi 5 giây
- ✅ Real-time communication
- ✅ Giảm bandwidth usage
- ✅ Giảm server load

### 2. Độ tin cậy
- ✅ Tránh duplicate messages
- ✅ Auto-reconnection
- ✅ Connection health monitoring
- ✅ Message deduplication

### 3. User Experience
- ✅ Instant message delivery
- ✅ Better responsiveness
- ✅ Connection status indication
- ✅ Smooth real-time updates

## Troubleshooting

### 1. WebSocket không kết nối được
```bash
# Kiểm tra Django Channels
pip install channels channels-redis

# Kiểm tra ASGI configuration
# settings.py
ASGI_APPLICATION = 'your_project.asgi.application'
```

### 2. Messages không hiển thị
- Kiểm tra session_id có đúng không
- Kiểm tra WebSocket connection status
- Kiểm tra browser console cho errors

### 3. Duplicate messages
- WebSocket client tự động deduplicate
- Kiểm tra message IDs trong database

## Testing

### 1. Manual Testing
```bash
# 1. Mở WebSocket demo
http://localhost:8000/websocket-demo/

# 2. Connect với session ID
# 3. Gửi messages từ Dashboard
# 4. Kiểm tra real-time updates
```

### 2. API Testing
```bash
# Test inbound message
curl -X POST http://localhost:8000/api/inbound/ \
  -H "Authorization: Bearer your-token" \
  -H "Content-Type: application/json" \
  -d '{
    "channel": "web",
    "user_id": "demo123",
    "session_id": "web:demo123",
    "message": {"type": "text", "text": "Hello WebSocket!"}
  }'

# Test send message
curl -X POST http://localhost:8000/api/send/ \
  -H "Authorization: Bearer your-token" \
  -H "Content-Type: application/json" \
  -d '{
    "session_id": "web:demo123",
    "text": "Hello from agent!"
  }'
```

## Migration từ Polling

### 1. Backup existing code
```bash
# Backup file hiện tại
cp core/templates/core/chat-test-demo-product.html core/templates/core/chat-test-demo-product.html.backup
```

### 2. Thêm WebSocket scripts
```html
<!-- Thêm vào cuối file, trước </body> -->
<script src="{% static 'core/js/websocket-client.js' %}"></script>
<script src="{% static 'core/js/websocket-integration.js' %}"></script>
```

### 3. Test và verify
- Mở chat widget
- Gửi messages từ Dashboard
- Kiểm tra real-time updates
- Verify không có duplicate messages

## Production Deployment

### 1. Redis Configuration
```python
# settings.py
CHANNEL_LAYERS = {
    'default': {
        'BACKEND': 'channels_redis.core.RedisChannelLayer',
        'CONFIG': {
            "hosts": [('127.0.0.1', 6379)],
        },
    },
}
```

### 2. Nginx Configuration
```nginx
location /ws/ {
    proxy_pass http://backend;
    proxy_http_version 1.1;
    proxy_set_header Upgrade $http_upgrade;
    proxy_set_header Connection "upgrade";
    proxy_set_header Host $host;
    proxy_set_header X-Real-IP $remote_addr;
    proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
    proxy_set_header X-Forwarded-Proto $scheme;
}
```

### 3. Monitoring
- Monitor WebSocket connections
- Check Redis memory usage
- Monitor message throughput
- Set up alerts for connection failures

## Kết luận

WebSocket implementation đã hoàn thành với các tính năng:
- ✅ Real-time communication
- ✅ Message deduplication
- ✅ Auto-reconnection
- ✅ Connection health monitoring
- ✅ Drop-in replacement cho polling
- ✅ Demo page để testing

Hệ thống giờ đây ổn định hơn, hiệu quả hơn và cung cấp trải nghiệm người dùng tốt hơn.