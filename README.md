# Chat Dashboard

Hệ thống Chat Dashboard tích hợp Zalo OA và Facebook Messenger với khả năng agent takeover.

## Tính năng

- ✅ Nhận tin nhắn từ Zalo OA và Facebook Messenger qua webhook
- ✅ Dashboard hiển thị danh sách conversations
- ✅ Chi tiết conversation với lịch sử tin nhắn
- ✅ Agent takeover (chuyển từ bot sang human)
- ✅ Gửi tin nhắn từ agent tới người dùng
- ✅ Polling realtime (5 giây) để cập nhật tin nhắn mới
- ✅ REST API đầy đủ với Bearer token authentication
- ✅ Responsive UI với HTML/CSS thuần

## Yêu cầu hệ thống

- Python 3.10+
- pip

## Cài đặt

### 1. Clone hoặc tải project

```bash
cd chatdash
```

### 2. Tạo virtual environment (khuyến nghị)

```bash
python -m venv venv

# Windows
venv\Scripts\activate

# Linux/Mac
source venv/bin/activate
```

### 3. Cài đặt dependencies

```bash
pip install -r requirements.txt
```

### 4. Cấu hình environment variables

Tạo file `.env` từ `.env.example`:

```bash
cp .env.example .env
```

Chỉnh sửa `.env`:

```env
DJANGO_SECRET_KEY=your-super-secret-key-here
DEBUG=True
ALLOWED_HOSTS=localhost,127.0.0.1,your-domain.com

# Facebook Page Token (lấy từ Meta Developers)
FB_PAGE_TOKEN=EAAxxxxxxxxxxxxx

# Zalo OA Token (lấy từ Zalo Developers)
ZALO_OA_TOKEN=your-zalo-token-here

# API Bearer Token (để bảo vệ webhook endpoints)
API_BEARER_TOKEN=dev-token-change-me
```

### 5. Chạy migrations

```bash
python manage.py migrate
```

### 6. Tạo superuser (admin)

```bash
python manage.py createsuperuser
```

Nhập username, email, password khi được hỏi.

### 7. Tạo API token

Tạo token để sử dụng cho webhook authentication:

```bash
python manage.py create_token "n8n"
```

Lưu lại token được tạo ra. Bạn sẽ dùng token này trong header `Authorization: Bearer <token>` khi gọi API.

### 8. Chạy development server

```bash
python manage.py runserver 0.0.0.0:8000
```

Truy cập: http://localhost:8000

## Chuyển dữ liệu từ SQLite sang PostgreSQL (production cutover)

Repo đã có script migrate đầy đủ dữ liệu:

```bash
chmod +x scripts/migrate_sqlite_to_postgres.sh
./scripts/migrate_sqlite_to_postgres.sh \
  --database-url "postgresql://chatdash:<password>@127.0.0.1:5432/chatdash"
```

Script sẽ tự động:
- backup `db.sqlite3`
- dump toàn bộ dữ liệu ra JSON fixture
- migrate schema trên PostgreSQL
- load dữ liệu sang PostgreSQL
- đối soát số bản ghi giữa SQLite và PostgreSQL cho các model chính

Artifacts được lưu tại: `backups/postgres_migration_<timestamp>/`

Sau khi migrate thành công, cập nhật `.env`:

```env
ENVIRONMENT=production
DEBUG=False
DATABASE_URL=postgresql://chatdash:<password>@127.0.0.1:5432/chatdash
ALLOWED_HOSTS=chat.mobilecity.vn,www.chat.mobilecity.vn
CSRF_TRUSTED_ORIGINS=https://chat.mobilecity.vn,https://www.chat.mobilecity.vn
CORS_ALLOWED_ORIGINS=https://chat.mobilecity.vn,https://www.chat.mobilecity.vn
SECURE_SSL_REDIRECT=True
SESSION_COOKIE_SECURE=True
CSRF_COOKIE_SECURE=True
REDIS_URL=redis://127.0.0.1:6379/0
CACHE_URL=redis://127.0.0.1:6379/1
```

Kiểm tra engine DB đang dùng:

```bash
./venv/bin/python manage.py shell -c "from django.db import connection; print(connection.vendor, connection.settings_dict['NAME'])"
```

## Cấu trúc project

```
chatdash/
├── chatdash/              # Project settings
│   ├── __init__.py
│   ├── settings.py        # Django settings
│   ├── urls.py            # Root URL routing
│   ├── wsgi.py
│   └── asgi.py
├── core/                  # Main app
│   ├── models.py          # Conversation, Message, ApiToken
│   ├── views.py           # Page views + REST API
│   ├── urls.py            # URL routing
│   ├── admin.py           # Django admin config
│   ├── integrations.py    # Facebook & Zalo integration
│   ├── utils.py           # Utility functions
│   ├── decorators.py      # Auth decorators
│   ├── tests.py           # Unit tests
│   ├── templates/         # HTML templates
│   │   └── core/
│   │       ├── base.html
│   │       ├── dashboard.html
│   │       └── conversation_detail.html
│   └── management/
│       └── commands/
│           └── create_token.py
├── manage.py
├── requirements.txt
├── .env.example
└── README.md
```

## Sử dụng

### 1. Truy cập Dashboard

Mở trình duyệt: http://localhost:8000

- Xem danh sách conversations
- Tìm kiếm theo session_id hoặc user_id
- Click vào conversation để xem chi tiết

### 2. Chi tiết Conversation

URL: http://localhost:8000/c/facebook:12345

Tính năng:
- Xem lịch sử tin nhắn (realtime polling 5s)
- Gửi tin nhắn từ agent
- Takeover (chuyển chế độ bot → human)
- Release (chuyển chế độ human → bot)

### 3. Gọi API

#### POST /api/inbound - Nhận tin nhắn từ webhook

```bash
curl -X POST http://localhost:8000/api/inbound \
  -H "Authorization: Bearer YOUR_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{
    "channel": "facebook",
    "user_id": "12345",
    "session_id": "facebook:12345",
    "message": {
      "type": "text",
      "text": "Xin chào",
      "attachments": []
    },
    "timestamp": 1731234567000,
    "raw": {}
  }'
```

Response:
```json
{
  "ok": true,
  "session_id": "facebook:12345",
  "created": true
}
```

#### POST /api/send - Gửi tin nhắn từ agent

```bash
curl -X POST http://localhost:8000/api/send \
  -H "Authorization: Bearer YOUR_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{
    "session_id": "facebook:12345",
    "text": "Xin chào, tôi có thể giúp gì cho bạn?"
  }'
```

Response:
```json
{
  "ok": true,
  "message_id": "uuid-here",
  "sent": true
}
```

#### POST /api/mode - Thay đổi chế độ conversation

```bash
curl -X POST http://localhost:8000/api/mode \
  -H "Authorization: Bearer YOUR_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{
    "session_id": "facebook:12345",
    "mode": "human"
  }'
```

Response:
```json
{
  "ok": true,
  "session_id": "facebook:12345",
  "mode": "human"
}
```

#### GET /api/conversations - Lấy danh sách conversations

```bash
curl http://localhost:8000/api/conversations?page=1 \
  -H "Authorization: Bearer YOUR_TOKEN"
```

#### GET /api/messages - Lấy tin nhắn của conversation

```bash
curl "http://localhost:8000/api/messages?session_id=facebook:12345&since=2024-01-01T00:00:00Z" \
  -H "Authorization: Bearer YOUR_TOKEN"
```

#### GET /api/conversation - Lấy metadata của conversation

```bash
curl "http://localhost:8000/api/conversation?session_id=facebook:12345" \
  -H "Authorization: Bearer YOUR_TOKEN"
```

## Tích hợp với n8n/Orchestrator

### Workflow mẫu:

1. **Inbound**: n8n nhận webhook từ Facebook/Zalo → chuẩn hóa payload → POST tới `/api/inbound`
2. **Routing**: 
   - Nếu `mode=bot`: n8n gọi Flowise/LangChain để xử lý
   - Nếu `mode=human`: Tin nhắn hiển thị trên Dashboard, đợi agent trả lời
3. **Outbound**: Agent gửi tin qua Dashboard → POST `/api/send` → Gửi tới Facebook/Zalo

## Kiểm thử (Testing)

Chạy test suite:

```bash
python manage.py test core
```

Test coverage:
- ✅ Model creation
- ✅ API inbound webhook
- ✅ API mode change
- ✅ API messages with filtering
- ✅ Authentication & authorization
- ✅ Page views
- ✅ Utility functions

## Triển khai Production

### 1. Cấu hình môi trường

```env
DEBUG=False
ALLOWED_HOSTS=your-domain.com
DJANGO_SECRET_KEY=use-a-strong-random-key
```

### 2. Collect static files

```bash
python manage.py collectstatic
```

### 3. Sử dụng production server

```bash
# Với gunicorn + uvicorn worker (khuyến nghị cho ASGI/Channels)
./venv/bin/gunicorn chatdash.asgi:application \
  --worker-class uvicorn.workers.UvicornWorker \
  --workers 4 \
  --bind 0.0.0.0:8000

# Hoặc với uWSGI
pip install uwsgi
uwsgi --http :8000 --module chatdash.wsgi
```

### 4. Nginx reverse proxy (khuyến nghị)

```nginx
server {
    listen 80;
    server_name your-domain.com;
    
    location / {
        proxy_pass http://127.0.0.1:8000;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
    }
    
    location /static/ {
        alias /path/to/chatdash/staticfiles/;
    }
}
```

## Tính năng nâng cao (TODO)

- [ ] WebSocket realtime thay cho polling (Django Channels)
- [ ] Quản lý tokens qua UI Settings
- [ ] Hỗ trợ attachments (hình ảnh, file)
- [ ] Đóng phiên conversation
- [ ] Tagging conversations
- [ ] Multi-user với Django authentication
- [ ] Analytics & reporting
- [ ] Export conversation history

## Khắc phục sự cố

### Lỗi "No module named 'dotenv'"

```bash
pip install python-dotenv
```

### Lỗi "Table doesn't exist"

```bash
python manage.py migrate
```

### Token không hoạt động

Kiểm tra:
1. Token đã được tạo chưa: `python manage.py create_token "name"`
2. Token có `is_active=True` không
3. Header đúng format: `Authorization: Bearer <token>`

### Không gửi được tin tới Facebook/Zalo

Kiểm tra:
1. `FB_PAGE_TOKEN` / `ZALO_OA_TOKEN` đã được cấu hình trong `.env`
2. Token còn hạn và có đủ permissions
3. Xem logs trong console để debug

## API Documentation

### Session ID Format

```
<channel>:<user_id>
```

Ví dụ:
- `facebook:1234567890123456`
- `zalo:8765432109876543`

### Inbound Payload Format

```json
{
  "channel": "facebook | zalo",
  "user_id": "platform-specific-id",
  "session_id": "facebook:1234567890",
  "message": {
    "type": "text | image | file | postback",
    "text": "Message text",
    "attachments": []
  },
  "timestamp": 1731234567000,
  "raw": {}
}
```

### Authentication

Tất cả REST API endpoints yêu cầu Bearer token:

```
Authorization: Bearer YOUR_API_TOKEN
```

## Liên hệ & Hỗ trợ

- GitHub Issues: [Link to your repo]
- Email: your-email@example.com

## License

MIT License - Tự do sử dụng và chỉnh sửa.

---

**Lưu ý**: Đây là MVP (Minimum Viable Product). Trong production, nên bổ sung thêm:
- Rate limiting
- Request validation chi tiết hơn
- Logging & monitoring
- Database optimization (indexes, queries)
- Security hardening
- Backup & recovery procedures

