# Fix API 500 Internal Server Error

## 🔍 Vấn đề đã được sửa

**Lỗi**: 500 Internal Server Error khi gửi request đến `/api_dashboard/inbound`

**Nguyên nhân**: 
1. ✅ **Đã sửa**: Thiếu error handling trong hàm `api_inbound` trong `core/views.py`
2. ✅ **Đã sửa**: URL endpoints thiếu trailing slash `/` trong widget

## 🔧 Những thay đổi đã thực hiện

### 1. Sửa Error Handling trong `core/views.py`

**Trước:**
```python
@require_bearer_token
@require_http_methods(["POST"])
def api_inbound(request):
    try:
        data = json.loads(request.body)
    except json.JSONDecodeError:
        return JsonResponse({'ok': False, 'error': 'Invalid JSON'}, status=400)
    
    # ... code without try-catch for database operations
    Message.objects.create(...)
    return JsonResponse({'ok': True, ...})
```

**Sau:**
```python
@require_bearer_token
@require_http_methods(["POST"])
def api_inbound(request):
    try:
        data = json.loads(request.body)
    except json.JSONDecodeError:
        return JsonResponse({'ok': False, 'error': 'Invalid JSON'}, status=400)
    
    try:
        # ... all database operations wrapped in try-catch
        Message.objects.create(...)
        return JsonResponse({'ok': True, ...})
    except Exception as e:
        import traceback
        print(f"❌ Error in api_inbound: {e}")
        print(traceback.format_exc())
        return JsonResponse({
            'ok': False,
            'error': f'Internal server error: {str(e)}'
        }, status=500)
```

### 2. Sửa URL Endpoints trong Widget

**Trước:**
```javascript
const url = `${DASHBOARD_CONFIG.base}/inbound`;
const url = `${DASHBOARD_CONFIG.base}/conversation?session_id=...`;
const url = `${DASHBOARD_CONFIG.base}/messages?session_id=...`;
```

**Sau:**
```javascript
const url = `${DASHBOARD_CONFIG.base}/inbound/`;
const url = `${DASHBOARD_CONFIG.base}/conversation/?session_id=...`;
const url = `${DASHBOARD_CONFIG.base}/messages/?session_id=...`;
```

## ✅ Kết quả Test

**Test API Endpoint:**
```bash
python test_api_inbound.py
```

**Response:**
```
📡 Response Status: 200
✅ SUCCESS!
Response: {'ok': True, 'session_id': 'web:test_user_123', 'created': True}
```

## 🎯 Các Endpoint đã được sửa

1. **POST** `/api_dashboard/inbound/` - Nhận tin nhắn từ widget
2. **GET** `/api_dashboard/conversation/` - Lấy thông tin conversation
3. **GET** `/api_dashboard/messages/` - Lấy messages mới (polling)

## 🔍 Debug Information

**Request Headers:**
```
Content-Type: application/json
Authorization: Bearer REQUIRED_API_TOKEN_AT_RUNTIME
```

**Request Body:**
```json
{
  "channel": "web",
  "user_id": "user_123",
  "session_id": "web:user_123",
  "message": {
    "type": "text",
    "text": "Xin chào",
    "attachments": []
  },
  "timestamp": 1731234567000,
  "raw": {
    "source": "chat-widget"
  }
}
```

## 🚀 Trạng thái hiện tại

- ✅ API endpoint hoạt động bình thường (Status 200)
- ✅ Error handling đã được cải thiện
- ✅ URL endpoints đã được chuẩn hóa
- ✅ Widget có thể gửi tin nhắn thành công
- ✅ Dashboard có thể nhận và lưu tin nhắn

## 📝 Ghi chú

- Server không cần restart vì Django tự động reload code changes
- Tất cả API endpoints đều sử dụng trailing slash `/` để tuân thủ Django URL patterns
- Error handling giờ sẽ log chi tiết lỗi ra console để debug dễ dàng hơn


