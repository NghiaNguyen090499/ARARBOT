# Project Structure

Cấu trúc chi tiết của Chat Dashboard project.

```
chatdash/
│
├── chatdash/                      # Django project settings
│   ├── __init__.py
│   ├── settings.py               # Main settings (database, apps, middleware)
│   ├── urls.py                   # Root URL routing
│   ├── wsgi.py                   # WSGI application
│   └── asgi.py                   # ASGI application (for future WebSocket)
│
├── core/                         # Main application
│   ├── __init__.py
│   ├── apps.py                   # App configuration
│   ├── models.py                 # Database models
│   │   ├── Conversation          # Session with user
│   │   ├── Message               # Individual message
│   │   └── ApiToken              # Authentication tokens
│   │
│   ├── views.py                  # Views (pages + REST API)
│   │   ├── dashboard()           # Main dashboard page
│   │   ├── conversation_detail() # Conversation detail page
│   │   ├── api_inbound()         # POST /api/inbound
│   │   ├── api_send()            # POST /api/send
│   │   ├── api_mode()            # POST /api/mode
│   │   ├── api_conversations()   # GET /api/conversations
│   │   ├── api_messages()        # GET /api/messages
│   │   └── api_conversation()    # GET /api/conversation
│   │
│   ├── urls.py                   # URL routing for core app
│   ├── admin.py                  # Django admin configuration
│   ├── decorators.py             # Custom decorators (auth)
│   ├── utils.py                  # Utility functions
│   ├── integrations.py           # External API integrations
│   │   ├── send_facebook_message()
│   │   ├── send_zalo_message()
│   │   └── send_message_by_channel()
│   │
│   ├── websocket.py              # WebSocket scaffold (future)
│   ├── tests.py                  # Unit tests
│   │
│   ├── templates/                # HTML templates
│   │   └── core/
│   │       ├── base.html         # Base template with navbar
│   │       ├── dashboard.html    # Conversations list
│   │       └── conversation_detail.html  # Conversation detail + chat
│   │
│   ├── management/               # Management commands
│   │   └── commands/
│   │       └── create_token.py   # Create API token
│   │
│   └── migrations/               # Database migrations
│       └── __init__.py
│
├── db.sqlite3                    # SQLite database (auto-generated)
├── manage.py                     # Django management script
├── requirements.txt              # Python dependencies
├── .env.example                  # Environment variables example
├── .gitignore                    # Git ignore rules
├── README.md                     # Main documentation
├── QUICKSTART.md                 # Quick start guide
├── DEPLOYMENT.md                 # Deployment guide
├── PROJECT_STRUCTURE.md          # This file
└── test_demo.py                  # Demo test script
```

## Luồng dữ liệu (Data Flow)

### Inbound (Nhận tin từ user)

```
Facebook/Zalo User
    ↓
Facebook/Zalo Webhook
    ↓
n8n/Orchestrator (normalize payload)
    ↓
POST /api/inbound (Django)
    ↓
Create/Update Conversation
    ↓
Create Message (direction='in')
    ↓
Dashboard realtime update (polling)
```

### Outbound (Agent gửi tin)

```
Agent (Dashboard UI)
    ↓
POST /api/send
    ↓
Create Message (direction='agent')
    ↓
integrations.send_message_by_channel()
    ↓
Facebook Graph API / Zalo OA API
    ↓
User nhận tin
    ↓
Create Message (direction='out')
```

### Mode Switching

```
Agent click "Takeover"
    ↓
POST /api/mode (mode='human')
    ↓
Update Conversation.mode = 'human'
    ↓
Bot ngừng trả lời tự động
    ↓
Agent xử lý thủ công
```

## Database Schema

### Conversation

| Field | Type | Description |
|-------|------|-------------|
| id | UUID | Primary key |
| session_id | String (unique) | Format: channel:user_id |
| channel | String | facebook / zalo |
| user_id | String | Platform user ID |
| mode | String | bot / human |
| assignee | String (nullable) | Agent username |
| last_message_at | DateTime | Last message timestamp |
| created_at | DateTime | Created timestamp |
| closed_at | DateTime (nullable) | Closed timestamp |
| tags | JSON | Optional tags |

**Indexes:**
- session_id (unique)
- last_message_at (descending)
- channel + user_id

### Message

| Field | Type | Description |
|-------|------|-------------|
| id | UUID | Primary key |
| session_id | String | FK to Conversation |
| direction | String | in / out / agent |
| type | String | text / image / file / postback |
| text | Text (nullable) | Message text |
| attachments | JSON | Attachment URLs |
| raw | JSON | Raw payload from channel |
| ts | DateTime | Message timestamp |
| created_at | DateTime | Created timestamp |

**Indexes:**
- session_id + ts
- ts (descending)

### ApiToken

| Field | Type | Description |
|-------|------|-------------|
| id | UUID | Primary key |
| name | String | Token description |
| token | String (unique) | Bearer token |
| is_active | Boolean | Active status |
| created_at | DateTime | Created timestamp |
| last_used_at | DateTime (nullable) | Last used timestamp |

**Indexes:**
- token (unique)

## API Endpoints

### REST API

| Method | Endpoint | Auth | Description |
|--------|----------|------|-------------|
| POST | /api/inbound | Bearer | Receive message from webhook |
| POST | /api/send | Bearer | Send message from agent |
| POST | /api/mode | Bearer | Change conversation mode |
| GET | /api/conversations | Bearer | List conversations |
| GET | /api/messages | Bearer | Get messages for conversation |
| GET | /api/conversation | Bearer | Get conversation metadata |

### Page Views

| Method | Endpoint | Auth | Description |
|--------|----------|------|-------------|
| GET | / | None | Dashboard (conversations list) |
| GET | /c/:session_id | None | Conversation detail page |

## Authentication

### REST API
- Bearer token authentication
- Header: `Authorization: Bearer <token>`
- Create token: `python manage.py create_token "name"`

### Page Views
- No authentication required (MVP)
- Production: Add Django authentication

## Technologies

- **Backend**: Django 5.0
- **Database**: SQLite (development), PostgreSQL (production recommended)
- **Frontend**: HTML/CSS/JavaScript (vanilla)
- **Authentication**: Bearer token (REST), None (pages)
- **Realtime**: Polling 5s (upgrade to WebSocket later)
- **External APIs**: Facebook Graph API, Zalo OA API

## Configuration

### Environment Variables (.env)

```env
# Django
DJANGO_SECRET_KEY=<secret>
DEBUG=True|False
ALLOWED_HOSTS=comma,separated,hosts

# External APIs
FB_PAGE_TOKEN=<facebook>
ZALO_OA_TOKEN=<zalo>

# Authentication
API_BEARER_TOKEN=<token>

# CORS
CORS_ALLOWED_ORIGINS=*
```

## Development Workflow

1. **Setup**: Install dependencies, migrate, create token
2. **Run**: `python manage.py runserver`
3. **Test**: Send webhook via curl/Postman
4. **View**: Open dashboard in browser
5. **Interact**: Takeover, send messages
6. **Test**: Run `python manage.py test core`

## Production Deployment

1. **Server**: Ubuntu 20.04+ with Python 3.10+
2. **WSGI**: Gunicorn
3. **Reverse Proxy**: Nginx
4. **Process Manager**: Supervisor
5. **SSL**: Let's Encrypt
6. **Database**: PostgreSQL (recommended)
7. **Monitoring**: Logs + health checks

See [DEPLOYMENT.md](DEPLOYMENT.md) for details.

## Scaling Considerations

### Current (MVP)

- SQLite database
- Polling 5s for realtime
- Single server
- No caching

### Future Enhancements

- PostgreSQL + connection pooling
- WebSocket (Django Channels + Redis)
- Load balancing (multiple app servers)
- Redis caching
- CDN for static files
- Celery for background tasks
- Monitoring (Sentry, Datadog)

## Testing

### Unit Tests
```bash
python manage.py test core
```

### Integration Test
```bash
python test_demo.py YOUR_TOKEN
```

### Manual Test
1. Create conversation via API
2. Open in dashboard
3. Takeover
4. Send message
5. Check external channel

## Common Tasks

### Create API Token
```bash
python manage.py create_token "name"
```

### Run Migrations
```bash
python manage.py migrate
```

### Create Superuser
```bash
python manage.py createsuperuser
```

### Collect Static Files
```bash
python manage.py collectstatic
```

### Access Django Admin
http://localhost:8000/admin/

## Code Quality

- **Type Hints**: Not required (MVP)
- **Docstrings**: All functions documented
- **Tests**: Unit tests for models, views, API
- **Formatting**: PEP 8 compliant
- **Security**: CSRF protection, token auth

## Support

- GitHub Issues
- Email: support@example.com
- Docs: README.md, QUICKSTART.md, DEPLOYMENT.md

