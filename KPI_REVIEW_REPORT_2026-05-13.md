# Báo cáo review hệ thống KPI ChatDash

Ngày lập báo cáo: 13/05/2026  
Phạm vi: Trang KPI Dashboard `/kpi-dashboard/`, tài liệu Markdown liên quan, mã nguồn tính KPI và dữ liệu aggregate hiện có trong database local.  
Người nhận đề xuất: Ban lãnh đạo / Quản lý vận hành / Quản lý Sales.

---

## 1. Tóm tắt điều hành

Hệ thống KPI ChatDash đã có nền tảng đo lường khá đầy đủ cho bài toán AI Sale Operator: đo volume hội thoại, tỷ lệ tạo lead, chất lượng thu thập thông tin khách hàng, escalation sang người thật, lỗi bot, follow-up của sales và chi phí AI. Dashboard hiện đã có 15 KPI, có drill-down chi tiết, có audit trail sự kiện và có cơ chế backfill/export dữ liệu.

Tuy nhiên, hệ thống hiện mới ở mức "đã có khung đo lường", chưa đủ ổn định để dùng làm nguồn quyết định vận hành cuối cùng nếu chưa xử lý một số vấn đề dữ liệu và quy trình. Các KPI quan trọng như Full DB lead, Qualified lead, Follow-up sales và Chi phí AI đang chưa phản ánh đúng vận hành thực tế hoặc đang thiếu dữ liệu đầu vào.

Kết luận ngắn gọn:

- Điểm mạnh: KPI framework đã rõ ràng, có event stream, có khả năng audit và có backfill dữ liệu.
- Rủi ro chính: dữ liệu sale pipeline chưa được cập nhật đầy đủ; full DB lead bằng 0%; chi phí AI bằng 0đ; flag rate rất cao; một số tên event chưa đồng bộ giữa phần ghi nhận và phần hiển thị.
- Ưu tiên tiếp theo: chuẩn hóa event name, sửa trạng thái "thiếu denominator", cấu hình chi phí AI, bắt buộc sale cập nhật qualified/follow-up, và cải thiện bot thu SĐT/địa chỉ.

---

## 2. Phạm vi review và nguồn tham chiếu

### 2.1. Trang live

Đường dẫn được yêu cầu: `https://chat.mobilecity.vn/kpi-dashboard/`

Kết quả kiểm tra: trang live redirect về `https://chat.mobilecity.vn/login/?next=/kpi-dashboard/`, nên không thể đọc trực tiếp giao diện sau đăng nhập từ môi trường review này.

### 2.2. File và module đã review

Các nguồn chính:

- `KPI_DASHBOARD_DETAILS.md`: tài liệu mô tả 15 KPI, nguồn dữ liệu, công thức và ngưỡng.
- `core/views.py`: view `kpi_dashboard`, nơi tính toán dữ liệu dashboard.
- `core/kpi.py`: helper ghi nhận event/timestamp KPI.
- `core/models.py`: model `ConversationKPIEvent`, `AIUsageCost`.
- `core/sales_models.py`: model `SalesCustomer`, `SalesLead`, `SalesActivity`.
- `core/management/commands/backfill_kpi_events.py`: command backfill KPI event/cost.
- `core/management/commands/export_kpi_data.py`: command xuất dữ liệu KPI ra Excel.
- `core/templates/core/kpi_dashboard.html`: giao diện dashboard KPI.

### 2.3. Kiểm tra kỹ thuật đã chạy

Các lệnh kiểm tra:

```bash
venv/bin/python manage.py check
venv/bin/python manage.py test core.tests.KPIRegressionTests
```

Kết quả:

- Django system check: không phát hiện lỗi.
- KPI regression tests: pass 9/9 test.

Lưu ý: lệnh `python3 manage.py check` ngoài virtualenv lỗi do thiếu PostgreSQL driver `psycopg/psycopg2`, nhưng trong `venv` của dự án thì chạy được.

---

## 3. Hiện trạng hệ thống KPI

### 3.1. Nhóm dữ liệu đang được dùng

Hệ thống đang dùng 5 nhóm dữ liệu chính:

| Nguồn dữ liệu | Vai trò |
|---|---|
| `Conversation` | Hội thoại, kênh, thời gian tạo, trạng thái bot/human, escalation |
| `Customer` | Hồ sơ khách theo hội thoại: SĐT, nhu cầu, địa chỉ, timestamp thu thập |
| `SalesLead` | Lead sales, trạng thái pipeline, qualified, full DB, follow-up |
| `ConversationKPIEvent` | Event stream phục vụ audit: flag, escalation, bot miss, lead lifecycle |
| `AIUsageCost` | Dữ liệu chi phí AI/API/infra đã chuẩn hóa từ Flowise usage |

### 3.2. Snapshot số liệu hiện tại

Nguồn: truy vấn ORM trực tiếp trong môi trường dự án ngày 13/05/2026 UTC.

#### Kỳ 30 ngày gần nhất

| Chỉ số | Giá trị |
|---|---:|
| Hội thoại | 2.422 |
| Lead | 1.060 |
| KPI events | 40.062 |
| Tổng chi phí AI | 0đ |
| Hội thoại tạo lead | 38,36% |
| Tỷ lệ lấy được SĐT | 35,84% |
| Tỷ lệ lấy được nhu cầu | 78,86% |
| Usable lead | 100,00% |
| Full DB lead | 0,00% |
| Qualified lead | 0,00% |
| Hội thoại bị flag | 70,40% |
| Escalation sang người thật | 12,76% |
| Bot bỏ sót xin SĐT | 38,09% |
| Bot bỏ sót xin nhu cầu | 0,00%, nhưng denominator = 0 |
| Lead có human touch | 2 lead |
| Thời gian follow-up trung bình | 164,84 giờ |

#### Toàn bộ dữ liệu

| Chỉ số | Giá trị |
|---|---:|
| Hội thoại | 7.194 |
| Lead | 2.046 |
| KPI events | 54.423 |
| Tổng chi phí AI | 0đ |
| Hội thoại tạo lead | 24,44% |
| Tỷ lệ lấy được SĐT | 28,97% |
| Tỷ lệ lấy được nhu cầu | 73,62% |
| Usable lead | 100,00% |
| Full DB lead | 0,00% |
| Qualified lead | 0,05% |
| Hội thoại bị flag | 53,41% |
| Escalation sang người thật | 9,72% |
| Bot bỏ sót xin SĐT | 38,09% |
| Lead có human touch | 4 lead |
| Thời gian follow-up trung bình | 279,97 giờ |

### 3.3. Top KPI events trong 30 ngày

| Event | Số lượng |
|---|---:|
| `ai_usage_recorded` | 21.914 |
| `need_collected` | 5.813 |
| `conversation_flagged` | 4.577 |
| `phone_collected` | 3.772 |
| `phone_asked` | 1.058 |
| `lead_created` | 1.054 |
| `phone_should_ask` | 790 |
| `phone_ask_missed` | 486 |
| `conversation_escalated` | 309 |
| `need_asked` | 286 |
| `human_followup_first` | 3 |

### 3.4. Top issue flags trong 30 ngày

| Issue flag | Số lượng |
|---|---:|
| `tool_output_missing` | 3.087 |
| `missing_tool_call` | 1.488 |
| `system_error` | 3 |

Nhận định: tỷ lệ flag cao chủ yếu đến từ lỗi liên quan Flowise/tool call, không chỉ là lỗi hội thoại đơn lẻ. Cần ưu tiên kiểm tra pipeline Flowise, tool output và logic phân tích log.

---

## 4. Đánh giá chi tiết 15 KPI

| KPI | Mục tiêu đo | Hiện trạng | Đánh giá |
|---|---|---:|---|
| KPI 1 - Tổng số hội thoại | Volume hội thoại trong kỳ | 2.422 trong 30 ngày | Theo dõi |
| KPI 2 - Hội thoại mới hôm nay | Volume trong ngày | Dashboard có tính từ 00:00 | Theo dõi |
| KPI 3 - Lead thu được | Lead usable có SĐT và nhu cầu | 100% trên lead | Tốt về mặt số liệu, cần kiểm tra định nghĩa |
| KPI 4 - Full DB lead | Lead đủ SĐT, nhu cầu, địa chỉ | 0% | Rủi ro cao |
| KPI 5 - Hội thoại -> lead | Conversion hội thoại sang lead | 38,36% trong 30 ngày | Đạt ngưỡng tốt hiện tại |
| KPI 6 - Lấy được SĐT | Coverage SĐT trên hội thoại | 35,84% | Cần theo dõi |
| KPI 7 - Lấy được nhu cầu | Coverage nhu cầu trên hội thoại | 78,86% | Tốt |
| KPI 8 - Lead đủ điều kiện sale | Qualified lead | 0% | Rủi ro cao |
| KPI 9 - Hội thoại bị flag | Tỷ lệ hội thoại lỗi/chưa tốt | 70,40% | Rủi ro cao |
| KPI 10 - Escalation human | Tải chuyển sang người thật | 12,76% | Đang tốt theo ngưỡng |
| KPI 11 - Bot bỏ sót xin SĐT | Miss rate khi nên hỏi SĐT | 38,09% | Rủi ro cao |
| KPI 12 - Bot bỏ sót xin nhu cầu | Miss rate khi nên hỏi nhu cầu | denominator = 0 | Chưa đủ dữ liệu |
| KPI 13 - Lead -> sale follow-up | SLA sales chạm lead | 2 lead, 164,84 giờ | Rủi ro rất cao |
| KPI 14 - Chi phí / lead | Cost per lead | 0đ | Chưa có dữ liệu chi phí đúng |
| KPI 15 - Chi phí / full DB lead | Cost per full DB lead | 0đ / 0 full DB | Chưa đủ dữ liệu |

---

## 5. Các phát hiện chính

### 5.1. KPI framework đúng hướng nhưng chưa đủ "production-grade"

Tài liệu KPI đã định nghĩa rõ 15 chỉ số và mã nguồn đã triển khai phần lớn công thức. Đây là nền tảng tốt để xây hệ thống quản trị AI Sale Operator. Tuy nhiên, để dashboard trở thành công cụ điều hành, cần đảm bảo dữ liệu đầu vào phát sinh đúng và đầy đủ.

### 5.2. Full DB lead bằng 0% là điểm nghẽn lớn

KPI 4 đang bằng 0 do lead chưa có địa chỉ hoặc chưa được đánh dấu `full_db_at`. Điều này làm KPI 15 không có ý nghĩa và khiến team không đánh giá được chất lượng database lead cuối cùng.

Nguyên nhân có thể:

- Bot chưa có luồng hỏi địa chỉ rõ ràng.
- Sale chưa cập nhật địa chỉ vào `SalesCustomer.address`.
- `mark_full_db_if_ready` chỉ đánh dấu khi đủ SĐT, nhu cầu và địa chỉ.
- Quy trình vận hành chưa bắt buộc hoàn thiện địa chỉ trước khi chuyển/chốt lead.

### 5.3. Qualified lead và follow-up gần như chưa được vận hành

Trong 30 ngày gần nhất, qualified lead = 0% và chỉ có 2 lead có human touch. Điều này cho thấy pipeline sale chưa được cập nhật trên hệ thống hoặc sales đang xử lý ngoài hệ thống.

Ảnh hưởng:

- KPI 8 không phản ánh chất lượng lead thật.
- KPI 13 không đo được SLA sales.
- Không truy được trách nhiệm từ lead -> tư vấn -> báo giá -> chốt đơn.

### 5.4. Flag rate quá cao

Flag rate 70,40% trong 30 ngày là mức rất cao. Hai lỗi chính là:

- `tool_output_missing`
- `missing_tool_call`

Điều này cho thấy cần audit sâu pipeline Flowise/tool thay vì chỉ đọc dashboard KPI như lỗi chất lượng hội thoại thông thường.

### 5.5. Bot còn bỏ sót xin SĐT

KPI 11 đang 38,09%, vượt xa ngưỡng rủi ro hiện tại là trên 20%. Đây là vấn đề trực tiếp ảnh hưởng conversion lead usable và khả năng sales gọi lại.

### 5.6. KPI 12 đang có lỗ hổng diễn giải

Miss rate nhu cầu đang hiển thị 0% nhưng denominator bằng 0, nghĩa là hệ thống không có event `need_should_ask` hoặc `need_ask_missed` trong kỳ. Đây không nên được hiểu là bot đang tốt, mà phải hiểu là "chưa đủ dữ liệu để đánh giá".

### 5.7. Chi phí AI chưa có giá trị thực

Dashboard có 21.914 event `ai_usage_recorded` trong 30 ngày, nhưng `AIUsageCost.total_cost_vnd` đang bằng 0đ. Khả năng cao chưa cấu hình rate token/model hoặc parser chưa lấy được usage metadata/cost.

### 5.8. Có lệch tên event giữa ghi nhận và hiển thị

Một số event được ghi trong `core/kpi.py` khác với event mà dashboard đang tìm trong phần label/evidence:

| Đang ghi nhận | Một số nơi đang tìm |
|---|---|
| `full_db_lead_created` | `full_db_lead` |
| `human_followup_first` | `lead_first_human_touch` |
| `ai_usage_recorded` | `ai_usage_cost_recorded` |

Ảnh hưởng chính là phần evidence/label có thể thiếu hoặc hiển thị không nhất quán, dù chỉ số chính có thể vẫn tính từ bảng nghiệp vụ.

### 5.9. Export KPI cần kiểm tra lại

Command `export_kpi_data.py` mô tả xuất 4 sheet: `conversations`, `sales_leads`, `flowise_logs`, `kpi_events`. File đọc được `kpi_export_20260505_0418.xlsx` chỉ có 3 sheet: `conversations`, `sales_leads`, `flowise_logs`. Cần kiểm tra lại thời điểm export hoặc lỗi ghi sheet `kpi_events`.

File `kpi_export_20260505_0411.xlsx` bị lỗi cấu trúc XLSX, không đọc được bằng `openpyxl`.

---

## 6. Yêu cầu cần chuẩn hóa

### 6.1. Yêu cầu về dữ liệu

1. Mỗi hội thoại cần map ổn định tới `Customer` và nếu có nhu cầu bán hàng thì tạo `SalesLead`.
2. SĐT, nhu cầu, địa chỉ cần có timestamp thu thập lần đầu.
3. Lead phải có trạng thái pipeline rõ ràng: `new`, `contacted`, `qualified`, `proposal`, `negotiation`, `deposit`, `won`, `lost`, `dormant`.
4. Sales phải cập nhật `first_human_touch_at` ngay khi có tương tác đầu tiên.
5. Chi phí AI phải có token/model/provider và đơn giá để tính được CPL.
6. Event KPI phải có naming convention thống nhất.

### 6.2. Yêu cầu về dashboard

1. KPI thiếu denominator phải hiển thị "Chưa đủ dữ liệu" hoặc "Cần theo dõi", không hiển thị tốt giả.
2. Mỗi KPI cần có định nghĩa, công thức, nguồn dữ liệu, evidence gần nhất và owner.
3. Dashboard cần có breakdown theo channel, source intent, store/team và issue flag.
4. KPI cost cần hiển thị rõ "chưa cấu hình chi phí" nếu cost = 0 nhưng có usage.
5. KPI full DB cần có danh sách lead thiếu địa chỉ để xử lý ngay.

### 6.3. Yêu cầu về vận hành sales

1. Lead mới phải có SLA chạm lần đầu, đề xuất <= 4 giờ.
2. Lead chưa được chạm quá SLA cần đưa vào danh sách cảnh báo.
3. Sales phải cập nhật trạng thái sau mỗi tương tác.
4. Lead đủ điều kiện phải được đánh dấu qualified.
5. Lead đã đủ SĐT + nhu cầu + địa chỉ phải được đánh dấu full DB tự động.

### 6.4. Yêu cầu về bot/Flowise

1. Bot phải hỏi SĐT sau số lượt inbound hợp lý nếu khách chưa để lại.
2. Bot phải hỏi rõ nhu cầu/sản phẩm quan tâm.
3. Bot cần có luồng hỏi địa chỉ khi khách đủ điều kiện chuyển sale/giao hàng.
4. Flowise/tool call cần giảm lỗi `tool_output_missing` và `missing_tool_call`.
5. Các lỗi tool phải có log đủ để truy nguyên chatflow/tool nào gây lỗi.

---

## 7. Hướng phát triển đề xuất

### 7.1. Giai đoạn 1 - Sửa độ tin cậy dữ liệu, 1-3 ngày

Mục tiêu: đảm bảo KPI đang hiển thị không gây hiểu nhầm.

Việc cần làm:

1. Chuẩn hóa event name trong một constants file dùng chung.
2. Sửa evidence/label cho các event đang lệch:
   - `full_db_lead_created`
   - `human_followup_first`
   - `ai_usage_recorded`
3. KPI 11/12: nếu denominator = 0 thì state = "Cần theo dõi", không tính là tốt.
4. Cấu hình AI pricing:
   - `AI_COST_VND_PER_1K_INPUT_TOKENS`
   - `AI_COST_VND_PER_1K_OUTPUT_TOKENS`
   - `AI_COST_VND_PER_1K_TOTAL_TOKENS`
   - `AI_INFRA_COST_VND_PER_REQUEST`
5. Kiểm tra lại command export KPI để đảm bảo có đủ sheet `kpi_events`.
6. Thêm test cho KPI 4, 13, 14, 15.

Kết quả kỳ vọng:

- Dashboard không hiển thị sai trạng thái khi thiếu dữ liệu.
- Evidence của KPI đầy đủ hơn.
- Cost KPI bắt đầu có giá trị thật.

### 7.2. Giai đoạn 2 - Chuẩn hóa vận hành sales, 1-2 tuần

Mục tiêu: biến KPI 8 và KPI 13 thành chỉ số điều hành thật.

Việc cần làm:

1. Bắt buộc sales cập nhật trạng thái lead trong hệ thống.
2. Tự động ghi `first_human_touch_at` khi sales nhắn, gọi, tạo activity hoặc đổi trạng thái.
3. Tạo danh sách "Lead chưa được chạm sau 4 giờ".
4. Tạo danh sách "Lead thiếu địa chỉ".
5. Thêm báo cáo theo nhân viên/team/store:
   - số lead nhận
   - số lead chạm đúng SLA
   - số lead qualified
   - số lead won/lost

Kết quả kỳ vọng:

- Qualified lead không còn bằng 0.
- Follow-up SLA đo được thực tế.
- Sales manager có thể dùng dashboard để điều phối.

### 7.3. Giai đoạn 3 - Cải thiện bot và Flowise, 1-2 tuần

Mục tiêu: giảm miss rate SĐT và flag rate.

Việc cần làm:

1. Audit các session có `phone_ask_missed`.
2. Điều chỉnh prompt/tool để bot hỏi SĐT tự nhiên hơn.
3. Thêm safety net khi khách có ý định mua/sửa nhưng chưa để SĐT.
4. Audit các log có `tool_output_missing` và `missing_tool_call`.
5. Gắn issue flag với chatflow/tool cụ thể.

Kết quả kỳ vọng:

- KPI 11 giảm từ 38,09% xuống dưới 20% trước, sau đó dưới 5%.
- KPI 9 giảm mạnh khi lỗi tool được xử lý.

### 7.4. Giai đoạn 4 - KPI kinh doanh và ROI, 1-2 tháng

Mục tiêu: đưa KPI từ "đo hệ thống" sang "đo hiệu quả kinh doanh".

Việc cần làm:

1. Thêm KPI doanh thu:
   - won rate
   - revenue/lead
   - revenue/full DB lead
   - cost/order
   - gross margin estimate
2. So sánh theo cohort:
   - channel
   - source intent
   - campaign
   - store
   - sales owner
3. Scheduled report theo ngày/tuần.
4. Thiết lập target business chính thức cho:
   - CPL
   - cost/full DB lead
   - SLA follow-up
   - conversion to won

---

## 8. Rủi ro nếu không xử lý

| Rủi ro | Tác động |
|---|---|
| Full DB lead = 0 kéo dài | Không đánh giá được chất lượng database khách hàng |
| Qualified/follow-up không được cập nhật | Không đo được hiệu quả sales, không kiểm soát SLA |
| Cost AI = 0 | Không tính được ROI và hiệu quả vận hành AI |
| Flag rate cao | Bot/tool có thể đang lỗi hàng loạt nhưng chưa được xử lý tận gốc |
| Event name lệch | Dashboard có thể thiếu evidence hoặc báo cáo không nhất quán |
| KPI thiếu denominator nhưng hiển thị tốt | Lãnh đạo có thể hiểu sai chất lượng hệ thống |

---

## 9. Kiến nghị quyết định

Đề xuất phê duyệt 3 hướng xử lý ngay:

1. Chuẩn hóa dữ liệu KPI trong vòng 3 ngày để dashboard phản ánh đúng hiện trạng.
2. Bắt buộc sales vận hành lead trên hệ thống để KPI qualified/follow-up có dữ liệu.
3. Ưu tiên sửa Flowise/tool call và bot hỏi SĐT để giảm flag rate và miss rate.

Sau khi hoàn thành giai đoạn 1 và 2, nên dùng dashboard KPI làm báo cáo quản trị hằng tuần. Trước thời điểm đó, dashboard nên được xem là công cụ audit nội bộ, chưa nên dùng đơn lẻ để kết luận hiệu quả kinh doanh.

---

## 10. Phụ lục: Email báo cáo gửi sếp

### Tiêu đề đề xuất

```text
Báo cáo review hệ thống KPI ChatDash - hiện trạng, rủi ro và hướng xử lý
```

### Nội dung email

```text
Kính gửi anh/chị,

Em đã review lại hệ thống KPI ChatDash, bao gồm tài liệu KPI, mã nguồn tính dashboard và số liệu aggregate hiện có trong database.

Kết luận tổng quan: hệ thống đã có nền tảng KPI khá đầy đủ với 15 chỉ số chính, bao phủ từ hội thoại, tạo lead, thu thập SĐT/nhu cầu, escalation, lỗi bot, follow-up sales đến chi phí AI. Tuy nhiên, hiện dashboard vẫn đang ở mức khung đo lường và audit nội bộ, chưa nên dùng làm nguồn kết luận vận hành cuối cùng cho đến khi chuẩn hóa thêm dữ liệu và quy trình.

Một số điểm đáng chú ý trong 30 ngày gần nhất:

- Có 2.422 hội thoại và 1.060 lead.
- Tỷ lệ hội thoại tạo lead đạt 38,36%, đây là điểm tích cực.
- Tỷ lệ lấy được nhu cầu đạt 78,86%, tương đối tốt.
- Tỷ lệ lấy được SĐT mới đạt 35,84%, cần cải thiện.
- Full DB lead đang bằng 0%, chủ yếu do thiếu địa chỉ hoặc chưa ghi nhận full_db_at.
- Qualified lead đang bằng 0%, cho thấy pipeline sales chưa được cập nhật đầy đủ trên hệ thống.
- Chỉ có 2 lead có human touch trong kỳ, SLA trung bình 164,84 giờ, đây là rủi ro lớn về vận hành sales.
- Flag rate đang rất cao, 70,40%, chủ yếu đến từ lỗi tool_output_missing và missing_tool_call.
- Chi phí AI đang ghi nhận 0đ dù có nhiều event usage, cần cấu hình lại đơn giá/token hoặc parser cost.

Em đề xuất xử lý theo 3 nhóm ưu tiên:

1. Trong 1-3 ngày: chuẩn hóa tên event KPI, sửa trạng thái các KPI thiếu dữ liệu, cấu hình chi phí AI và kiểm tra lại export KPI.
2. Trong 1-2 tuần: bắt buộc sales cập nhật trạng thái lead, qualified và follow-up trên hệ thống; bổ sung danh sách lead chưa chạm SLA và lead thiếu địa chỉ.
3. Trong 1-2 tuần tiếp theo: audit Flowise/tool call, giảm lỗi bot và cải thiện luồng hỏi SĐT/địa chỉ.

Kết luận: KPI Dashboard là nền tảng tốt và nên tiếp tục phát triển, nhưng cần ưu tiên sửa độ tin cậy dữ liệu trước khi dùng làm báo cáo quản trị chính thức.

Em gửi kèm file báo cáo chi tiết để anh/chị xem thêm.

Trân trọng,
```

---

## 11. Checklist hành động

| Việc cần làm | Ưu tiên | Owner đề xuất | Trạng thái |
|---|---|---|---|
| Chuẩn hóa event name KPI | Cao | Dev | Chưa làm |
| Sửa KPI thiếu denominator | Cao | Dev | Chưa làm |
| Cấu hình AI cost | Cao | Dev/Ops | Chưa làm |
| Kiểm tra export đủ sheet `kpi_events` | Cao | Dev | Chưa làm |
| Bắt buộc sales cập nhật trạng thái lead | Cao | Sales/Ops | Chưa làm |
| Tạo cảnh báo lead chưa follow-up sau 4 giờ | Cao | Dev/Sales | Chưa làm |
| Tạo danh sách lead thiếu địa chỉ | Cao | Dev/Sales | Chưa làm |
| Audit lỗi `tool_output_missing` | Cao | AI/Flowise | Chưa làm |
| Audit lỗi `missing_tool_call` | Cao | AI/Flowise | Chưa làm |
| Thêm KPI doanh thu/ROI | Trung bình | Product/Dev | Chưa làm |

