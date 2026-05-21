# API Examples

Ví dụ đầy đủ về cách gọi Chat Dashboard API.

## Authentication

Tất cả API endpoints yêu cầu Bearer token trong header:

```
Authorization: Bearer YOUR_API_TOKEN
```

Tạo token:
```bash
python manage.py create_token "my-service"
```

## 1. POST /api/inbound - Nhận tin nhắn

Endpoint để webhook gửi tin nhắn từ Facebook/Zalo vào hệ thống.

### Request

```bash
curl -X POST http://localhost:8000/api/inbound \
  -H "Authorization: Bearer YOUR_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{
    "channel": "facebook",
    "user_id": "1234567890",
    "session_id": "facebook:1234567890",
    "message": {
      "type": "text",
      "text": "Tôi muốn mua điện thoại iPhone 15",
      "attachments": []
    },
    "timestamp": 1731234567000,
    "raw": {
      "entry": [{"messaging": [{}]}]
    }
  }'
```

### Response (200 OK)

```json
{
  "ok": true,
  "session_id": "facebook:1234567890",
  "created": true
}
```

### PowerShell

```powershell
$headers = @{
    "Authorization" = "Bearer YOUR_TOKEN"
    "Content-Type" = "application/json"
}

$body = @{
    channel = "facebook"
    user_id = "1234567890"
    session_id = "facebook:1234567890"
    message = @{
        type = "text"
        text = "Tôi muốn mua điện thoại iPhone 15"
        attachments = @()
    }
    timestamp = 1731234567000
    raw = @{}
} | ConvertTo-Json -Depth 10

Invoke-RestMethod -Uri "http://localhost:8000/api/inbound" `
    -Method Post -Headers $headers -Body $body
```

### Python

```python
import requests
import time

url = "http://localhost:8000/api/inbound"
headers = {
    "Authorization": "Bearer YOUR_TOKEN",
    "Content-Type": "application/json"
}
payload = {
    "channel": "facebook",
    "user_id": "1234567890",
    "session_id": "facebook:1234567890",
    "message": {
        "type": "text",
        "text": "Tôi muốn mua điện thoại iPhone 15",
        "attachments": []
    },
    "timestamp": int(time.time() * 1000),
    "raw": {}
}

response = requests.post(url, headers=headers, json=payload)
print(response.json())
```

### JavaScript (Node.js)

```javascript
const axios = require('axios');

const url = 'http://localhost:8000/api/inbound';
const headers = {
    'Authorization': 'Bearer YOUR_TOKEN',
    'Content-Type': 'application/json'
};
const data = {
    channel: 'facebook',
    user_id: '1234567890',
    session_id: 'facebook:1234567890',
    message: {
        type: 'text',
        text: 'Tôi muốn mua điện thoại iPhone 15',
        attachments: []
    },
    timestamp: Date.now(),
    raw: {}
};

axios.post(url, data, { headers })
    .then(response => console.log(response.data))
    .catch(error => console.error(error));
```

## 2. POST /api/send - Gửi tin nhắn

Agent gửi tin nhắn từ dashboard tới user.

### Request

```bash
curl -X POST http://localhost:8000/api/send \
  -H "Authorization: Bearer YOUR_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{
    "session_id": "facebook:1234567890",
    "text": "Xin chào! iPhone 15 hiện có giá 20.000.000đ. Bạn muốn đặt hàng không?"
  }'
```

### Response (200 OK)

```json
{
  "ok": true,
  "message_id": "550e8400-e29b-41d4-a716-446655440000",
  "sent": true
}
```

### Error Response (500)

```json
{
  "ok": false,
  "error": "Failed to send message to channel",
  "details": {
    "error": "Invalid OAuth token"
  }
}
```

## 3. POST /api/mode - Đổi chế độ

Chuyển conversation từ bot sang human (takeover) hoặc ngược lại.

### Request - Takeover

```bash
curl -X POST http://localhost:8000/api/mode \
  -H "Authorization: Bearer YOUR_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{
    "session_id": "facebook:1234567890",
    "mode": "human"
  }'
```

### Response (200 OK)

```json
{
  "ok": true,
  "session_id": "facebook:1234567890",
  "mode": "human"
}
```

### Request - Release

```bash
curl -X POST http://localhost:8000/api/mode \
  -H "Authorization: Bearer YOUR_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{
    "session_id": "facebook:1234567890",
    "mode": "bot"
  }'
```

## 4. GET /api/conversations - Danh sách conversations

Lấy danh sách tất cả conversations.

### Request

```bash
curl http://localhost:8000/api/conversations?page=1 \
  -H "Authorization: Bearer YOUR_TOKEN"
```

### With search

```bash
curl "http://localhost:8000/api/conversations?q=facebook&page=1" \
  -H "Authorization: Bearer YOUR_TOKEN"
```

### Response (200 OK)

```json
{
  "ok": true,
  "conversations": [
    {
      "session_id": "facebook:1234567890",
      "channel": "facebook",
      "user_id": "1234567890",
      "mode": "human",
      "assignee": "agent",
      "last_message_at": "2024-11-10T14:30:00Z",
      "created_at": "2024-11-10T10:15:00Z",
      "closed_at": null
    },
    {
      "session_id": "zalo:9876543210",
      "channel": "zalo",
      "user_id": "9876543210",
      "mode": "bot",
      "assignee": null,
      "last_message_at": "2024-11-10T14:25:00Z",
      "created_at": "2024-11-10T12:00:00Z",
      "closed_at": null
    }
  ],
  "page": 1,
  "total_pages": 5,
  "total_count": 456
}
```

## 5. GET /api/messages - Lấy tin nhắn

Lấy tất cả tin nhắn của một conversation.

### Request - All messages

```bash
curl "http://localhost:8000/api/messages?session_id=facebook:1234567890" \
  -H "Authorization: Bearer YOUR_TOKEN"
```

### Request - Only new messages (polling)

```bash
curl "http://localhost:8000/api/messages?session_id=facebook:1234567890&since=2024-11-10T14:30:00Z" \
  -H "Authorization: Bearer YOUR_TOKEN"
```

### Response (200 OK)

```json
{
  "ok": true,
  "session_id": "facebook:1234567890",
  "messages": [
    {
      "id": "123e4567-e89b-12d3-a456-426614174000",
      "direction": "in",
      "type": "text",
      "text": "Tôi muốn mua iPhone 15",
      "attachments": [],
      "ts": "2024-11-10T14:30:00Z"
    },
    {
      "id": "223e4567-e89b-12d3-a456-426614174001",
      "direction": "agent",
      "type": "text",
      "text": "Xin chào! iPhone 15 hiện có giá 20tr",
      "attachments": [],
      "ts": "2024-11-10T14:31:00Z"
    },
    {
      "id": "323e4567-e89b-12d3-a456-426614174002",
      "direction": "out",
      "type": "text",
      "text": "Xin chào! iPhone 15 hiện có giá 20tr",
      "attachments": [],
      "ts": "2024-11-10T14:31:01Z"
    }
  ]
}
```

### JavaScript Polling Example

```javascript
let lastMessageTime = null;

function pollMessages(sessionId) {
    const url = `http://localhost:8000/api/messages?session_id=${sessionId}` +
                (lastMessageTime ? `&since=${lastMessageTime}` : '');
    
    fetch(url, {
        headers: {
            'Authorization': 'Bearer YOUR_TOKEN'
        }
    })
    .then(res => res.json())
    .then(data => {
        if (data.ok && data.messages.length > 0) {
            // Append new messages to UI
            data.messages.forEach(msg => {
                appendMessage(msg);
            });
            // Update timestamp for next poll
            lastMessageTime = data.messages[data.messages.length - 1].ts;
        }
    })
    .catch(err => console.error('Polling error:', err));
}

// Poll every 5 seconds
setInterval(() => pollMessages('facebook:1234567890'), 5000);
```

## 6. GET /api/conversation - Metadata

Lấy thông tin metadata của conversation.

### Request

```bash
curl "http://localhost:8000/api/conversation?session_id=facebook:1234567890" \
  -H "Authorization: Bearer YOUR_TOKEN"
```

### Response (200 OK)

```json
{
  "ok": true,
  "conversation": {
    "session_id": "facebook:1234567890",
    "channel": "facebook",
    "user_id": "1234567890",
    "mode": "human",
    "assignee": "agent",
    "last_message_at": "2024-11-10T14:30:00Z",
    "created_at": "2024-11-10T10:15:00Z",
    "closed_at": null
  }
}
```

## Error Responses

### 401 Unauthorized

```json
{
  "ok": false,
  "error": "Missing or invalid Authorization header"
}
```

### 400 Bad Request

```json
{
  "ok": false,
  "error": "Missing required field: session_id"
}
```

### 404 Not Found

```json
{
  "ok": false,
  "error": "Conversation not found"
}
```

### 500 Internal Server Error

```json
{
  "ok": false,
  "error": "Failed to send message to channel",
  "details": {
    "error": "Connection timeout"
  }
}
```

## Complete Workflow Example

### Scenario: User gửi tin, agent takeover và trả lời

```bash
# 1. User gửi tin vào hệ thống
curl -X POST http://localhost:8000/api/inbound \
  -H "Authorization: Bearer YOUR_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{
    "channel": "facebook",
    "user_id": "123",
    "session_id": "facebook:123",
    "message": {"type": "text", "text": "Tôi cần hỗ trợ"},
    "timestamp": 1731234567000,
    "raw": {}
  }'

# 2. Agent xem conversation
curl "http://localhost:8000/api/conversation?session_id=facebook:123" \
  -H "Authorization: Bearer YOUR_TOKEN"

# 3. Agent takeover
curl -X POST http://localhost:8000/api/mode \
  -H "Authorization: Bearer YOUR_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"session_id": "facebook:123", "mode": "human"}'

# 4. Agent gửi tin
curl -X POST http://localhost:8000/api/send \
  -H "Authorization: Bearer YOUR_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"session_id": "facebook:123", "text": "Xin chào, tôi có thể giúp gì?"}'

# 5. Agent release (trả về bot)
curl -X POST http://localhost:8000/api/mode \
  -H "Authorization: Bearer YOUR_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"session_id": "facebook:123", "mode": "bot"}'
```

## Testing với Postman

### 1. Tạo Collection

1. Mở Postman
2. Tạo Collection mới: "Chat Dashboard API"
3. Add request cho mỗi endpoint

### 2. Setup Environment

Variables:
- `base_url`: http://localhost:8000
- `token`: YOUR_API_TOKEN
- `session_id`: facebook:123

### 3. Test Requests

Mỗi request dùng:
- URL: `{{base_url}}/api/inbound`
- Header: `Authorization: Bearer {{token}}`
- Body: JSON payload

## Rate Limiting (Production)

Khuyến nghị rate limit cho production:
- `/api/inbound`: 100 requests/minute per IP
- `/api/send`: 30 requests/minute per token
- `/api/conversations`: 60 requests/minute per token
- `/api/messages`: 120 requests/minute per token

Implement với Nginx hoặc Django middleware.

---

Tham khảo thêm trong [README.md](README.md) và [QUICKSTART.md](QUICKSTART.md).

