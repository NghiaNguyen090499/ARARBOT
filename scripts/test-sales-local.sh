#!/usr/bin/env bash
#
# Chạy kiểm thử tại local, không cần cài Python/Django trên host: dùng image
# ararbot-web sẵn có, mount source read-only, sqlite in-memory.
#
#   ./scripts/test-sales-local.sh              # check + test Sales (nhanh, ~40s)
#   ./scripts/test-sales-local.sh full         # + toàn bộ core (~4 phút)
#   ./scripts/test-sales-local.sh deploy       # mô phỏng job production của CI
#   ./scripts/test-sales-local.sh errors       # render 6 trang lỗi với context rỗng
#
# LƯU Ý: settings.py gọi load_dotenv(), nên .env dev bị đọc cho mọi biến không
# truyền tường minh. Đó là lý do các lệnh dưới đây truyền đủ biến (N-05).

set -euo pipefail
REPO="${REPO:-/home/nghia/ararbot-inspect}"
IMAGE="${IMAGE:-ararbot-web}"
MODE="${1:-quick}"

cd "$REPO"

dj() {
  docker run --rm --entrypoint python \
    -v "$REPO":/app:ro -w /app \
    -e ENVIRONMENT=development -e DEBUG=True \
    -e DATABASE_URL= -e REDIS_URL= -e CACHE_URL= \
    -e DJANGO_SECRET_KEY=test-only-not-a-real-secret-0123456789 \
    -e ALLOWED_HOSTS=localhost,127.0.0.1,testserver \
    "$IMAGE" "$@"
}

hdr() { printf '\n\033[1m== %s ==\033[0m\n' "$*"; }

case "$MODE" in
  quick)
    hdr "system check"
    dj manage.py check
    hdr "migration khớp model"
    dj manage.py makemigrations --check --dry-run
    hdr "test Sales (tenant isolation + SEO)"
    dj manage.py test core.test_sales -v 1 2>&1 \
      | grep -vE 'WARNING \[(django|core)' | tail -20
    ;;

  full)
    hdr "toàn bộ core"
    printf '  Kỳ vọng: 342 test, FAILED (failures=4, errors=1) — 5 fail CÓ SẴN:\n'
    printf '    4x OnboardingChecklistTests (test lệch core/onboarding.py)\n'
    printf '    1x ViewTests...facebook_messages_by_page (JSONField __contains cần Postgres)\n\n'
    dj manage.py test core 2>&1 | grep -E '^(FAIL|ERROR):|^Ran |^OK|^FAILED'
    ;;

  deploy)
    hdr "mô phỏng job production của CI"
    docker run --rm --entrypoint python \
      -v "$REPO":/app:ro -w /app \
      -e ENVIRONMENT=production -e DEBUG=False \
      -e DJANGO_SECRET_KEY=ci-prod-secret-key-please-change-0123456789-abcdefghijklmnopqrstuvwxyz \
      -e ALLOWED_HOSTS=ci.example.com \
      -e CSRF_TRUSTED_ORIGINS=https://ci.example.com \
      -e CORS_ALLOWED_ORIGINS=https://ci.example.com -e CORS_ALLOW_ALL_ORIGINS=False \
      -e DATABASE_URL=postgresql://ci:ci@127.0.0.1:5432/ci \
      -e REDIS_URL=redis://127.0.0.1:6379/0 -e CACHE_URL=redis://127.0.0.1:6379/1 \
      -e SECURE_SSL_REDIRECT=True -e SESSION_COOKIE_SECURE=True -e CSRF_COOKIE_SECURE=True \
      -e SECURE_HSTS_SECONDS=31536000 -e SECURE_HSTS_INCLUDE_SUBDOMAINS=True \
      -e SECURE_HSTS_PRELOAD=True -e SECURE_CONTENT_TYPE_NOSNIFF=True \
      -e SEO_CANONICAL_HOST=https://ci.example.com \
      "$IMAGE" manage.py check --deploy --fail-level WARNING
    printf '  \033[32m✓\033[0m sạch\n'
    ;;

  errors)
    hdr "render trang lỗi với context rỗng (đúng điều kiện handler 500)"
    dj -c "
import django, os
os.environ.setdefault('DJANGO_SETTINGS_MODULE','chatdash.settings')
django.setup()
from django.template.loader import render_to_string
for name in ['400.html','403.html','403_csrf.html','404.html','500.html','503.html']:
    html = render_to_string(name)
    assert '<html' in html and 'ARARBOT' in html, name
    print(f'  {name:16} OK  {len(html):5d} bytes')
print('  tất cả render được')
"
    ;;

  bandit)
    hdr "SAST (giống bước bandit trong CI)"
    docker run --rm --entrypoint sh -v "$REPO":/app:ro -w /tmp "$IMAGE" -c \
      'pip install --quiet --no-cache-dir --target /tmp/b bandit >/dev/null 2>&1 &&
       PYTHONPATH=/tmp/b /tmp/b/bin/bandit -q -r /app/chatdash /app/core \
         -x /app/core/migrations,/app/core/static,/app/core/templates -ll
       echo "exit=$?"'
    ;;

  *)
    sed -n '2,15p' "$0"; exit 1 ;;
esac
