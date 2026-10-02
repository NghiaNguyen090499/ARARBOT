# Integration Guide - Tích hợp Chatbot Widget với Chat Dashboard

Hướng dẫn tích hợp chatbot-widget.html với Chat Dashboard để đạt được flow hoàn chỉnh.

## Kiến trúc tổng quan

```
User ← → Chatbot Widget (Frontend)
              ↓
         Flowise API (AI)
              ↓
         n8n/Orchestrator (Middleware)
              ↓
         Chat Dashboard (Agent Takeover)
              ↓
         Facebook/Zalo API
```

## API agent đồng bộ cho Facebook (tương thích Flowise)

### Endpoint

```http
POST {FLOWISE_API_BASE}/{FLOWISE_FLOW_ID}
```

Production IRC:

```http
POST https://irc-asa.arar.vn/api/v1/prediction/facebook-agent
```

### Headers

```http
Content-Type: application/json
Accept: application/json
Authorization: Bearer {FLOWISE_API_TOKEN}
```

### Body — khách mới, chưa có hồ sơ

```json
{
  "question": "Khách hàng mới, chưa có hồ sơ\n\nNgày/giờ: 2026-07-21 20:30:00\nContent từ khách hàng: Đau vai gáy thì IRC chữa được không?",
  "overrideConfig": {
    "sessionId": "facebook:123456789012345"
  }
}
```

### Body — đã có thông tin khách

```json
{
  "question": "Tên: Nguyễn Văn A | SĐT: 0912345678\n\nNgày/giờ: 2026-07-21 20:30:00\nContent từ khách hàng: Cơ sở nào gần Cầu Giấy?",
  "overrideConfig": {
    "sessionId": "facebook:123456789012345"
  }
}
```

### Response thành công

API luôn trả về HTTP `200` với cấu trúc:

```json
{
  "text": "Nội dung bot trả lời"
}
```

### Ràng buộc bắt buộc

| Trường | Quy tắc |
|---|---|
| `question` | Chuỗi không rỗng, từ 1 đến 100.000 ký tự. Xuống dòng dùng `\n` khi biểu diễn trong JSON. |
| `overrideConfig.sessionId` | Bắt buộc có dạng `facebook:<PSID>`, dài từ 1 đến 220 ký tự. Sai định dạng trả về `422`. Cùng PSID được nối vào cùng phiên hội thoại đang mở. |
| `{flow_id}` trên URL | Phải là `facebook-agent`; giá trị khác trả về `404`. |
| `Authorization` | Thiếu hoặc sai Bearer token trả về `401`. |

### Mã lỗi

| HTTP | Ý nghĩa |
|---|---|
| `200` | Thành công — `{ "text": "..." }` |
| `401` | Thiếu hoặc sai Bearer token |
| `404` | Sai `flow_id` |
| `422` | `question` rỗng hoặc `sessionId` sai định dạng |
| `502` | Agent không trả về nội dung |
| `503` | Server chưa cấu hình token, tenant hoặc bot |

### Lưu ý tích hợp

- Engine chạy tối đa khoảng 45 giây; timeout phía ChatDash/frontend phải từ 60 giây trở lên.
- Phần thông tin khách hàng, `Ngày/giờ:` và `Content từ khách hàng:` do ChatDash ghép để làm giàu ngữ cảnh. Bot hiểu bằng LLM, không phụ thuộc một parser format cứng.
- Toàn bộ `question` được lưu nguyên văn làm tin nhắn khách trong log `/admin/`; không đưa thêm thông tin nhạy cảm không cần thiết.
- Một request đồng bộ tương ứng một câu trả lời. Server tự lưu lịch sử theo `sessionId`; client không cần gửi lại history.
- Với `FACEBOOK_BOT_TEST_ONLY=True`, ChatDash vẫn gọi API và lưu `FlowiseLog`, nhưng không tạo/hiển thị tin bot trong hội thoại và không gửi câu trả lời về Facebook.

### Kiểm tra nhanh bằng curl

```bash
curl -X POST "https://irc-asa.arar.vn/api/v1/prediction/facebook-agent" \
  -H "Authorization: Bearer {FLOWISE_API_TOKEN}" \
  -H "Content-Type: application/json" \
  -H "Accept: application/json" \
  --data '{"question":"Content từ khách hàng: Xin chào","overrideConfig":{"sessionId":"facebook:123456789012345"}}'
```

### Cấu hình ChatDash tương ứng

```env
FLOWISE_API_BASE=https://irc-asa.arar.vn/api/v1/prediction/
FLOWISE_FLOW_ID=facebook-agent
FLOWISE_API_TOKEN=replace-with-real-agent-token
FLOWISE_REQUEST_TIMEOUT=60
FLOWISE_ALLOWED_HOSTS=irc-asa.arar.vn
FLOWISE_ALLOW_PRIVATE_HOSTS=False
```

Không đặt `facebook-agent` trong cả `FLOWISE_API_BASE` và `FLOWISE_FLOW_ID`; ChatDash tự nối hai giá trị để tạo endpoint hoàn chỉnh.

## Flow hoàn chỉnh

### 1. User gửi tin qua Widget

```
User nhập tin → Widget → Flowise API → Trả lời AI
```

### 2. Nếu cần human intervention

```
Widget → POST /api/inbound (Chat Dashboard)
         ↓
Dashboard nhận tin → Agent thấy conversation
         ↓
Agent click Takeover → Mode = human
         ↓
Agent trả lời → POST /api/send
         ↓
Gửi tới Facebook/Zalo → User nhận tin
```

## Cấu hình Widget để gửi tin vào Dashboard

### Bước 1: Thêm function gửi tới Dashboard

Trong `chatbot-widget.html`, thêm sau dòng 2736 (trong function `sendMessage`):

```javascript
// Sau khi gửi tin tới Flowise, đồng thời gửi vào Dashboard
async function sendToDashboard(userMessage, sessionId) {
    const dashboardUrl = 'http://localhost:8000/api/inbound';
    const apiToken = 'YOUR_DASHBOARD_TOKEN'; // Thay bằng token thật
    
    try {
        await fetch(dashboardUrl, {
            method: 'POST',
            headers: {
                'Authorization': `Bearer ${apiToken}`,
                'Content-Type': 'application/json'
            },
            body: JSON.stringify({
                channel: 'web',
                user_id: sessionId,
                session_id: `web:${sessionId}`,
                message: {
                    type: 'text',
                    text: userMessage,
                    attachments: []
                },
                timestamp: Date.now(),
                raw: { source: 'widget' }
            })
        });
    } catch (error) {
        console.warn('Failed to send to dashboard:', error);
    }
}
```

### Bước 2: Gọi function trong sendMessage

Thêm vào function `sendMessage()` (khoảng dòng 2700):

```javascript
async function sendMessage() {
    const text = widgetInput.value.trim();
    if (!text || isTyping || apiCallInProgress) return;
    
    apiCallInProgress = true;
    
    // Add user message
    addMessage(text, 'user');
    widgetInput.value = '';
    widgetSend.disabled = true;
    
    // Show typing indicator
    showTypingIndicator();
    
    try {
        // 1) Gửi đồng thời tới Dashboard (không chờ response)
        const sessionId = currentChatId || generateSessionId();
        sendToDashboard(text, sessionId).catch(() => {}); // Ignore errors
        
        // 2) Gọi Flowise để lấy câu trả lời AI
        const response = await callFlowiseAPI(text);
        hideTypingIndicator();
        
        const formattedResponse = preprocessAPIResponse(response.text);
        await new Promise(resolve => setTimeout(resolve, 300));
        addMessage(formattedResponse, 'bot');
        
    } catch (error) {
        hideTypingIndicator();
        handleAPIError(error);
    } finally {
        apiCallInProgress = false;
        widgetSend.disabled = false;
        widgetInput.focus();
    }
}
```

## Setup Dashboard để nhận từ Widget

### 1. Tạo API token

```bash
cd chatdash
python manage.py create_token "widget"
```

Lưu lại token, ví dụ: `AbCdEf123456789...`

### 2. Cấu hình CORS (nếu cần)

Nếu widget chạy trên domain khác, thêm vào `chatdash/chatdash/settings.py`:

```python
# Sau MIDDLEWARE
INSTALLED_APPS = [
    # ...
    'corsheaders',  # Thêm dòng này
]

MIDDLEWARE = [
    'corsheaders.middleware.CorsMiddleware',  # Thêm dòng này (đầu tiên)
    'django.middleware.security.SecurityMiddleware',
    # ...
]

# Cuối file
CORS_ALLOWED_ORIGINS = [
    'http://localhost:3000',
    'http://127.0.0.1:3000',
    # Thêm domains của bạn
]
```

Cài django-cors-headers:
```bash
pip install django-cors-headers
```

### 3. Test webhook

```bash
curl -X POST http://localhost:8000/api/inbound \
  -H "Authorization: Bearer YOUR_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{
    "channel": "web",
    "user_id": "test123",
    "session_id": "web:test123",
    "message": {"type": "text", "text": "Hello from widget"},
    "timestamp": 1731234567000,
    "raw": {"source": "widget"}
  }'
```

## Demo Flow với n8n

### Workflow n8n mẫu

```
[Webhook Trigger] → [Filter by mode] → [Branch]
    ↓                                      ↓
    ↓                              mode = bot → Flowise
    ↓                                      ↓
    ↓                              mode = human → Skip (agent handles)
    ↓
[Store in Dashboard] → POST /api/inbound
```

### n8n Webhook Node

```json
{
  "nodes": [
    {
      "name": "Webhook",
      "type": "n8n-nodes-base.webhook",
      "parameters": {
        "path": "chatbot-webhook",
        "responseMode": "responseNode"
      }
    },
    {
      "name": "Check Mode",
      "type": "n8n-nodes-base.httpRequest",
      "parameters": {
        "url": "http://localhost:8000/api/conversation?session_id={{ $json.session_id }}",
        "authentication": "genericCredentialType",
        "genericAuthType": "httpHeaderAuth",
        "headerAuth": {
          "name": "Authorization",
          "value": "Bearer YOUR_TOKEN"
        }
      }
    },
    {
      "name": "If Bot Mode",
      "type": "n8n-nodes-base.if",
      "parameters": {
        "conditions": {
          "string": [
            {
              "value1": "={{ $json.conversation.mode }}",
              "value2": "bot"
            }
          ]
        }
      }
    }
  ]
}
```

## Test End-to-End

### Bước 1: Chạy Dashboard

```bash
cd chatdash
python manage.py runserver 0.0.0.0:8000
```

### Bước 2: Mở Widget

```bash
# Mở file chatbot-widget.html trong browser
# Hoặc chạy simple HTTP server
cd ..
python -m http.server 3000
```

Truy cập: http://localhost:3000/chatbot-widget.html

### Bước 3: Test flow

1. **User gửi tin qua Widget**
   - Nhập: "Tôi cần hỗ trợ"
   - Widget gửi tới Flowise → Nhận response AI
   - Đồng thời gửi vào Dashboard

2. **Agent thấy conversation trên Dashboard**
   - Mở: http://localhost:8000
   - Thấy conversation: `web:xxxx`
   - Click vào để xem chi tiết

3. **Agent Takeover**
   - Click nút "Takeover"
   - Mode chuyển từ `bot` → `human`

4. **Agent trả lời**
   - Nhập tin trong composer
   - Click "Gửi"
   - Tin được gửi qua channel (nếu có token)

### Bước 4: Verify

```bash
# Check conversation created
curl http://localhost:8000/api/conversations \
  -H "Authorization: Bearer YOUR_TOKEN"

# Check messages
curl "http://localhost:8000/api/messages?session_id=web:xxxx" \
  -H "Authorization: Bearer YOUR_TOKEN"
```

## Tích hợp với Facebook/Zalo

### Facebook Messenger

1. **Setup Webhook** (n8n hoặc server riêng):
```
Facebook → Webhook → Normalize payload → POST /api/inbound (Dashboard)
```

2. **Normalize payload**:
```javascript
// Facebook webhook payload
{
  "entry": [{
    "messaging": [{
      "sender": {"id": "1234567890"},
      "message": {"text": "Hello"}
    }]
  }]
}

// Chuyển thành Dashboard format
{
  "channel": "facebook",
  "user_id": "1234567890",
  "session_id": "facebook:1234567890",
  "message": {
    "type": "text",
    "text": "Hello",
    "attachments": []
  },
  "timestamp": Date.now(),
  "raw": {/* original payload */}
}
```

3. **Cấu hình FB token trong Dashboard**:
```env
FB_PAGE_TOKEN=EAAxxxxxxxxxx
```

### Zalo OA

Tương tự Facebook, nhưng dùng:
```env
ZALO_OA_TOKEN=your-zalo-token
```

## Best Practices

### 1. Error Handling

```javascript
async function sendToDashboard(message, sessionId) {
    try {
        const response = await fetch(dashboardUrl, {
            method: 'POST',
            headers: {
                'Authorization': `Bearer ${apiToken}`,
                'Content-Type': 'application/json'
            },
            body: JSON.stringify({...})
        });
        
        if (!response.ok) {
            console.warn('Dashboard API error:', response.status);
            // Retry logic here
        }
    } catch (error) {
        console.error('Failed to send to dashboard:', error);
        // Log to monitoring service
    }
}
```

### 2. Session Management

```javascript
// Generate consistent session ID
function getOrCreateSessionId() {
    let sessionId = localStorage.getItem('widget_session_id');
    if (!sessionId) {
        sessionId = 'web_' + Date.now() + '_' + Math.random().toString(36).substr(2, 9);
        localStorage.setItem('widget_session_id', sessionId);
    }
    return sessionId;
}
```

### 3. Rate Limiting

```javascript
// Debounce sending to dashboard
const sendToDashboardDebounced = debounce(sendToDashboard, 1000);
```

### 4. Monitoring

```javascript
// Track metrics
analytics.track('message_sent_to_dashboard', {
    session_id: sessionId,
    timestamp: Date.now(),
    success: true
});
```

## Troubleshooting

### Widget không gửi được vào Dashboard

1. **Check CORS**:
   - Mở DevTools Console
   - Xem có lỗi CORS không
   - Fix: Thêm domain vào `CORS_ALLOWED_ORIGINS`

2. **Check token**:
   - Token đúng chưa?
   - Token còn active không?
   - Check: `python manage.py shell` → `ApiToken.objects.all()`

3. **Check network**:
   - Dashboard có đang chạy không?
   - Port 8000 có bị block không?
   - Test: `curl http://localhost:8000/api/conversations`

### Agent không thấy tin nhắn

1. **Check conversation created**:
```bash
curl http://localhost:8000/api/conversations -H "Authorization: Bearer TOKEN"
```

2. **Check messages**:
```bash
curl "http://localhost:8000/api/messages?session_id=web:xxx" -H "Authorization: Bearer TOKEN"
```

3. **Check database**:
```bash
python manage.py shell
>>> from core.models import Conversation, Message
>>> Conversation.objects.all()
>>> Message.objects.filter(session_id='web:xxx')
```

## Demo Script

Xem file `demo_integration.html` để test flow hoàn chỉnh.

---

Tham khảo thêm:
- [README.md](README.md) - Hướng dẫn tổng quan
- [API_EXAMPLES.md](API_EXAMPLES.md) - Ví dụ API calls
- [QUICKSTART.md](QUICKSTART.md) - Quick start guide


