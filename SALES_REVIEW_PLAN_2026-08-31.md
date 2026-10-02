# Kịch bản Review Hệ thống Dashboard Sales — ARARBOT

Ngày lập: 2026-08-31 · Workspace: `/home/nghia/ararbot-inspect` · Mục tiêu: đưa module Sales lên production chuẩn.

> **Trạng thái:** phần lớn hạng mục P0 đã được triển khai ngày 2026-08-31 —
> xem `SALES_REVIEW_IMPLEMENTATION_2026-08-31.md`, trong đó có cả **ba đính chính**
> cho tài liệu này (PF-02, C-01, A-01). Đọc báo cáo đó trước khi hành động theo
> các mục bên dưới.

## 0. Cách dùng tài liệu này

- Mỗi hạng mục có **ID** (`F-01`, `P-03`...) để log bug tham chiếu.
- Mức độ: **P0** = chặn go-live · **P1** = sửa trong sprint go-live · **P2** = nợ kỹ thuật.
- Mỗi hạng mục ghi rõ **Cách kiểm** và **Tiêu chí đạt** để 2 người review độc lập cho ra cùng kết luận.
- Phần "🔴 Đã phát hiện sẵn" là các vấn đề tôi đã xác nhận trong code khi soạn kịch bản này — không cần test lại, đưa thẳng vào backlog.

---

## 1. Phase 0 — Chuẩn bị môi trường & dữ liệu

### E-01 · Tài khoản test (P0)
Cần **5 tài khoản** để test phân quyền cho đủ:

| Vai | Cách tạo | Dùng để test |
|---|---|---|
| `root@test` | superuser | Admin Console, toàn quyền |
| `staff@test` | `is_staff=True`, không superuser | Ranh giới staff vs root |
| `sale_a@test` | user thường + `UserRole` company A | Luồng nghiệp vụ sale chính |
| `sale_b@test` | user thường + `UserRole` company B | **Test rò rỉ dữ liệu chéo công ty** |
| `noRole@test` | user thường, **không** `UserRole` nào | Test 403 khi thiếu quyền |

Tạo bằng `python manage.py create_company_user` / `create_users`.

### E-02 · Môi trường staging giống production (P0)
- Chạy với `ENVIRONMENT=production`, `DEBUG=False`, sau nginx + HTTPS. Không review trên `DEBUG=True` — sai lệch trang lỗi, static, và security header.
- Dữ liệu: ≥ 500 `SalesCustomer`, ≥ 1.000 `SalesLead`, có bản ghi biên (tên rất dài, SĐT trùng, khách không lead, lead không sản phẩm, tiếng Việt có dấu + emoji).
- `python manage.py check --deploy --fail-level WARNING` phải sạch (CI đã chạy bước này — xác nhận vẫn xanh).

### E-03 · Ma trận thiết bị / trình duyệt (P0)
- Desktop: Chrome, Edge, Safari (1920×1080, 1440×900, 1366×768).
- Tablet: iPad 820×1180 (dọc + ngang).
- Mobile: iPhone SE 375×667, iPhone 14 390×844, Android 412×915.
- Bắt buộc test thật ≥ 1 iOS Safari — sidebar `position: fixed` + bàn phím ảo là nơi hay vỡ nhất.

---

## 2. Phase 1 — Chức năng nghiệp vụ (Functional)

Test theo **luồng công việc thật của sale**, không test theo từng nút rời rạc.

### F-01 · Luồng 1: Ngày làm việc của sale (P0)
1. Login → vào `/sales/` → đọc được KPI hero (tổng khách, lead mở, lead won, tỉ lệ chốt tháng).
2. Xem 3 khối hành động: **Follow-up hôm nay** / **Quá hạn** / **Chưa liên hệ** → số đếm khớp với thực tế DB.
3. Click 1 lead → `/sales/lead/<uuid>/` mở đúng lead.
4. Đổi trạng thái lead (`api_lead_change_status`) → UI cập nhật ngay, reload vẫn giữ.
5. Thêm activity (`api_lead_add_activity`) → xuất hiện đúng timeline, đúng người thực hiện.
6. Đặt lịch follow-up (`api_lead_set_followup`) → lead rời khỏi "Quá hạn", vào "Follow-up hôm nay" đúng ngày.

**Tiêu chí đạt:** không reload trắng trang, không mất filter đang chọn, số đếm ở dashboard đồng bộ sau mỗi thao tác.

### F-02 · Luồng 2: Hồ sơ khách hàng (P0)
- `/sales/customer/<uuid>/`: thông tin cá nhân, cửa hàng, nguồn, danh sách lead, quan tâm sản phẩm, giá tham chiếu.
- `api_customer_update` — sửa từng field, kiểm validate: SĐT sai format, email sai, ngày sinh tương lai, text > max_length.
- `api_customer_create_lead` — tạo lead từ khách.
- `api_create_interest_from_text`, `api_auto_link_configs`, `api_interest_link_config` — link cấu hình sản phẩm.
- `api_reference_price_suggest` / `api_reference_price_search` — gợi ý giá.

**Tiêu chí đạt:** mọi lỗi validate hiện thông báo tiếng Việt rõ ràng cạnh field, không phải alert JS chung chung, không phải 500.

### F-03 · Luồng 3: Import / Export / Sync (P0)
| Endpoint | Case bắt buộc test |
|---|---|
| `sales/export-csv/`, `sales/export/customers/`, `sales/export/leads/` | Mở bằng Excel — **tiếng Việt không lỗi font** (cần BOM UTF-8), số điện thoại không bị mất số 0 đầu |
| `sales/import-csv/` | File rỗng · sai cột · 10k dòng · CSV chứa `=cmd()` (**CSV injection**) · encoding CP1258 · file `.exe` đổi tên `.csv` |
| `sales/sync-gsheet/` (+ `master/`, `daily/`) | Sheet không tồn tại · mất credential · timeout · chạy 2 lần đồng thời (idempotent?) |
| `sync-gsheet/status/`, `daily/status/` | Poll khi không có job đang chạy · khi job fail |

**Tiêu chí đạt:** không có case nào trả 500; import lỗi phải rollback nguyên vẹn, không để dữ liệu nửa vời.

### F-04 · Luồng 4: KPI & Thống kê (P1)
- `/kpi-dashboard/` và `/statistics/`: số liệu khớp `api_sales_kpi`.
- Đối chiếu thủ công ≥ 3 chỉ số bằng query DB trực tiếp.
- Test biên thời gian: khoảng ngày rỗng, ngày bắt đầu > ngày kết thúc, khách tạo đúng 00:00 hôm nay, mốc chuyển tháng, timezone (`Asia/Ho_Chi_Minh` vs UTC).

**Tiêu chí đạt:** không có ô nào hiện `NaN`, `undefined`, `None`, hoặc chia 0 → phải hiện `0` hoặc `—`.

### F-05 · Trạng thái rỗng & tải (P1)
Với mỗi trang sales, test tài khoản **chưa có dữ liệu nào**:
- Có empty state (dùng `components/empty_state.html`) chứ không phải bảng trắng.
- Có skeleton (`components/skeleton.html`) khi đang tải, không nhảy layout.
- Bảng có phân trang / lazy load khi > 1.000 dòng.

### F-06 · Đồng thời & realtime (P1)
- 2 tab cùng sửa 1 lead → không ghi đè im lặng.
- WebSocket `/ws/` và SSE `api_dashboard/messages/sse/`: ngắt mạng → tự reconnect, không spam request, không leak listener (kiểm bằng Chrome DevTools → Memory).

---

## 3. Phase 2 — Phân quyền & Mã lỗi HTTP

### 🔴 Đã phát hiện sẵn

**A-01 (P0) · Toàn bộ view Sales chỉ có `@login_required`, không kiểm tra `UserRole`/company.**
`core/sales_views.py` — mọi view dùng `@login_required` + `get_object_or_404(SalesCustomer, id=customer_id)` (dòng 316) mà **không lọc theo company/quyền**. `core/sales_models.py` cũng **không có FK `company`**. Hệ quả: bất kỳ user đã login nào — kể cả `noRole@test` hay user của công ty khác — đọc/sửa được toàn bộ hồ sơ khách hàng và lead. Hệ thống đã có RBAC (`UserRole`, `ChannelPermission` trong `core/admin_models.py`, hàm `check_permission` trong `core/admin_views.py:44`) nhưng module Sales chưa dùng.
→ **Việc cần làm:** quyết định Sales là single-tenant (chỉ Mobilecity) hay multi-tenant. Nếu multi-tenant: thêm FK `company` + migration + lọc queryset. Nếu single-tenant: tối thiểu thêm decorator chặn user không thuộc company chủ, và ghi rõ giả định này vào README.

**A-02 (P0) · Không có `handler404` / `handler500` / template `404.html`, `500.html`, `403.html`.**
Grep toàn repo: không có handler nào, không có template lỗi nào. Với `DEBUG=False`, người dùng sẽ thấy trang lỗi trắng mặc định của Django — lộ việc đây là Django, không có nav quay lại, không có thương hiệu.

**A-03 (P0) · Content-Security-Policy để rỗng trong production.**
`chatdash/settings.py:174` đọc `CONTENT_SECURITY_POLICY` từ env, `core/middleware.py:67` chỉ set header nếu chuỗi khác rỗng — nhưng `.env.asa` **không khai báo biến này**. Production hiện chạy không có CSP. Lưu ý khi bật: `base.html` có 5 thẻ `<script>` (1 inline), `sales_dashboard.html` có 4 `onclick=` inline → cần dọn inline hoặc dùng nonce, không thể bật `script-src 'self'` ngay.

### Cần test

### A-04 · Ma trận 403 (P0)
Với **từng** tài khoản ở E-01, gọi mọi route bảng dưới và ghi mã trả về thực tế:

| Route | root | staff | sale_a | sale_b | noRole | anonymous |
|---|---|---|---|---|---|---|
| `/sales/` | 200 | ? | 200 | **?** | **?** | 302→login |
| `/sales/customer/<uuid của company A>/` | 200 | ? | 200 | **403 mong đợi** | **403 mong đợi** | 302 |
| `/sales/lead/<uuid>/` | 200 | ? | 200 | **403 mong đợi** | **403 mong đợi** | 302 |
| `/sales/import-csv/` | 200 | ? | ? | **403** | **403** | 302 |
| `/sales/sync-gsheet/master/` | 200 | ? | ? | **403** | **403** | 302 |
| `/admin-console/` | 200 | ? | **403** | **403** | **403** | 302 |
| `/admin-console/accounts/` | 200 | **403** | **403** | **403** | **403** | 302 |
| `/admin/` (Django admin) | 200 | 200 | **403** | **403** | **403** | 302 |
| `/api_dashboard/sales/kpi/` | 200 | ? | 200 | **?** | **?** | **401 JSON** |

Ô in đậm là nơi tôi dự đoán sẽ **fail** vì A-01. Ghi kết quả thật vào bảng này làm bằng chứng.

### A-05 · Ma trận 404 (P1)
- UUID hợp lệ nhưng không tồn tại → 404 (không 500).
- UUID sai format (`/sales/lead/abc/`) → 404 do URL không match.
- ID của bản ghi đã xoá → 404, không 500.
- URL sai chính tả: `/sale/`, `/sales`, `/sales/customers/` → 404 có trang lỗi thương hiệu.
- Static/media không tồn tại → 404 thuần, không lộ đường dẫn hệ thống.

### A-06 · Các mã còn lại (P1)
| Mã | Case | Tiêu chí đạt |
|---|---|---|
| 401 | Gọi API `api_dashboard/*` không có Bearer/session | JSON `{"ok": false, "error": ...}`, **không phải HTML redirect** |
| 403 CSRF | POST API bỏ header `X-CSRFToken` | JSON `CSRF verification failed` (đã có ở `core/decorators.py:33`) |
| 405 | GET vào endpoint chỉ nhận POST (vd `sales/import-csv/`) | 405, không 500 |
| 429 | Bắn 100 request/phút vào `/login/` và các endpoint có `rate_limit` | 429 + `Retry-After`, thông báo tiếng Việt |
| 413 | Upload CSV > 12MB (`client_max_body_size 12m` trong nginx) | Lỗi rõ ràng, không "connection reset" |
| 500 | Tắt DB / Redis rồi gọi `/sales/` | Trang lỗi thương hiệu, log có `X-Request-ID`, **không lộ traceback** |

### A-07 · Nhất quán kiểu phản hồi (P0)
Quy tắc phải đúng 100%: route `/api_dashboard/**` → **luôn JSON** cho mọi mã lỗi. Route trang → **luôn HTML**. Hiện `@login_required` mặc định redirect 302 sang login cho cả API — cần kiểm và tách riêng, vì fetch() ở frontend sẽ nhận HTML trang login rồi vỡ khi `JSON.parse`.

---

## 4. Phase 3 — Responsive

### 🔴 Đã phát hiện sẵn

**R-01 (P1) · Breakpoint phân tán, không có hệ thống.**
Trong `core/static/css/*.css` có **≥ 17 mốc max-width khác nhau**: 350, 390, 480, 520, 560, 640, 700, 720, 760, 768, 840, 900, 920, 1024, 1180, 1280, 1440 — cộng thêm `min-width: 921/1025/1366`. Có cả `@media(max-width:760px)` (thiếu space) lẫn `@media (max-width: 768px)` cùng tồn tại. Không thể suy luận được hành vi layout ở một chiều rộng bất kỳ.
→ Chuẩn hoá về 4 mốc: `640` (mobile) · `1024` (tablet) · `1280` (laptop) · `1600` (wide), ghi vào 1 file `breakpoints.css` duy nhất.

### Cần test

### R-02 · Ma trận trang × chiều rộng (P0)
Chụp ảnh từng ô. Trang cần test: `/sales/`, `/sales/customer/<id>/`, `/sales/lead/<id>/`, `/customers/`, `/kpi-dashboard/`, `/statistics/`, `/` (inbox), `/login/`.

Chiều rộng: **375 · 390 · 414 · 640 · 768 · 820 · 1024 · 1280 · 1440 · 1920**.

Tiêu chí đạt mỗi ô:
1. **Không scroll ngang toàn trang** (`document.body.scrollWidth <= window.innerWidth`).
2. Bảng dài scroll trong khung riêng có `overflow-x: auto`, header bảng sticky.
3. Không có text bị cắt, không đè chồng, không nút nào bị đẩy ra ngoài viewport.
4. Vùng bấm ≥ 44×44px trên mobile.
5. Font ≥ 14px với nội dung chính (không thu nhỏ để "cho vừa").

### R-03 · Sidebar & shell (P0)
`base.html` đọc `localStorage.araSideCollapsed` trong script inline để set class trước khi render.
- Test: thu gọn sidebar → reload → giữ trạng thái, **không nháy layout (FOUC)**.
- Mobile: mở sidebar → có scrim (`#appScrim`) → bấm ra ngoài đóng được → `Esc` đóng được.
- Sidebar mở trên mobile: nội dung phía sau **không scroll được** (body scroll lock).
- Bàn phím ảo iOS bật lên: composer/input không bị đẩy khỏi màn hình.

### R-04 · Bảng dữ liệu trên mobile (P1)
`sales_dashboard.html` và `sales_customer_detail.html` mỗi trang có 2 `<table>`. Trên 375px, bảng 6+ cột không thể đọc được dạng bảng.
→ Quyết định pattern: chuyển thành card list dưới 640px, hoặc cột ưu tiên + "xem thêm". Ghi rõ vào design system.

### R-05 · Zoom & phóng to (P2)
Zoom trình duyệt 200% ở 1280px → layout vẫn dùng được (yêu cầu WCAG 1.4.4).

---

## 5. Phase 4 — Màu sắc, Design Token, Dark Mode, Contrast

### 🔴 Đã phát hiện sẵn

**C-01 (P1) · Dark mode nửa vời và tự xung đột.**
`base.html:8` khai báo `<meta name="color-scheme" content="light">` (khoá sáng), nhưng `base.css:66-85` lại có `@media (prefers-color-scheme: dark)` ghi đè `--bg`, `--card`, `--border`, `--text`. Toàn bộ CSS chỉ có **4 block dark** trong khi có ~23 file CSS và **141 mã hex hardcode riêng trong `dashboard.css`**. Kết quả trên máy user bật dark mode: nền tối + phần lớn component vẫn màu sáng hardcode → chữ trắng trên nền trắng ở nhiều chỗ.
→ **Quyết định dứt khoát:** (a) bỏ hẳn dark mode — xoá 4 block `prefers-color-scheme` — hoặc (b) làm đủ: token hoá toàn bộ màu, thêm toggle, test từng trang. Không để trạng thái hiện tại lên production.

**C-02 (P1) · 700+ mã hex hardcode ngoài token.**
Đếm theo file: `dashboard.css` 141 · `platform.css` 129 · `config-pages.css` 123 · `chat.css` 102 · `chat-widget.css` 83 · `customer.css` 59 · `operations-hub.css` 56 · `onboarding.css` 54 · `login.css` 46 · `base.css` 45. Token đã định nghĩa tử tế ở `base.css:11-52` (`--primary: #114473`, `--accent: #16625d`, `--success`, `--danger`, `--warning`, `--info`, thang `--space-1..16`, `--radius-*`) nhưng phần lớn CSS không dùng.
→ Đổi thương hiệu hay sửa 1 màu hiện là việc sửa 700 chỗ.

**C-03 (P2) · `sales_dashboard.html` có ~680 dòng CSS inline** (dòng 8–693 trong `<style>`), không nằm trong file cache được, tải lại mỗi lần vào trang.

### Cần test

### C-04 · Contrast WCAG AA (P0)
Kiểm tỉ lệ tương phản bằng axe DevTools hoặc Chrome Lighthouse trên mọi trang sales. Ngưỡng: **4.5:1** cho text thường, **3:1** cho text ≥ 18.66px bold và cho viền component.

Chú ý riêng các token nhiều rủi ro:
- `--text-faint: #8b98a8` trên `--card: #ffffff` → tính lại, khả năng **fail** (≈ 2.9:1).
- `--warning: #a86212` và `--danger: #c2413b` làm màu chữ trên nền trắng → kiểm.
- Badge/chip trạng thái lead (won/lost/dormant): chữ trên nền màu nhạt là chỗ hay fail nhất.

### C-05 · Không truyền đạt bằng màu đơn thuần (P1)
Trạng thái lead, cảnh báo quá hạn, KPI tăng/giảm — phải có **thêm** icon hoặc text, không chỉ đỏ/xanh. Test bằng cách bật filter mô phỏng mù màu (DevTools → Rendering → Emulate vision deficiencies: deuteranopia, protanopia).

### C-06 · Focus ring & bàn phím (P0)
`base.css:52` có `--focus-ring`. Kiểm: Tab qua toàn bộ trang `/sales/` — mọi phần tử tương tác đều thấy rõ vòng focus, thứ tự tab hợp lý, không có bẫy focus trong modal, `skip-link` (đã có ở `base.html:31`) hoạt động.

### C-07 · Ngữ nghĩa màu nhất quán (P2)
Lập bảng: mỗi màu = 1 nghĩa duy nhất toàn hệ thống (vd `--success` chỉ dùng cho "đã chốt/thành công", không dùng làm màu nhấn trang trí). Đối chiếu qua các trang sales, chat, KPI.

### C-08 · Accessibility markup (P1)
Số đếm hiện tại: `sales_dashboard.html` chỉ có **1** thuộc tính `aria-*`, **1** `role=`; `sales_customer_detail.html` (1.403 dòng) có **0 aria, 0 role**; `sales_lead_detail.html` **0 aria**. Cả 3 file có `<table>` nhưng **0 thuộc tính `scope=`**. So sánh: `kpi_dashboard.html` làm tốt hơn (13 aria, 5 scope) → dùng file này làm mẫu.

---

## 6. Phase 5 — Hiệu năng & Production Readiness

### 🔴 Đã phát hiện sẵn

**PF-01 (P0) · nginx không bật gzip/brotli.**
`grep -c gzip deploy/nginx/chatdash.conf deploy/nginx/asa.arar.vn.conf` → **0** cả hai file. Trong khi mỗi trang tải: `platform.css` 90KB + `base.css` 22KB + `workflow-pages.css` 13KB + `components.css` 12KB + `app-shell.css` 9KB + `production-system.css` 9KB + `page-system.css` 6KB + `toast.css` 2KB ≈ **164KB CSS chưa nén** cho mọi trang, chưa tính `extra_css` từng trang (`dashboard.css` thêm 96KB, `customer.css` thêm 25KB).
→ Bật `gzip on` + `gzip_types text/css application/javascript application/json` + `gzip_min_length 1024`. Tiết kiệm ~70-80% ngay.

**PF-02 (P1) · File `.bak` nằm trong `core/static/css/`.**
`base.css.bak.20260521170129` (21KB), `chat.css.bak.20260521170129` (42KB), `dashboard.css.bak.20260521170129` (89KB), `chat-widget.css.bak.20260521174237` (8KB) — tổng ~160KB. `staticfiles/` hiện chưa chứa chúng, nhưng **lần `collectstatic` tới sẽ copy vào và phục vụ công khai** (nginx `location /static/` bắn thẳng ra internet, cache 7 ngày immutable). Xoá trước khi deploy hoặc thêm `--ignore="*.bak*"` vào `collectstatic.sh`.

**PF-03 (P1) · `/sales/` chạy ~15 truy vấn COUNT riêng biệt.**
`core/sales_views.py:144-167, 246-256, 371-372` — mỗi KPI một `.count()`. Với 1.000+ lead, mỗi lần vào dashboard là 15+ round-trip DB.
→ Gộp bằng một `aggregate()` với `Count(..., filter=Q(...))`, hoặc cache 60s.

**PF-04 (P2) · 2 file JS chặn render trong `<head>`** (`app-ui.js`, `api-client.js`) — nhỏ (2KB mỗi file) nên tác động thấp, nhưng nên thêm `defer`.

### Cần test

### PF-05 · Ngân sách hiệu năng (P0)
Lighthouse (mobile throttling, 4G) trên `/sales/` và `/sales/customer/<id>/`:

| Chỉ số | Ngưỡng đạt |
|---|---|
| LCP | < 2.5s |
| CLS | < 0.1 |
| INP | < 200ms |
| TTFB | < 600ms |
| Performance score | ≥ 80 (mobile) |
| Accessibility score | ≥ 95 |
| Best Practices | ≥ 90 |

### PF-06 · Tải nặng (P1)
- `/sales/` với 10.000 lead → thời gian phản hồi < 1s (kiểm bằng Django Debug Toolbar hoặc log `X-Request-ID` + timing).
- Export CSV 10.000 dòng → không timeout nginx (`proxy_read_timeout 120s`), nên chuyển sang background task nếu vượt.
- 20 sale dùng đồng thời → không lock DB, không tràn connection pool.

### PF-07 · Cache & static (P1)
- `location /static/` đã có `Cache-Control: public, max-age=604800, immutable` — nhưng **URL có `?v=...` thủ công** trong `base.html`. `immutable` + query string là kết hợp rủi ro: sửa CSS mà quên đổi `?v=` → user giữ file cũ 7 ngày.
→ Chuyển sang `ManifestStaticFilesStorage` để Django tự hash tên file, bỏ `?v=` thủ công.

### PF-08 · Vận hành (P0)
- `/healthz/` và `/readyz/` trả 200 khi khoẻ, **non-200 khi DB/Redis chết** (kiểm bằng cách tắt Redis).
- Log có `X-Request-ID` xuyên suốt (đã có `RequestIdMiddleware`) → truy được 1 request từ nginx đến DB.
- Có alert khi tỉ lệ 5xx > 1%.
- Backup DB tự động + **đã test restore thật một lần**.
- Kịch bản rollback: deploy fail → quay về version trước trong bao lâu?

---

## 7. Phase 6 — SEO & Metadata

Nguyên tắc: **dashboard nội bộ phải noindex; chỉ trang công khai mới SEO.**

Phân loại route hiện có:
- **Công khai, cần SEO:** `/solution/`, `/terms/`, `/privacy-policy/`, `/data-deletion/`, `/login/`
- **Nội bộ, phải noindex:** `/sales/**`, `/customers/**`, `/kpi-dashboard/`, `/statistics/`, `/admin-console/**`, `/admin/`, `/api_dashboard/**`, `/flowise-*/**`, `/intent-studio/`

### 🔴 Đã phát hiện sẵn

**S-01 (P0) · Không có `robots.txt`, không có `sitemap.xml`.**
Grep toàn repo không thấy route hay file nào. Không có gì ngăn bot crawl `/sales/` (dù cần login, URL vẫn bị index qua referrer/link rò rỉ) và không có gì hướng dẫn bot với trang landing.

**S-02 (P0) · `base.html` không có `<meta name="description">`, không `canonical`, không Open Graph, không Twitter Card.**
Toàn repo chỉ **1 chỗ** có meta description: `core/templates/core/solution_landing.html:8`. Share link lên Facebook/Zalo hiện không có ảnh, không có mô tả.

**S-03 (P1) · Title mặc định là `"Chat Dashboard"`** (`base.html:10`) — không có tên thương hiệu ARARBOT, và bất kỳ trang nào quên override `{% block title %}` sẽ mang title vô nghĩa này.

### Cần làm & kiểm

### S-04 · robots.txt (P0)
```
User-agent: *
Disallow: /sales/
Disallow: /customers/
Disallow: /admin/
Disallow: /admin-console/
Disallow: /api_dashboard/
Disallow: /kpi-dashboard/
Disallow: /statistics/
Disallow: /flowise-logs/
Disallow: /flowise-intents/
Disallow: /intent-studio/
Allow: /solution/
Sitemap: https://asa.arar.vn/sitemap.xml
```
Kiểm: `curl https://asa.arar.vn/robots.txt` → 200, `Content-Type: text/plain`.

### S-05 · Header `X-Robots-Tag` cho trang nội bộ (P0)
robots.txt là gợi ý, không phải rào chắn. Thêm `X-Robots-Tag: noindex, nofollow` cho toàn bộ route nội bộ — làm ở `SecurityHeadersMiddleware` (`core/middleware.py`) theo prefix path, hoặc ở nginx theo `location`.
Kiểm: `curl -I https://asa.arar.vn/sales/ | grep X-Robots-Tag`.

### S-06 · Metadata block trong `base.html` (P0)
Thêm `{% block meta %}` với: `description`, `canonical`, `og:title/description/image/url/type`, `twitter:card`. Ảnh OG 1200×630. Title theo mẫu `{{ page }} · ARARBOT`.
Kiểm: dán URL `/solution/` vào Facebook Sharing Debugger và Zalo → preview hiện đúng.

### S-07 · sitemap.xml (P1)
Dùng `django.contrib.sitemaps`, **chỉ** liệt kê route công khai (S-01 phân loại ở trên). Submit Google Search Console + Bing.

### S-08 · SEO kỹ thuật (P1)
- `lang="vi"` — đã có ở `base.html:3` ✓
- Cấu trúc heading: mỗi trang đúng **1** `<h1>`, không nhảy cấp h2→h4.
- Structured data JSON-LD `Organization` + `SoftwareApplication` cho `/solution/`.
- HTTPS + `SECURE_SSL_REDIRECT` — đã bật trong `.env.asa` ✓
- Chốt 1 dạng URL canonical: `www` hay không `www`, có trailing slash hay không → redirect 301 dạng còn lại.
- Kiểm không có 404 nội bộ: crawl toàn site bằng Screaming Frog hoặc `wget --spider -r`.

---

## 8. Phase 7 — Bảo mật (bổ sung cho Phase 2)

Nền tảng đã khá tốt (`chatdash/settings.py` bắt buộc `DEBUG=False`, `ALLOWED_HOSTS`, `CSRF_TRUSTED_ORIGINS`, HSTS, CORS explicit trong production; CI có `check --deploy`, `bandit`, `pip-audit`). Còn lại cần kiểm:

| ID | Hạng mục | Mức |
|---|---|---|
| SEC-01 | Bật CSP (xem A-03) — dọn inline script/onclick trước | P0 |
| SEC-02 | IDOR: thử đổi UUID trong mọi endpoint `api_dashboard/sales/*` sang ID không thuộc mình (liên quan A-01) | P0 |
| SEC-03 | XSS: nhập `<img src=x onerror=alert(1)>` vào tên khách, ghi chú lead, nội dung activity → kiểm cả trang list, trang detail và CSV export | P0 |
| SEC-04 | CSV injection: import ô bắt đầu bằng `=`, `+`, `-`, `@` → export ra phải được escape | P1 |
| SEC-05 | Rate limit trên các endpoint sales ghi dữ liệu (hiện `rate_limit` có ở `core/decorators.py:124` — kiểm xem sales views có dùng chưa) | P1 |
| SEC-06 | Không lộ secret: `curl` các trang, grep response tìm token/key; kiểm `/api_dashboard/token-status/` | P0 |
| SEC-07 | Session: timeout hợp lý, logout huỷ session thật, đăng nhập chỗ mới không giữ session cũ | P1 |
| SEC-08 | Audit log (`/audit-log/`) ghi được ai đổi trạng thái lead / xoá khách / import file | P1 |
| SEC-09 | Xoá file dev khỏi production image: `test-*.html`, `widget-*demo.html`, `dashboard-test-standalone.html`, `debug_*.py` ở root; kiểm `.dockerignore` đã loại | P1 |
| SEC-10 | Route chỉ có trong DEBUG (`intent-studio-demo/`, `core/urls.py:164`) không tồn tại trên production — `curl` xác nhận 404 | P2 |

---

## 9. Phase 8 — Regression tự động & Sign-off

### T-01 · Test tự động cần bổ sung (P1)
Hiện có `core/test_*.py` (8 file) nhưng **không có test nào cho module sales**. Cần thêm `core/test_sales.py` với tối thiểu:
- Ma trận phân quyền A-04 dưới dạng test (mỗi ô = 1 assert mã status) — đây là lưới an toàn cho A-01.
- Smoke test: mọi route sales trả 200 với user hợp lệ.
- Import CSV: file hợp lệ, file rỗng, file sai cột, file có CSV injection.
- KPI: đối chiếu `api_sales_kpi` với dữ liệu fixture đã biết trước.

### T-02 · Bổ sung CI (P1)
Thêm vào `.github/workflows/ci.yml`: bước `pytest` (đã có `pytest.ini`), và `python manage.py collectstatic --noinput --ignore="*.bak*"` để bắt lỗi static sớm.

### T-03 · Checklist Go-live (P0)
Chỉ deploy khi **toàn bộ** dòng dưới đây được tick:

- [ ] Không còn hạng mục **P0** nào mở
- [ ] `python manage.py check --deploy --fail-level WARNING` sạch trên env production thật
- [ ] Ma trận A-04 (403) đã điền đủ và không có ô nào lệch kỳ vọng
- [ ] Trang 404/403/500 có thương hiệu, đã xem thật với `DEBUG=False`
- [ ] gzip đã bật, xác nhận bằng `curl -H "Accept-Encoding: gzip" -I` trên 1 file CSS
- [ ] File `.bak` đã xoá khỏi `core/static/` và `staticfiles/`
- [ ] Lighthouse mobile trên `/sales/`: Performance ≥ 80, Accessibility ≥ 95
- [ ] Không trang nào scroll ngang ở 375px
- [ ] Quyết định dark mode đã thực hiện (bỏ hoặc làm đủ), không để trạng thái nửa vời
- [ ] `robots.txt` + `X-Robots-Tag` chặn route nội bộ, xác nhận bằng `curl -I`
- [ ] `/healthz/`, `/readyz/` trả non-200 khi phụ thuộc chết (đã test bằng cách tắt Redis)
- [ ] Backup DB đã test **restore** thành công
- [ ] Kịch bản rollback đã diễn tập
- [ ] CSP đã bật hoặc có lý do bằng văn bản để hoãn + ngày cam kết

---

## 10. Mẫu log bug

```
[ID]        F-03 / A-04 / R-02 ...
Mức độ      P0 | P1 | P2
Trang/URL   /sales/customer/<uuid>/
Tài khoản   sale_b@test
Môi trường  staging asa.arar.vn · Chrome 141 · 375×667
Các bước    1. ... 2. ... 3. ...
Kỳ vọng     403 Forbidden với trang lỗi thương hiệu
Thực tế     200 OK, hiển thị đầy đủ hồ sơ khách hàng của company A
Bằng chứng  screenshot + request ID: <X-Request-ID>
File liên quan  core/sales_views.py:316
```

---

## 11. Thứ tự triển khai đề xuất

| Tuần | Việc |
|---|---|
| 1 | Phase 2 (phân quyền + trang lỗi) — A-01, A-02 là rủi ro lớn nhất. Song song: PF-01 gzip, PF-02 xoá `.bak`, S-04/S-05 robots + noindex (đều là việc nhanh, tác động cao) |
| 2 | Phase 1 chức năng (F-01→F-06) + viết `core/test_sales.py` (T-01) |
| 3 | Phase 3 responsive (chuẩn hoá breakpoint R-01, ma trận R-02) + Phase 4 quyết định dark mode (C-01) và contrast (C-04) |
| 4 | Phase 5 hiệu năng (PF-03, PF-05) + Phase 6 SEO còn lại + Phase 7 bảo mật + Go-live checklist |
