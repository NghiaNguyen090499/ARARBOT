# Tập lệnh go-live — thay đổi review Sales

Kèm theo `SALES_REVIEW_IMPLEMENTATION_2026-08-31.md`.

Ba script, đều **dry-run mặc định** — không thêm `--apply` thì không đổi gì:

| Script | Việc |
|---|---|
| `scripts/test-sales-local.sh` | Kiểm thử tại local, không cần cài Python trên host |
| `scripts/golive-sales.sh` | Backup → env → deploy → backfill → nginx → verify |
| `scripts/rollback-sales.sh` | Lùi lại từng lớp: nginx / schema / full DB |

---

## 1. Trước khi deploy — chạy ở local

```bash
./scripts/test-sales-local.sh            # check + 33 test Sales   (~40s)
./scripts/test-sales-local.sh deploy     # mô phỏng job production của CI
./scripts/test-sales-local.sh errors     # render 6 trang lỗi với context rỗng
./scripts/test-sales-local.sh bandit     # SAST như CI
./scripts/test-sales-local.sh full       # toàn bộ 342 test          (~4 phút)
```

`full` phải cho đúng **`FAILED (failures=4, errors=1)`** — 5 test này fail từ
trước, không liên quan thay đổi này (xem N-04 trong báo cáo). Nhiều hơn 5 là có
regression.

---

## 2. Deploy

Xem toàn bộ kế hoạch trước, không đổi gì:

```bash
./scripts/golive-sales.sh                # dry-run tất cả các bước
./scripts/golive-sales.sh preflight      # chỉ kiểm tra, luôn read-only
```

Rồi chạy từng bước. **Đúng thứ tự này** — `deploy` tự chạy migration
(`RUN_MIGRATIONS=1` trong `docker-compose.asa.yml`), nên `backfill` phải sau:

```bash
./scripts/golive-sales.sh backup   --apply    # pg_dump, DỪNG nếu dump rỗng
./scripts/golive-sales.sh env      --apply    # thêm SEO_CANONICAL_HOST
./scripts/golive-sales.sh deploy   --apply    # build + up, chờ healthz, migrate 0043+0044
./scripts/golive-sales.sh backfill --apply --company-code <CODE>
./scripts/golive-sales.sh nginx    --apply    # vá gzip vào config live, nginx -t, reload
./scripts/golive-sales.sh verify               # 12 kiểm tra, phải xanh hết
```

Chưa biết `<CODE>`? Chạy `./scripts/golive-sales.sh backfill --apply` không kèm
mã — nó in danh sách công ty đang hoạt động rồi dừng.

Hoặc một lượt (vẫn hỏi xác nhận từng bước phá huỷ):

```bash
./scripts/golive-sales.sh all --apply --company-code <CODE>
```

### Điều quan trọng nhất

`core/company_scope.py` **fail-closed**: bản ghi Sales còn `company IS NULL` sẽ
**vô hình** với mọi user thường sau migration — không rò dữ liệu, nhưng sale sẽ
thấy bảng trống. Vì vậy `backfill` không phải bước tuỳ chọn. `verify` và
`manage.py check --deploy` (cảnh báo `ararbot.W001`) đều đếm số bản ghi còn sót.

### Vì sao bước nginx cần sudo

Config đang chạy `/etc/nginx/sites-available/asa.arar.vn.conf` là **bản copy do
Certbot quản lý**, không phải symlink tới `deploy/nginx/asa.arar.vn.conf`. Script
vá trực tiếp file live (backup trước, `nginx -t`, tự rollback nếu test fail) —
không copy đè, vì bản live có block SSL mà template trong repo không có.

---

## 3. Nếu có sự cố

```bash
./scripts/rollback-sales.sh plan                        # liệt kê backup đang có
./scripts/rollback-sales.sh nginx  --apply              # chỉ trả nginx về cũ
./scripts/rollback-sales.sh schema --apply              # lùi migration về 0042
./scripts/rollback-sales.sh db     --apply --dump deploy/asa/backups/golive-sales/<file>.sql.gz
```

Chọn phạm vi nhỏ nhất đủ dùng:

- **nginx** — chỉ gzip/nginx có vấn đề. An toàn nhất, không đụng dữ liệu.
- **schema** — lùi về `0042`, xoá cột `company`. Migration `0044` có reverse
  no-op nên **company đã gán sẽ mất**. Sau khi lùi, code hiện tại không chạy
  được (view tham chiếu cột `company`) → phải checkout code cũ và build lại.
- **db** — restore toàn bộ. Mất mọi thay đổi sau thời điểm dump. Script bắt gõ
  đúng chữ `RESTORE` để xác nhận.

---

## 4. Việc script KHÔNG tự làm

| Việc | Vì sao |
|---|---|
| Xoá `.local-backups/` | Chứa 2 backup `.env` với secret production (N-01). Không xoá file chứa secret mà không hỏi — bạn xem rồi tự xoá. |
| Đặt `SEO_DEFAULT_OG_IMAGE` | Cần một ảnh 1200×630 thật. Code đã sẵn, chỉ thiếu ảnh. |
| Quyết định N-02 | `SalesCustomer.phone` đang `unique=True` toàn hệ thống → hai công ty không thể cùng có khách trùng SĐT. Đổi sang `unique_together(company, phone)` ảnh hưởng toàn bộ logic dedupe. |
| Siết CSP về `script-src 'self'` | Còn ~46 `onclick` inline ở `sales_customer_detail`, `dashboard.html`, `chat.html`. Dùng `CONTENT_SECURITY_POLICY_REPORT_ONLY` đo trước. |
| Ma trận responsive R-02/R-03 | Cần trình duyệt thật trên staging. |

---

## 5. Biến môi trường ghi đè được

Cả ba script đọc các biến này, mặc định đúng cho `asa.arar.vn`:

```bash
REPO=/home/nghia/ararbot-inspect
COMPOSE_FILE=docker-compose.asa.yml
ENV_FILE=.env.asa
SERVICE=web
DB_SERVICE=postgres
UPSTREAM=http://127.0.0.1:8001
PUBLIC_URL=https://asa.arar.vn
CANONICAL_HOST=https://asa.arar.vn
NGINX_LIVE=/etc/nginx/sites-available/asa.arar.vn.conf
```

Ví dụ chạy cho stack `ararbot` (docker-compose.yml) thay vì ASA:

```bash
COMPOSE_FILE=docker-compose.yml ENV_FILE=.env UPSTREAM=http://127.0.0.1:8000 \
  ./scripts/golive-sales.sh preflight
```
