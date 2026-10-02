#!/usr/bin/env bash
#
# Go-live cho các thay đổi review Sales (2026-08-31).
#
# Mặc định KHÔNG ĐỔI GÌ: mọi bước chỉ in ra việc sẽ làm. Thêm --apply để thực thi.
#
#   ./scripts/golive-sales.sh                 # xem toàn bộ kế hoạch (dry-run)
#   ./scripts/golive-sales.sh preflight       # chỉ kiểm tra, luôn read-only
#   ./scripts/golive-sales.sh backup   --apply
#   ./scripts/golive-sales.sh env      --apply
#   ./scripts/golive-sales.sh deploy   --apply
#   ./scripts/golive-sales.sh backfill --apply --company-code MOBILECITY
#   ./scripts/golive-sales.sh nginx    --apply
#   ./scripts/golive-sales.sh verify
#   ./scripts/golive-sales.sh all      --apply --company-code MOBILECITY
#
# Thứ tự bắt buộc: backup -> env -> deploy -> backfill -> nginx -> verify.
# `deploy` tự chạy migration (RUN_MIGRATIONS=1 trong docker-compose.asa.yml),
# nên backfill phải chạy SAU deploy.

set -euo pipefail

# ---------------------------------------------------------------- cấu hình ---
REPO="${REPO:-/home/nghia/ararbot-inspect}"
COMPOSE_FILE="${COMPOSE_FILE:-docker-compose.asa.yml}"
ENV_FILE="${ENV_FILE:-.env.asa}"
SERVICE="${SERVICE:-web}"
DB_SERVICE="${DB_SERVICE:-postgres}"
UPSTREAM="${UPSTREAM:-http://127.0.0.1:8001}"
PUBLIC_URL="${PUBLIC_URL:-https://asa.arar.vn}"
CANONICAL_HOST="${CANONICAL_HOST:-https://asa.arar.vn}"
NGINX_LIVE="${NGINX_LIVE:-/etc/nginx/sites-available/asa.arar.vn.conf}"
BACKUP_DIR="${BACKUP_DIR:-$REPO/deploy/asa/backups/golive-sales}"
STAMP="$(date +%Y%m%dT%H%M%SZ)"

DC=(docker compose --env-file "$ENV_FILE" -f "$COMPOSE_FILE")

APPLY=0
COMPANY_CODE=""
STEP="all"

# ------------------------------------------------------------------- output ---
c_reset=$'\033[0m'; c_dim=$'\033[2m'; c_b=$'\033[1m'
c_ok=$'\033[32m'; c_warn=$'\033[33m'; c_err=$'\033[31m'; c_info=$'\033[36m'

hdr()  { printf '\n%s== %s ==%s\n' "$c_b" "$*" "$c_reset"; }
ok()   { printf '  %s✓%s %s\n' "$c_ok" "$c_reset" "$*"; }
warn() { printf '  %s!%s %s\n' "$c_warn" "$c_reset" "$*"; }
err()  { printf '  %s✗%s %s\n' "$c_err" "$c_reset" "$*"; }
info() { printf '  %s·%s %s\n' "$c_info" "$c_reset" "$*"; }
note() { printf '    %s%s%s\n' "$c_dim" "$*" "$c_reset"; }

# Chạy lệnh, hoặc chỉ in ra nếu đang dry-run.
run() {
  if [ "$APPLY" -eq 1 ]; then
    printf '  %s$%s %s\n' "$c_dim" "$c_reset" "$*"
    "$@"
  else
    printf '  %s[dry-run]%s %s\n' "$c_warn" "$c_reset" "$*"
  fi
}

die() { err "$*"; exit 1; }

# --------------------------------------------------------------- tham số ---
for arg in "$@"; do
  case "$arg" in
    --apply) APPLY=1 ;;
    --company-code=*) COMPANY_CODE="${arg#*=}" ;;
    --company-code) ;;                       # giá trị đi ở tham số kế tiếp
    -h|--help) sed -n '2,26p' "$0"; exit 0 ;;
    preflight|backup|env|deploy|backfill|nginx|verify|all) STEP="$arg" ;;
    *)
      if [ -n "${_expect_code:-}" ]; then COMPANY_CODE="$arg"; unset _expect_code
      else die "Tham số không hiểu: $arg  (dùng --help)"; fi ;;
  esac
  [ "$arg" = "--company-code" ] && _expect_code=1 || true
done

cd "$REPO" || die "Không vào được $REPO"

[ "$APPLY" -eq 1 ] || {
  printf '\n%s DRY-RUN — không thay đổi gì. Thêm --apply để thực thi. %s\n' \
    "$c_warn$c_b" "$c_reset"
}

confirm() {
  [ "$APPLY" -eq 1 ] || return 0
  [ -t 0 ] || return 0                       # không tương tác được thì chạy luôn
  printf '  %s?%s %s [y/N] ' "$c_warn" "$c_reset" "$1"
  read -r reply
  case "$reply" in y|Y|yes|YES) return 0 ;; *) die "Người dùng huỷ." ;; esac
}

mg() { "${DC[@]}" exec -T "$SERVICE" python manage.py "$@"; }

# ============================================================== PREFLIGHT ===
step_preflight() {
  hdr "0 · Preflight (read-only)"

  command -v docker >/dev/null || die "không có docker"
  docker compose version >/dev/null 2>&1 || die "không có docker compose v2"
  ok "docker compose sẵn sàng"

  [ -f "$ENV_FILE" ] || die "thiếu $ENV_FILE"
  ok "$ENV_FILE tồn tại"

  if "${DC[@]}" ps --status running --services 2>/dev/null | grep -qx "$SERVICE"; then
    ok "service '$SERVICE' đang chạy"
  else
    warn "service '$SERVICE' KHÔNG chạy — bước deploy sẽ khởi động nó"
  fi

  # Container đang chạy dùng image CŨ, nên `showmigrations` của nó không thấy
  # migration mới trong source. So sánh file trong repo với danh sách đã áp dụng.
  info "Migration:"
  local applied newest_repo
  applied="$(mg showmigrations core 2>/dev/null | grep -E '^\s*\[X\]' | tail -1 \
             | sed 's/.*\[X\] //' || true)"
  newest_repo="$(ls -1 core/migrations/0*.py 2>/dev/null | tail -1 \
                 | xargs -r basename | sed 's/\.py$//')"
  if [ -n "$applied" ]; then
    note "đã áp dụng trong DB : $applied"
    note "mới nhất trong repo : ${newest_repo:-?}"
    if [ "$applied" = "$newest_repo" ]; then
      ok "DB đã ở migration mới nhất"
    else
      warn "DB đang sau repo — bước 'deploy' sẽ áp dụng phần còn thiếu"
      ls -1 core/migrations/0*.py | sed 's/.*\///; s/\.py$//' \
        | awk -v a="$applied" 'seen{print "      + " $0} $0==a{seen=1}'
    fi
  else
    warn "không đọc được migration state (container chưa chạy?)"
  fi

  info "Bản ghi Sales chưa có company (sẽ vô hình với user thường sau migration):"
  if out="$(mg backfill_sales_company 2>/dev/null)"; then
    printf '%s\n' "$out" | sed 's/^/    /'
  else
    note "(lệnh chưa có trong image đang chạy — sẽ có sau bước 'deploy')"
  fi

  info "Cấu hình cần có trong $ENV_FILE:"
  grep -q '^SEO_CANONICAL_HOST=' "$ENV_FILE" \
    && ok "SEO_CANONICAL_HOST đã có" \
    || warn "thiếu SEO_CANONICAL_HOST — bước 'env' sẽ thêm"
  grep -q '^SEO_DEFAULT_OG_IMAGE=..*' "$ENV_FILE" \
    && ok "SEO_DEFAULT_OG_IMAGE đã có" \
    || warn "SEO_DEFAULT_OG_IMAGE trống — link share sẽ không có ảnh (cần ảnh 1200x630)"

  info "gzip trên nginx đang chạy thật:"
  if [ -r "$NGINX_LIVE" ]; then
    grep -q 'gzip on' "$NGINX_LIVE" \
      && ok "$NGINX_LIVE đã có gzip" \
      || warn "$NGINX_LIVE CHƯA có gzip — bước 'nginx' sẽ vá"
  else
    warn "không đọc được $NGINX_LIVE (cần sudo) — bước 'nginx' sẽ dùng sudo"
  fi

  info "Backup .env chứa secret còn sót trong repo:"
  if [ -d "$REPO/.local-backups" ]; then
    if find "$REPO/.local-backups" -name '.env*' -o -name 'env*' 2>/dev/null | grep -q .; then
      warn ".local-backups/ còn backup .env — xem rồi xoá thủ công (N-01)"
      find "$REPO/.local-backups" \( -name '.env*' -o -name 'env*' \) 2>/dev/null | sed 's/^/    /'
    else
      ok ".local-backups/ không còn file .env"
    fi
  else
    ok "không có .local-backups/"
  fi
}

# ================================================================= BACKUP ===
step_backup() {
  hdr "1 · Backup database (BẮT BUỘC trước migration)"

  run mkdir -p "$BACKUP_DIR"
  local out="$BACKUP_DIR/asa-pre-sales-scope-$STAMP.sql.gz"

  local db_user db_name
  db_user="$(grep -E '^ASA_POSTGRES_USER=' "$ENV_FILE" | cut -d= -f2- || true)"
  db_name="$(grep -E '^ASA_POSTGRES_DB=' "$ENV_FILE" | cut -d= -f2- || true)"
  db_user="${db_user:-chatdash_asa}"
  db_name="${db_name:-chatdash_asa}"
  info "user=$db_user db=$db_name -> $out"

  if [ "$APPLY" -eq 1 ]; then
    printf '  %s$%s pg_dump | gzip > %s\n' "$c_dim" "$c_reset" "$out"
    "${DC[@]}" exec -T "$DB_SERVICE" \
      pg_dump -U "$db_user" -d "$db_name" --no-owner --no-privileges \
      | gzip -9 > "$out"
    [ -s "$out" ] || die "dump rỗng — DỪNG, không migrate"
    ok "backup $(du -h "$out" | cut -f1) tại $out"
    note "Khôi phục:  gunzip -c $out | docker compose --env-file $ENV_FILE -f $COMPOSE_FILE exec -T $DB_SERVICE psql -U $db_user -d $db_name"
  else
    printf '  %s[dry-run]%s pg_dump ... | gzip > %s\n' "$c_warn" "$c_reset" "$out"
  fi
}

# ==================================================================== ENV ===
step_env() {
  hdr "2 · Bổ sung biến môi trường"

  if grep -q '^SEO_CANONICAL_HOST=' "$ENV_FILE"; then
    ok "SEO_CANONICAL_HOST đã có, không sửa"
    return
  fi

  info "Sẽ thêm vào $ENV_FILE:  SEO_CANONICAL_HOST=$CANONICAL_HOST"
  note "Thiếu biến này thì canonical URL và sitemap phụ thuộc header Host."
  confirm "Ghi vào $ENV_FILE?"

  if [ "$APPLY" -eq 1 ]; then
    cp -p "$ENV_FILE" "$ENV_FILE.bak.golive-$STAMP"
    {
      printf '\n# SEO (thêm bởi scripts/golive-sales.sh %s)\n' "$STAMP"
      printf 'SEO_CANONICAL_HOST=%s\n' "$CANONICAL_HOST"
    } >> "$ENV_FILE"
    ok "đã thêm (backup: $ENV_FILE.bak.golive-$STAMP)"
    warn "backup này chứa secret — xoá sau khi xác nhận xong"
  else
    printf '  %s[dry-run]%s append SEO_CANONICAL_HOST=%s >> %s\n' \
      "$c_warn" "$c_reset" "$CANONICAL_HOST" "$ENV_FILE"
  fi
}

# ================================================================= DEPLOY ===
step_deploy() {
  hdr "3 · Build + restart (migration 0043/0044 chạy tự động)"
  note "docker-compose.asa.yml đặt RUN_MIGRATIONS=1, nên container tự migrate khi lên."

  confirm "Build lại image và restart stack ASA?"
  run "${DC[@]}" up -d --build

  if [ "$APPLY" -eq 1 ]; then
    info "chờ healthz..."
    for i in $(seq 1 30); do
      if curl -fsS "$UPSTREAM/healthz/" >/dev/null 2>&1; then
        ok "healthz OK sau ${i}s"; break
      fi
      sleep 1
      [ "$i" -eq 30 ] && { err "healthz không phản hồi sau 30s"
                           "${DC[@]}" logs --tail 60 "$SERVICE"; exit 1; }
    done
    info "migration đã áp dụng:"
    mg showmigrations core 2>/dev/null | tail -6 | sed 's/^/    /'
  fi
}

# =============================================================== BACKFILL ===
step_backfill() {
  hdr "4 · Backfill company cho dữ liệu Sales legacy"
  note "scope_queryset fail-closed: bản ghi còn company IS NULL sẽ VÔ HÌNH với mọi user thường."

  # Lệnh này chỉ tồn tại sau bước 'deploy' (image cũ chưa có nó), nên mọi lần
  # gọi ở đây đều phải chịu được thất bại - đó là trạng thái pre-deploy bình thường.
  info "Còn lại sau migration 0044:"
  if ! mg backfill_sales_company 2>&1 | sed 's/^/    /'; then
    warn "chưa gọi được lệnh backfill — chạy bước 'deploy --apply' trước"
  fi

  if [ -z "$COMPANY_CODE" ]; then
    warn "Chưa truyền --company-code. Chọn mã công ty trong danh sách trên rồi chạy lại:"
    note "./scripts/golive-sales.sh backfill --apply --company-code <CODE>"
    return 0
  fi

  info "Dry-run gán cho company '$COMPANY_CODE':"
  if ! mg backfill_sales_company --company-code "$COMPANY_CODE" --dry-run 2>&1 | sed 's/^/    /'; then
    warn "dry-run thất bại — chạy bước 'deploy --apply' trước"
    return 0
  fi

  confirm "Gán toàn bộ bản ghi chưa có chủ cho '$COMPANY_CODE'?"
  if [ "$APPLY" -eq 1 ]; then
    mg backfill_sales_company --company-code "$COMPANY_CODE" | sed 's/^/    /'
    ok "backfill xong"
  else
    printf '  %s[dry-run]%s manage.py backfill_sales_company --company-code %s\n' \
      "$c_warn" "$c_reset" "$COMPANY_CODE"
  fi
}

# ================================================================== NGINX ===
step_nginx() {
  hdr "5 · Bật gzip trên nginx đang chạy"
  note "Config live ($NGINX_LIVE) là bản copy do Certbot quản lý, KHÔNG phải symlink"
  note "tới deploy/nginx/asa.arar.vn.conf — nên phải vá riêng, không copy đè."

  local SUDO=""
  [ "$(id -u)" -eq 0 ] || SUDO="sudo"

  if $SUDO grep -q 'gzip on' "$NGINX_LIVE" 2>/dev/null; then
    ok "gzip đã bật, không sửa"
  else
    info "sẽ chèn khối gzip vào từng block server của $NGINX_LIVE"
    confirm "Vá $NGINX_LIVE?"
    if [ "$APPLY" -eq 1 ]; then
      $SUDO cp -p "$NGINX_LIVE" "$NGINX_LIVE.bak.golive-$STAMP"
      ok "backup: $NGINX_LIVE.bak.golive-$STAMP"

      $SUDO python3 - "$NGINX_LIVE" <<'PYEOF'
import re, sys
path = sys.argv[1]
src = open(path, encoding='utf-8').read()
if 'gzip on' in src:
    print('  gzip đã có, bỏ qua'); raise SystemExit(0)

BLOCK = """
    # gzip (golive-sales) - CSS/JS trước đây được phục vụ không nén
    gzip on;
    gzip_vary on;
    gzip_comp_level 5;
    gzip_min_length 1024;
    gzip_proxied any;
    gzip_types text/plain text/css text/xml text/javascript
        application/javascript application/json application/xml
        application/xml+rss application/rss+xml image/svg+xml
        application/manifest+json;
"""
# Chèn ngay sau mỗi 'server_name ...;' của vhost này.
new, n = re.subn(r'(\n\s*server_name\s+[^;]+;\n)', r'\1' + BLOCK, src)
if not n:
    print('  KHÔNG tìm được server_name — không sửa gì', file=sys.stderr)
    raise SystemExit(1)

# SSE phải giữ nguyên stream, không cho compressor đệm.
new = re.sub(r'(location /api_dashboard/messages/sse/ \{\n)', r'\1        gzip off;\n',
             new, count=1)
open(path, 'w', encoding='utf-8').write(new)
print(f'  đã chèn gzip vào {n} block server')
PYEOF

      $SUDO nginx -t || { err "nginx -t FAIL — khôi phục"
                          $SUDO cp -p "$NGINX_LIVE.bak.golive-$STAMP" "$NGINX_LIVE"
                          die "đã rollback config, nginx không được reload"; }
      ok "nginx -t OK"
      $SUDO systemctl reload nginx
      ok "nginx reloaded"
    fi
  fi
}

# ================================================================= VERIFY ===
step_verify() {
  hdr "6 · Xác minh sau deploy (read-only)"
  note "Chạy bước này SAU khi deploy + nginx reload. Trước đó các mục dưới sẽ đỏ là đúng."
  local fails=0
  chk() { if eval "$2" >/dev/null 2>&1; then ok "$1"; else err "$1"; fails=$((fails+1)); fi; }

  chk "healthz 200" \
      "curl -fsS '$UPSTREAM/healthz/'"
  chk "readyz 200" \
      "curl -fsS '$UPSTREAM/readyz/'"

  info "gzip trên file CSS:"
  local enc
  enc="$(curl -sI -H 'Accept-Encoding: gzip' \
        "$PUBLIC_URL/static/css/platform.css" 2>/dev/null \
        | tr -d '\r' | grep -i '^content-encoding:' || true)"
  if [ -n "$enc" ]; then ok "${enc}"; else err "không thấy Content-Encoding: gzip"; fails=$((fails+1)); fi

  info "X-Robots-Tag trên route nội bộ:"
  local xr
  xr="$(curl -sI "$PUBLIC_URL/sales/" 2>/dev/null | tr -d '\r' | grep -i '^x-robots-tag:' || true)"
  if [ -n "$xr" ]; then ok "${xr}"; else err "thiếu X-Robots-Tag ở /sales/"; fails=$((fails+1)); fi

  info "trang public KHÔNG bị noindex:"
  if ! sol_head="$(curl -sfI "$PUBLIC_URL/solution/" 2>/dev/null)"; then
    err "/solution/ không trả 2xx — chưa kết luận được"; fails=$((fails+1))
  elif printf '%s' "$sol_head" | tr -d '\r' | grep -qi '^x-robots-tag:'; then
    err "/solution/ bị gắn noindex — sai"; fails=$((fails+1))
  else
    ok "/solution/ không bị gắn noindex"
  fi

  chk "robots.txt có Disallow: /sales/" \
      "curl -fsS '$PUBLIC_URL/robots.txt' | grep -q 'Disallow: /sales/'"
  chk "robots.txt trỏ sitemap" \
      "curl -fsS '$PUBLIC_URL/robots.txt' | grep -q 'sitemap.xml'"
  chk "sitemap.xml có /solution/" \
      "curl -fsS '$PUBLIC_URL/sitemap.xml' | grep -q '/solution/'"
  # Phải tải được sitemap ĐÃ, rồi mới kết luận nó không chứa /sales/.
  chk "sitemap.xml KHÔNG lộ /sales/" \
      "curl -fsS '$PUBLIC_URL/sitemap.xml' -o /tmp/gl-sitemap.\$\$ && ! grep -q '/sales/' /tmp/gl-sitemap.\$\$"
  # URL phải có NHIỀU đoạn: core/admin_urls.py:16 đăng ký '<slug:slug>/' làm
  # catch-all, nên mọi URL một đoạn khớp company_dashboard và bị @login_required
  # đẩy sang /login/ trước khi tới được handler 404.
  chk "trang 404 có thương hiệu" \
      "curl -sS '$PUBLIC_URL/khong/ton/tai-$STAMP/' | grep -q 'ARARBOT'"
  chk "URL một đoạn gõ sai -> /login/ (catch-all slug, xem ghi chú trên)" \
      "curl -sS -o /dev/null -w '%{http_code}' '$PUBLIC_URL/khong-ton-tai-$STAMP/' | grep -q '^302$'"
  chk "API trả JSON khi chưa đăng nhập (không phải HTML redirect)" \
      "curl -sS '$PUBLIC_URL/api_dashboard/sales/kpi/' | grep -q '\"ok\": *false'"
  chk "CSP header có mặt" \
      "curl -sI '$PUBLIC_URL/login/' | grep -qi 'content-security-policy'"

  info "deploy check (cảnh báo ararbot.W001/W002/W003 phải im lặng):"
  { mg check --deploy 2>&1 || true; } | sed 's/^/    /'

  info "bản ghi Sales còn thiếu company:"
  { mg backfill_sales_company 2>&1 || true; } | head -3 | sed 's/^/    /'

  if [ "$fails" -eq 0 ]; then
    printf '\n  %s%sTẤT CẢ KIỂM TRA ĐẠT%s\n' "$c_ok" "$c_b" "$c_reset"
  else
    printf '\n  %s%s%d KIỂM TRA KHÔNG ĐẠT%s\n' "$c_err" "$c_b" "$fails" "$c_reset"
    return 1
  fi
}

# =================================================================== main ===
case "$STEP" in
  preflight) step_preflight ;;
  backup)    step_backup ;;
  env)       step_env ;;
  deploy)    step_deploy ;;
  backfill)  step_backfill ;;
  nginx)     step_nginx ;;
  verify)    step_verify ;;
  all)
    step_preflight
    step_backup
    step_env
    step_deploy
    step_backfill
    step_nginx
    if [ "$APPLY" -eq 1 ]; then
      step_verify
    else
      hdr "6 · Xác minh sau deploy"
      note "Bỏ qua trong dry-run: chưa deploy thì mọi kiểm tra đều đỏ, không nói lên gì."
      note "Chạy riêng sau khi deploy:  ./scripts/golive-sales.sh verify"
    fi
    ;;
esac

printf '\n'
[ "$APPLY" -eq 1 ] || printf '%sDry-run xong. Chạy lại với --apply để thực thi.%s\n\n' "$c_warn" "$c_reset"
