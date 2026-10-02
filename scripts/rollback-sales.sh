#!/usr/bin/env bash
#
# Rollback các thay đổi của golive-sales.sh.
#
#   ./scripts/rollback-sales.sh plan            # xem cần làm gì (mặc định)
#   ./scripts/rollback-sales.sh nginx  --apply  # trả nginx về config cũ
#   ./scripts/rollback-sales.sh schema --apply  # lùi migration về 0042
#   ./scripts/rollback-sales.sh db     --apply --dump <file.sql.gz>
#
# Lưu ý về thứ tự an toàn:
#   - Lùi migration (schema) chỉ XOÁ CỘT company, không mất dữ liệu Sales khác.
#     Migration 0044 có reverse là no-op nên company đã gán sẽ mất khi lùi 0043.
#   - Restore full DB (db) là phương án cuối, mất mọi thay đổi sau thời điểm dump.

set -euo pipefail
REPO="${REPO:-/home/nghia/ararbot-inspect}"
COMPOSE_FILE="${COMPOSE_FILE:-docker-compose.asa.yml}"
ENV_FILE="${ENV_FILE:-.env.asa}"
SERVICE="${SERVICE:-web}"
DB_SERVICE="${DB_SERVICE:-postgres}"
NGINX_LIVE="${NGINX_LIVE:-/etc/nginx/sites-available/asa.arar.vn.conf}"
DC=(docker compose --env-file "$ENV_FILE" -f "$COMPOSE_FILE")

APPLY=0; STEP="plan"; DUMP=""
_expect_dump=""
for arg in "$@"; do
  case "$arg" in
    --apply) APPLY=1 ;;
    --dump=*) DUMP="${arg#*=}" ;;
    --dump) _expect_dump=1 ;;
    plan|nginx|schema|db) STEP="$arg" ;;
    *) [ -n "$_expect_dump" ] && { DUMP="$arg"; _expect_dump=""; } ;;
  esac
done

cd "$REPO"
c_reset=$'\033[0m'; c_b=$'\033[1m'; c_warn=$'\033[33m'; c_ok=$'\033[32m'; c_err=$'\033[31m'
hdr() { printf '\n%s== %s ==%s\n' "$c_b" "$*" "$c_reset"; }
ok()  { printf '  %s✓%s %s\n' "$c_ok" "$c_reset" "$*"; }
die() { printf '  %s✗%s %s\n' "$c_err" "$c_reset" "$*"; exit 1; }
run() { if [ "$APPLY" -eq 1 ]; then printf '  $ %s\n' "$*"; "$@";
        else printf '  %s[dry-run]%s %s\n' "$c_warn" "$c_reset" "$*"; fi; }

case "$STEP" in
  plan)
    hdr "Các bản backup có thể dùng"
    printf '\n  nginx:\n'
    ls -1t "$NGINX_LIVE".bak.golive-* 2>/dev/null | sed 's/^/    /' || printf '    (không có)\n'
    printf '\n  %s:\n' "$ENV_FILE"
    ls -1t "$ENV_FILE".bak.golive-* 2>/dev/null | sed 's/^/    /' || printf '    (không có)\n'
    printf '\n  database:\n'
    ls -1t deploy/asa/backups/golive-sales/*.sql.gz 2>/dev/null | sed 's/^/    /' || printf '    (không có)\n'
    printf '\n  Chọn phạm vi rollback nhỏ nhất đủ dùng:\n'
    printf '    nginx  — chỉ gzip sai/nginx lỗi\n'
    printf '    schema — cột company gây vấn đề, dữ liệu khác vẫn tốt\n'
    printf '    db     — phương án cuối, mất mọi thay đổi sau dump\n'
    ;;

  nginx)
    hdr "Trả nginx về config trước golive"
    latest="$(ls -1t "$NGINX_LIVE".bak.golive-* 2>/dev/null | head -1 || true)"
    [ -n "$latest" ] || die "không tìm thấy backup nginx"
    SUDO=""; [ "$(id -u)" -eq 0 ] || SUDO="sudo"
    run $SUDO cp -p "$latest" "$NGINX_LIVE"
    run $SUDO nginx -t
    run $SUDO systemctl reload nginx
    [ "$APPLY" -eq 1 ] && ok "đã trả về $latest"
    ;;

  schema)
    hdr "Lùi migration Sales về 0042 (xoá cột company)"
    printf '  %sCảnh báo:%s 0044 có reverse no-op — company đã gán sẽ mất.\n' "$c_warn" "$c_reset"
    printf '  Sau khi lùi, code hiện tại KHÔNG chạy được (view tham chiếu cột company).\n'
    printf '  Phải checkout lại code cũ rồi build lại.\n'
    run "${DC[@]}" exec -T "$SERVICE" python manage.py migrate core 0042
    ;;

  db)
    hdr "Restore toàn bộ database"
    [ -n "$DUMP" ] || die "cần --dump <file.sql.gz>"
    [ -f "$DUMP" ] || die "không thấy file $DUMP"
    db_user="$(grep -E '^ASA_POSTGRES_USER=' "$ENV_FILE" | cut -d= -f2- || true)"
    db_name="$(grep -E '^ASA_POSTGRES_DB=' "$ENV_FILE" | cut -d= -f2- || true)"
    db_user="${db_user:-chatdash_asa}"; db_name="${db_name:-chatdash_asa}"
    printf '  %sSẽ GHI ĐÈ database %s. Mọi thay đổi sau dump sẽ mất.%s\n' "$c_warn" "$db_name" "$c_reset"
    if [ "$APPLY" -eq 1 ]; then
      if [ -t 0 ]; then
        printf '  Nhập đúng chữ RESTORE để tiếp tục: '; read -r a
        [ "$a" = "RESTORE" ] || die "huỷ"
      fi
      "${DC[@]}" stop "$SERVICE"
      gunzip -c "$DUMP" | "${DC[@]}" exec -T "$DB_SERVICE" psql -U "$db_user" -d "$db_name"
      "${DC[@]}" start "$SERVICE"
      ok "đã restore từ $DUMP"
    else
      printf '  %s[dry-run]%s gunzip -c %s | psql -U %s -d %s\n' \
        "$c_warn" "$c_reset" "$DUMP" "$db_user" "$db_name"
    fi
    ;;
esac
printf '\n'
