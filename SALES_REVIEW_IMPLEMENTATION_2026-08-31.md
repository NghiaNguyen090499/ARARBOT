# Triển khai kịch bản review Sales — Báo cáo

Ngày: 2026-08-31 · Kịch bản gốc: `SALES_REVIEW_PLAN_2026-08-31.md`

Toàn bộ thay đổi đã chạy qua `manage.py check`, `check --deploy --fail-level WARNING`,
`makemigrations --check`, `bandit -ll` và test suite. **Chưa deploy, chưa chạy
migration trên production.**

**Bằng chứng không regression** — chạy `manage.py test core` trước và sau:

| | Số test | Kết quả |
|---|---|---|
| Trước khi sửa Sales | 309 | `FAILED (failures=4, errors=1)` |
| Sau khi sửa | 342 (+33 test mới) | `FAILED (failures=4, errors=1)` — **đúng 5 test cũ đó**, xem N-04 |

33 test mới đều pass. Không test nào chuyển từ pass sang fail.

---

## 1. Ba điểm phải sửa lại trong kịch bản gốc

Khi bắt tay triển khai, ba nhận định của tôi hoá ra sai hoặc quá nặng. Ghi lại
để không ai đọc kịch bản gốc rồi đi sai hướng.

### PF-02 — SAI. File `.bak` **không** bị `collectstatic` phát hành
`chatdash/staticfiles.py` đã có `ChatDashStaticFilesConfig` với `ignore_patterns`
chứa `*.bak.*` từ trước. Đó là lý do `staticfiles/` sạch — không phải do may mắn.
Kịch bản viết "lần collectstatic tới sẽ copy vào và phục vụ công khai" là sai.

Phần còn đúng: danh sách ignore chưa phủ `*.bak` (không có dấu chấm cuối),
`*.orig`, `*.rej`, `*~`, và `.env*`. Đã bổ sung.

### C-01 — QUÁ NẶNG. Dark mode gần như đã tắt sẵn
3 trong 4 block `@media (prefers-color-scheme: dark)` đã bị comment từ trước với
ghi chú "TẠM THỜI TẮT" (`base.css`, `chat.css`, `dashboard.css`). Chỉ còn **một**
rule dark còn sống thật trong toàn bộ codebase: `.app-nav-count` ở
`app-shell.css:178` — đổi màu một badge nav trên máy bật dark mode.

Nói "chữ trắng trên nền trắng ở nhiều chỗ" là sai. Vấn đề thật chỉ là một rule
lẻ không nhất quán, cộng ~5,7KB CSS chết. Đã xử lý cả hai.

### A-01 — ĐÚNG VẤN ĐỀ, SAI CÁCH SỬA BAN ĐẦU
Repo đã có `core/company_scope.py`: một tầng multi-tenant scoping hoàn chỉnh,
fail-closed, đang được `customer_views.py` và các view vận hành khác dùng
(`@company_required` + `scope_queryset` + `assert_company_object`). Module Sales
chỉ đơn giản là chưa bao giờ dùng tầng đó — vì `sales_models.py` không có FK
`company`.

Tôi đã bắt đầu bằng cách viết một cơ chế phân quyền song song (`SALES_ACCESS_MODE`)
rồi bỏ. Bản cuối dùng đúng tầng có sẵn.

---

## 2. Đã triển khai

### Phase 2 — Phân quyền & mã lỗi

| ID | Việc đã làm | File |
|---|---|---|
| **A-01** | Thêm FK `company` cho `SalesCustomer` + `SalesLead`, kèm `save()` safety net suy company từ Conversation → hồ sơ khách (cùng cơ chế `Customer`/`Message` trong `core/models.py`). Thêm 3 index `(company, …)`. | `core/sales_models.py`, `core/migrations/0043_sales_company_scope.py` |
| **A-01** | Migration backfill: lead ← conversation → khách ← lead → fallback công ty duy nhất tại thời điểm tạo. Không suy ra được thì giữ NULL (fail closed). | `core/migrations/0044_backfill_sales_company.py` |
| **A-01** | Lệnh gán tường minh phần còn lại: `manage.py backfill_sales_company --company-code X [--dry-run]` | `core/management/commands/backfill_sales_company.py` |
| **A-01** | 26 view Sales chuyển từ `@login_required` sang `@login_required` + `@company_required`; **16 điểm truy vấn** bọc `scope_queryset()` / lấy object trong phạm vi công ty. | `core/sales_views.py`, `core/sales_api_views.py` |
| **A-01** | Cổng ghi theo vai: `require_sales_write()` — chặn `viewer`, cho `admin`/`manager`/`agent`. Gắn vào 8 API ghi + import CSV + 3 endpoint sync Google Sheet. | `core/permissions.py` |
| **A-01** | Import CSV không còn ghi đè được hồ sơ của workspace khác qua SĐT trùng; row mới được đóng dấu company của người import. | `core/sales_views.py` |
| **A-02** | 7 trang lỗi có thương hiệu: `400`, `403`, `403_csrf`, `404`, `500`, `503` + shell dùng chung. `500.html` **không** extend `core/base.html` vì handler 500 render với context rỗng. | `templates/*.html` |
| **A-03** | CSP bật mặc định trên production (`CSP_BASELINE`): ghim mọi origin ngoài, chặn `frame-ancestors` / `base-uri` / `form-action` / `object-src`. Giữ `'unsafe-inline'` cho script vì console còn ~50 `onclick`. Thêm kênh `CONTENT_SECURITY_POLICY_REPORT_ONLY` để thử policy chặt. | `chatdash/settings.py`, `core/middleware.py` |
| **A-07** | `ApiJsonErrorMiddleware`: route `/api_dashboard/**` luôn trả JSON. 302→login thành **401 JSON** kèm `login_url`; 403/404/405/500 HTML thành JSON có `request_id`. | `core/middleware.py` |

### Phase 3–4 — Responsive, màu sắc, a11y

| ID | Việc đã làm | File |
|---|---|---|
| **C-04** | `--text-faint` từ `#8b98a8` (2.94:1 — **fail** WCAG AA) sang `#657486` (4.78:1). Ghi tỉ lệ contrast ngay cạnh từng token. | `core/static/css/base.css` |
| **C-04** | Thêm `--border-strong: #7d8b99` (3.49:1) cho **viền control** theo WCAG 1.4.11 — `--border` chỉ 1.29:1, giờ chỉ dùng cho divider. Áp cho input/select/textarea. | `base.css`, `platform.css`, `config-pages.css` |
| **C-01** | Xoá rule dark còn sống duy nhất + ~5,7KB CSS chết, thay bằng ghi chú quyết định. | `app-shell.css`, `base.css`, `chat.css`, `dashboard.css` |
| **C-08** | `sales_dashboard.html`: tab thật (`role="tablist"`/`tab`/`tabpanel`, `aria-selected`, điều hướng mũi tên), 18 `<th scope="col">`, `<caption class="sr-only">` cho cả 2 bảng. | `core/templates/core/sales_dashboard.html` |
| **C-08** | `sales_customer_detail.html`: `scope="col"` + caption cho bảng hội thoại và bảng spec dựng bằng JS. | `core/templates/core/sales_customer_detail.html` |
| **SEC-01** | Bỏ toàn bộ 4 `onclick` inline trong `sales_dashboard.html`, chuyển sang delegation qua `data-action` / `data-tab` → trang này đã sẵn sàng cho `script-src 'self'`. | `core/templates/core/sales_dashboard.html` |
| **R-01** | `breakpoints.css`: 4 mốc chuẩn (640/1024/1280/1600), token container/gutter, utility `.scroll-x`, **bảng map từng breakpoint hiện có → mốc đích**. | `core/static/css/breakpoints.css` |

### Phase 5 — Hiệu năng & vận hành

| ID | Việc đã làm | Kết quả |
|---|---|---|
| **PF-01** | Bật `gzip` trên cả 2 nginx config (`gzip_types` phủ css/js/json/svg/xml, `gzip_min_length 1024`, `gzip_comp_level 5`); `gzip off` riêng cho location SSE để không đệm stream. | ~164KB CSS/trang → còn khoảng 1/4 |
| **PF-02** | Hardening `ignore_patterns` (thêm `*.bak`, `*.orig`, `*.rej`, `*~`, `*.swp`, `.env*`, `.DS_Store`) — **một điểm duy nhất**, thay vì rải `--ignore` qua 9 script deploy. Cách ly 36 file `.bak` ra `.local-backups/` (git + docker ignored). | |
| **PF-03** | `/sales/` từ ~22 lệnh COUNT/SUM riêng lẻ xuống **5 aggregate** (`Count(filter=Q(...))`). Số liệu giữ nguyên, kể cả trường hợp `new_leads_7d` cố ý bỏ qua filter ngày. | 22 → 5 query |
| **PF-04** | `defer` cho `app-ui.js` + `api-client.js`. | |

### Phase 6 — SEO

| ID | Việc đã làm | File |
|---|---|---|
| **S-01/S-04** | `/robots.txt` động: disallow 26 prefix nội bộ, allow 4 trang công khai, trỏ sitemap theo `SEO_CANONICAL_HOST`. | `core/seo.py`, `chatdash/urls.py` |
| **S-05** | `NoIndexMiddleware`: `X-Robots-Tag: noindex, nofollow, noarchive` cho route nội bộ — **kể cả redirect về login**, vốn là đường bot hay tìm ra URL console. Trang công khai không bị gắn. | `core/middleware.py` |
| **S-02** | `{% block meta %}` trong `base.html`: description, canonical, OG (type/site_name/locale/title/description/url/image), Twitter Card. Mỗi trang override từng block. | `core/templates/core/base.html`, `core/context_processors.py` |
| **S-02/S-08** | `solution_landing.html` (trang public duy nhất): full OG + JSON-LD `Organization` + `SoftwareApplication`, `preconnect` tới `fonts.gstatic.com`. | `core/templates/core/solution_landing.html` |
| **S-03** | Title thành `{{ block }} · ARARBOT`; theme-color đổi từ `#ffffff` sang `--primary`. | `core/templates/core/base.html` |
| **S-07** | `/sitemap.xml` qua `django.contrib.sitemaps`, chỉ liệt kê route công khai. | `core/seo.py` |

### Phase 8 — Test & CI

| ID | Việc đã làm |
|---|---|
| **T-01** | `core/test_sales.py` — **33 test, tất cả pass**: ma trận A-04 (page + API), rò rỉ chéo công ty (list/detail/export/KPI/update/create), cổng ghi của `viewer`, safety net company của model, import CSV không chiếm được SĐT của tenant khác, `X-Robots-Tag`, robots.txt, sitemap.xml, meta tag. |
| **T-02** | CI thêm 3 bước: `core.test_sales` (job riêng để regression tenant nổi bật), `makemigrations --check --dry-run` (bắt lệch model↔migration), `collectstatic` + kiểm tra không có file backup nào lọt vào `staticfiles/`. |
| **checks** | 3 deploy check mới trong `core/checks.py`: `ararbot.W001` bản ghi Sales chưa có company (vô hình với user thường), `W002` CSP rỗng, `W003` thiếu `SEO_CANONICAL_HOST`. Đã kiểm cả 3 đều fire đúng lúc và im lặng khi đã cấu hình. |

---

## 3. Phát hiện mới trong lúc triển khai

### N-01 (P0) · Backup `.env` chứa secret thật nằm trong working tree
`.env.bak.20260521164417` và `.env.asa.bak.20260522061544` nằm ngay trong repo.
Cả hai được git + docker ignore nên **chưa từng bị commit** (đã kiểm
`git log --all -- .env .env.asa` → rỗng), nhưng bất kỳ ai `tar` hay `scp` cả thư
mục là mang theo secret production.

Đã chuyển vào `.local-backups/`. **Cần bạn tự xem lại rồi xoá** — tôi không xoá
file chứa secret mà không hỏi.

### N-02 (P1) · `SalesCustomer.phone` là `unique=True` toàn hệ thống
Sau khi scope theo company, ràng buộc này nghĩa là **hai công ty không thể cùng
có một khách hàng cùng SĐT**. Import CSV giờ đã từ chối ghi đè chéo tenant
(trả lỗi từng dòng thay vì ghi đè im lặng), nhưng bản thân ràng buộc là một giới
hạn multi-tenancy cần quyết định: chuyển sang `unique_together(company, phone)`
sẽ ảnh hưởng toàn bộ logic dedupe theo SĐT trong codebase.

### N-03 (P2) · `sales_export_csv` xuất `.xlsx`, không phải CSV
Route và tên hàm nói CSV, nội dung là workbook openpyxl. Không phải bug, nhưng
gây nhầm khi viết test và khi hỗ trợ người dùng.

### N-04 (P1) · 5 test có sẵn đang fail, không liên quan thay đổi này
Chạy `manage.py test core` (342 test) còn đúng 5 fail, tất cả có sẵn:

- **4 test `core.tests.OnboardingChecklistTests`** — mong đợi `next_step` là
  `intents`, detail chứa "chờ publish", tiêu đề "Xem lại & publish bộ intent".
  `core/onboarding.py` (file **chưa commit**, không do tôi sửa) không sinh chuỗi
  nào như vậy — grep toàn repo không có. Test file và module onboarding đang lệch
  nhau trong phần việc uncommitted của bạn.
- **1 test `core.tests.ViewTests.test_conversation_detail_scopes_facebook_messages_by_page`**
  — lỗi thật là `NotSupportedError: contains lookup is not supported on this
  database backend`: JSONField `__contains` cần PostgreSQL, sqlite không chạy
  được. Test này chỉ pass khi có Postgres. CI hiện chạy sqlite, nên khi bạn
  commit `core/tests.py` thì cần thêm service Postgres cho job test.

**Một lỗi do tôi gây ra, đã sửa:** `templates/500.html` ban đầu đặt
`{% comment %}` trước `{% extends %}` → `TemplateSyntaxError`, làm trang 500
không render được (và che mất lỗi thật của test ViewTests ở trên). Đã sửa và
kiểm bằng cách render cả 6 trang lỗi với context rỗng — đúng điều kiện của
handler 500.

### N-06 (P1) · CI sẽ fail bandit ngay khi bạn commit phần việc hiện tại
`bandit -ll` (bước SAST trong CI) báo 2 lỗi MEDIUM B113 "Call to requests
without timeout" tại `core/automation.py:331` và `core/google_oauth.py:195`.
Cả hai **đều có** timeout — bandit chỉ không giải được giá trị không phải hằng
(`float(getattr(...))`, `get_request_timeout()`). Đây là false positive.

CI hiện xanh vì cả hai file còn **untracked**; commit là bước bandit đổ. Đã thêm
`# nosec B113` kèm lý do (theo đúng convention `#nosec` repo đang dùng), bandit
giờ exit 0.

### N-05 (P2) · `.env` dev lọt vào mọi container mount repo
`settings.py` gọi `load_dotenv()`, nên khi mô phỏng production bằng container có
mount repo, `.env` (dev: `SECURE_HSTS_SECONDS=0`) vẫn được đọc cho biến chưa
truyền. CI không bị vì không có `.env`. Nhớ điều này khi test cấu hình production
tại local.

---

## 4. Việc cần bạn làm trước khi go-live

1. **Migration + backfill** (bắt buộc, theo thứ tự):
   ```bash
   python manage.py migrate core 0044
   python manage.py backfill_sales_company --dry-run          # xem danh sách công ty
   python manage.py backfill_sales_company --company-code <CODE> --dry-run
   python manage.py backfill_sales_company --company-code <CODE>
   python manage.py check --deploy                            # W001 phải im lặng
   ```
   `scope_queryset` fail-closed: bản ghi còn `company IS NULL` sẽ **vô hình** với
   mọi user thường. Backfill trước khi cho sale dùng lại.

2. **Thêm vào `.env.asa`**: `SEO_CANONICAL_HOST=https://asa.arar.vn`. Không có nó,
   canonical URL phụ thuộc header `Host` (deploy check cảnh báo `ararbot.W003`,
   không chặn khởi động).

3. **`SEO_DEFAULT_OG_IMAGE`**: cần một ảnh 1200×630. Chưa có thì link share lên
   Facebook/Zalo vẫn không có ảnh — phần code đã sẵn.

4. **`nginx -t` rồi reload** để gzip có hiệu lực. Xác nhận:
   ```bash
   curl -sI -H "Accept-Encoding: gzip" https://asa.arar.vn/static/css/platform.css | grep -i content-encoding
   ```

5. **Xem rồi xoá `.local-backups/`** (xem N-01).

6. **Quyết định N-02** (unique phone theo company hay không).

---

## 5. Phần chưa làm, và lý do

| ID | Trạng thái | Lý do |
|---|---|---|
| **R-01** (áp dụng consolidation) | Bảng map đã có trong `breakpoints.css`, **chưa đổi số** | Mỗi dòng dịch một điểm collapse thật. Không xác minh được nếu không chạy ma trận ảnh R-02 (8 trang × 10 chiều rộng) — đó chính là bước verify của nó. Đổi 17 breakpoint mà không xem được layout là đánh cược. |
| **R-02, R-03, R-05** | Chưa chạy | Cần trình duyệt thật trên staging. Không thực hiện được từ đây. |
| **F-01 → F-06** | Chưa chạy | Cần staging + dữ liệu thật + tương tác người dùng. Phần verify được bằng code đã nằm trong `core/test_sales.py`. |
| **C-02** (700+ hex hardcode) | Chưa làm | Refactor thẩm mỹ toàn hệ thống, rủi ro thị giác cao, cần R-02 làm lưới an toàn. |
| **SEC-01** (bỏ hết inline) | Làm xong cho `sales_dashboard.html`; còn ~46 `onclick` ở `sales_customer_detail`, `dashboard.html`, `chat.html` | Mỗi handler cần kiểm lại hành vi. Đã mở kênh report-only để đo trước khi siết. |
| **PF-07** (`ManifestStaticFilesStorage`) | Chưa làm | Storage này fail cứng nếu bất kỳ `url()` trong CSS trỏ tới file không tồn tại. Với ~400KB CSS chưa audit, bật lên có thể làm `collectstatic` — và do đó cả deploy — đổ. Cần audit reference trước. |
| **C-04** (đo contrast từng badge) | Token đã sửa; badge/chip chưa đo | Cần axe/Lighthouse trên trang thật. |
| **PF-05, PF-06, PF-08** | Chưa chạy | Cần staging (Lighthouse, tải nặng, tắt Redis). |
