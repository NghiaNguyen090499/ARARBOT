# Production Scale Runbook

## 1) Pre-Go-Live Hardening

- [ ] `ENVIRONMENT=production`, `DEBUG=False`
- [ ] `ALLOWED_HOSTS` và `CSRF_TRUSTED_ORIGINS` đã set đúng domain thật
- [ ] Redis bật cho `REDIS_URL`, `CACHE_URL`, `CELERY_BROKER_URL`, `CELERY_RESULT_BACKEND`
- [ ] `FLOWISE_ALLOWED_HOSTS` set allowlist domain Flowise thật
- [ ] `FLOWISE_WEBHOOK_SECRET` và API token đã rotate, không dùng giá trị mặc định
- [ ] `BOT_DOCUMENT_ALLOWED_DOMAINS` giới hạn domain tài liệu cho phép
- [ ] `python manage.py check --deploy --fail-level WARNING` pass
- [ ] `python manage.py migrate --noinput` chạy bằng release job riêng (không chạy mọi replica)
- [ ] `python manage.py collectstatic --noinput` chạy trước khi restart web pods/services

## 2) Service Topology

- Web ASGI: Gunicorn + Uvicorn worker (`chatdash.service`)
- Realtime: Channels + Redis channel layer
- Async jobs: Celery worker (`chatdash-celery.service`)
- Reverse proxy: Nginx (`deploy/nginx/chatdash.conf`)

## 3) Health / Readiness

- Liveness: `GET /healthz/`
- Readiness: `GET /readyz/`
- Readyz checks:
  - DB (`SELECT 1`)
  - Cache read/write (`READINESS_CHECK_CACHE=True`)
  - Redis ping (`READINESS_CHECK_REDIS=True`)
  - Celery broker ping tùy chọn (`READINESS_CHECK_CELERY=True`)

## 4) Recommended Runtime Env

- Web:
  - `WEB_CONCURRENCY=4-8` (tùy CPU)
  - `GUNICORN_TIMEOUT=60`
  - `GUNICORN_KEEPALIVE=5`
  - `GUNICORN_MAX_REQUESTS=2000`
  - `GUNICORN_MAX_REQUESTS_JITTER=200`
- WebSocket:
  - `WS_MAX_MESSAGE_BYTES=16384`
  - `WS_IDLE_TIMEOUT_SECONDS=120`
  - `WS_MAX_CONNECTIONS_PER_PROCESS=4000`
- Celery:
  - `CELERY_CONCURRENCY=2-8`
  - `CELERY_WORKER_PREFETCH_MULTIPLIER=1`
  - `CELERY_MAX_TASKS_PER_CHILD=1000`
  - `CELERY_TASK_ACKS_LATE=True`

## 5) Load/Scale Test Minimum

### Scenario A: Peak API traffic
- Target: `POST /api_dashboard/inbound/`, `GET /api_dashboard/messages/`
- Load profile:
  - Warm-up 5 phút
  - Step 100 -> 300 -> 600 RPS
  - Hold 10 phút mỗi step
- Pass criteria:
  - p95 latency < 300ms (read) / < 500ms (write)
  - error rate < 1%
  - DB CPU < 70%, lock wait thấp

### Scenario B: WebSocket concurrency
- Target: `/ws/dashboard/` và `/ws/conversation/<session_id>/`
- Load profile:
  - 1k -> 3k -> 5k concurrent connections
  - 20 phút soak
- Pass criteria:
  - disconnect bất thường < 0.5%
  - WS ping/pong ổn định
  - Redis memory không tăng bất thường

### Scenario C: Background job throughput
- Target task: `sync_customer_products_task`
- Load profile:
  - enqueue 10k tasks burst + steady 50/s
- Pass criteria:
  - queue lag p95 < 30s
  - task fail/retry < 2%
  - worker memory không leak theo thời gian

## 6) Rollback

- Chuẩn bị bản release N-1
- Rollback thứ tự:
  1. Scale down web N
  2. Deploy web N-1
  3. Deploy celery N-1
  4. Verify `/healthz`, `/readyz`, API smoke tests
- DB: chỉ chạy migration backward-compatible trước go-live; rollback schema theo plan riêng nếu có thay đổi phá vỡ tương thích
