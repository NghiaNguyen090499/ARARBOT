# Quick Start Guide

Hướng dẫn nhanh để chạy Chat Dashboard trong 5 phút.

## Bước 1: Cài đặt

```bash
cd chatdash
pip install -r requirements.txt
```

## Bước 2: Tạo file .env

```bash
# Windows
copy .env.example .env

# Linux/Mac
cp .env.example .env
```

Nội dung `.env` mặc định:
```env
DJANGO_SECRET_KEY=dev-secret-key-change-in-production-please
DEBUG=True
ALLOWED_HOSTS=localhost,127.0.0.1
FB_PAGE_TOKEN=
ZALO_OA_TOKEN=
API_BEARER_TOKEN=dev-token-change-me
```

## Bước 3: Setup database

```bash
python manage.py migrate
```

## Bước 4: Tạo admin user (tùy chọn)

```bash
python manage.py createsuperuser
```

## Bước 5: Tạo API token

```bash
python manage.py create_token "test"
```

Lưu lại token được in ra. Ví dụ: `AbCdEf123456...`

## Bước 6: Chạy server

```bash
python manage.py runserver 0.0.0.0:8000
```

## Bước 7: Test thử

### Mở Dashboard

Trình duyệt: http://localhost:8000

### Gửi tin nhắn test qua API

```bash
# Thay YOUR_TOKEN bằng token từ bước 5
curl -X POST http://localhost:8000/api/inbound \
  -H "Authorization: Bearer YOUR_TOKEN" \
  -H "Content-Type: application/json" \
  -d "{\"channel\":\"facebook\",\"user_id\":\"123\",\"session_id\":\"facebook:123\",\"message\":{\"type\":\"text\",\"text\":\"Xin chào\"},\"timestamp\":1731234567000,\"raw\":{}}"
```

**Windows PowerShell:**
```powershell
$headers = @{
    "Authorization" = "Bearer YOUR_TOKEN"
    "Content-Type" = "application/json"
}
$body = @{
    channel = "facebook"
    user_id = "123"
    session_id = "facebook:123"
    message = @{
        type = "text"
        text = "Xin chào"
    }
    timestamp = 1731234567000
    raw = @{}
} | ConvertTo-Json

Invoke-RestMethod -Uri "http://localhost:8000/api/inbound" -Method Post -Headers $headers -Body $body
```

### Xem conversation

Mở: http://localhost:8000/c/facebook:123

Bạn sẽ thấy tin nhắn "Xin chào".

### Test Takeover

1. Trên trang conversation detail, click nút **Takeover**
2. Mode sẽ chuyển từ `BOT` sang `HUMAN`
3. Nhập tin nhắn trong composer và click **Gửi**

Nếu chưa cấu hình `FB_PAGE_TOKEN`, tin nhắn sẽ in ra console: `[PRETEND] Would send FB message...`

## Bước 8: Test với token thật (Production)

### Facebook:

1. Lấy Page Access Token từ Meta Developers
2. Thêm vào `.env`:
   ```env
   FB_PAGE_TOKEN=EAAxxxxxxxxxxxx
   ```
3. Restart server
4. Gửi tin qua `/api/send` → Tin sẽ được gửi tới Facebook user thật

### Zalo:

1. Lấy OA Access Token từ Zalo Developers
2. Thêm vào `.env`:
   ```env
   ZALO_OA_TOKEN=your-token-here
   ```
3. Restart server
4. Gửi tin qua `/api/send` → Tin sẽ được gửi tới Zalo user thật

## Chạy Tests

```bash
python manage.py test core
```

Expected output:
```
Creating test database...
....................
----------------------------------------------------------------------
Ran 15 tests in 0.234s

OK
```

## Troubleshooting

### ModuleNotFoundError: No module named 'dotenv'

```bash
pip install python-dotenv
```

### django.db.utils.OperationalError: no such table

```bash
python manage.py migrate
```

### 401 Unauthorized khi gọi API

Kiểm tra:
- Header: `Authorization: Bearer YOUR_TOKEN`
- Token đã được tạo: `python manage.py create_token "name"`

## Next Steps

- Xem [README.md](README.md) để biết chi tiết API
- Tích hợp với n8n/orchestrator
- Cấu hình Facebook/Zalo webhook
- Deploy lên production server

---

✅ Done! Giờ bạn đã có Chat Dashboard hoạt động.

