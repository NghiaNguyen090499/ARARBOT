# KPI Dashboard Details

Trang dashboard: `/kpi-dashboard/`

View triển khai: `core.views.kpi_dashboard`

## Nguồn dữ liệu chính

- `Conversation`: hội thoại, kênh, thời gian tạo, trạng thái bot/human, escalation.
- `Customer`: hồ sơ khách theo hội thoại, SĐT, nhu cầu, địa chỉ, timestamp thu thập field.
- `SalesLead`: lead sales, trạng thái qualified, full DB, follow-up đầu tiên.
- `ConversationKPIEvent`: event stream cho flagging, escalation, bot miss, lead lifecycle.
- `AIUsageCost`: chi phí AI/API/infra đã chuẩn hóa từ Flowise usage.

## Trạng thái hiển thị

- `Ổn`: KPI đạt ngưỡng đang cấu hình trong dashboard.
- `Cần theo dõi`: có dữ liệu nhưng chưa đạt ngưỡng tốt hoặc thiếu denominator.
- `Rủi ro`: KPI xấu vượt ngưỡng cảnh báo.
- `Theo dõi`: KPI dạng volume/cost chưa đặt ngưỡng tốt/xấu tuyệt đối.

## KPI 1. Tổng số hội thoại

Định nghĩa: tổng số `Conversation` trong kỳ lọc.

Công thức:

```sql
COUNT(conversations.id)
WHERE conversations.created_at >= window_start
```

Chart: gauge volume 100% để biểu thị đây là base population của kỳ.

Ghi chú: KPI này là denominator chính cho KPI 5, 6, 7, 9, 10.

## KPI 2. Số hội thoại mới hàng ngày

Định nghĩa: số hội thoại tạo từ 00:00 hôm nay theo timezone server.

Công thức:

```sql
COUNT(conversations.id)
WHERE conversations.created_at >= today_start
```

Chart: so sánh số hôm nay với ngày có volume cao nhất trong 30 ngày gần nhất.

## KPI 3. Tổng số lead thu được

Định nghĩa triển khai: lead usable, có SĐT và có nhu cầu. Dashboard tách KPI này khỏi KPI 4 để tránh trùng nghĩa với full DB lead.

Công thức:

```sql
COUNT(DISTINCT sales_leads.id)
WHERE sales_leads.created_at >= window_start
  AND sales_customers.phone <> ''
  AND (
    sales_leads.customer_need_detail <> ''
    OR sales_leads.product_interest_text <> ''
    OR sales_leads.need_type NOT IN ('', 'other')
  )
```

Chart: tỷ trọng usable lead trên tổng lead.

Ghi chú: nếu muốn strict `>=80%` trên 3 field `SĐT, nhu cầu, địa chỉ`, KPI này sẽ gần như trùng KPI 4. Khi đó nên đổi KPI 3 thành `lead có ít nhất 2/3 field` hoặc giữ như hiện tại là `usable lead`.

## KPI 4. Số full DB lead

Định nghĩa: lead đủ cả SĐT, nhu cầu và địa chỉ; hoặc đã có `full_db_at`.

Công thức:

```sql
COUNT(DISTINCT sales_leads.id)
WHERE sales_leads.created_at >= window_start
  AND (
    sales_leads.full_db_at IS NOT NULL
    OR (
      sales_customers.phone <> ''
      AND sales_customers.address <> ''
      AND lead_has_need = TRUE
    )
  )
```

Chart: tỷ trọng full DB lead trên tổng lead.

## KPI 5. Tỷ lệ hội thoại → lead

Định nghĩa: số hội thoại có lead chia cho tổng hội thoại trong kỳ.

Công thức:

```sql
COUNT(DISTINCT sales_leads.conversation_id) / COUNT(conversations.id)
```

Chart: conversion rate.

Ngưỡng hiện tại: tốt từ 20%, cảnh báo từ 5%.

## KPI 6. Tỷ lệ lấy được số điện thoại

Định nghĩa: số hội thoại có `Customer.phone` chia cho tổng hội thoại.

Công thức:

```sql
COUNT(DISTINCT customers.conversation_id WHERE customers.phone <> '')
/ COUNT(conversations.id)
```

Chart: coverage SĐT trên hội thoại.

Ngưỡng hiện tại: tốt từ 60%, cảnh báo từ 30%.

## KPI 7. Tỷ lệ lấy được nhu cầu

Định nghĩa: số hội thoại có `Customer.needs_latest` hoặc `Customer.needs_list` chia cho tổng hội thoại.

Công thức:

```sql
COUNT(DISTINCT customers.conversation_id WHERE needs_latest <> '' OR needs_list <> '[]')
/ COUNT(conversations.id)
```

Chart: coverage nhu cầu trên hội thoại.

Ngưỡng hiện tại: tốt từ 60%, cảnh báo từ 30%.

## KPI 8. Tỷ lệ lead đủ điều kiện chuyển sale

Định nghĩa: lead có `qualified_at` hoặc status nằm trong nhóm qualified trở lên.

Qualified statuses:

```text
qualified, proposal, negotiation, deposit, won
```

Công thức:

```sql
COUNT(sales_leads.id WHERE qualified_at IS NOT NULL OR status IN qualified_statuses)
/ COUNT(sales_leads.id)
```

Chart: tỷ lệ SQL trên tổng lead.

Ngưỡng hiện tại: tốt từ 50%, cảnh báo từ 15%.

## KPI 9. Tỷ lệ hội thoại bị gắn cờ chưa tốt

Định nghĩa: số hội thoại có event `conversation_flagged` chia cho tổng hội thoại.

Công thức:

```sql
COUNT(DISTINCT kpi_events.session_id WHERE event_type = 'conversation_flagged')
/ COUNT(conversations.id)
```

Chart: tỷ lệ lỗi/flag. Đây là KPI inverse, càng thấp càng tốt.

Ngưỡng hiện tại: tốt nếu <=5%, cảnh báo nếu <=15%, rủi ro nếu >15%.

## KPI 10. Tỷ lệ escalation sang người thật

Định nghĩa: số hội thoại đã chuyển human chia cho tổng hội thoại.

Nguồn dữ liệu:

- `Conversation.first_escalated_to_human_at`
- hoặc event `conversation_escalated`

Công thức:

```sql
COUNT(conversations.id WHERE first_escalated_to_human_at IS NOT NULL)
/ COUNT(conversations.id)
```

Chart: tỷ lệ chuyển human. Đây là KPI inverse theo tải vận hành, nhưng vẫn cần đọc kèm chất lượng bot.

Ngưỡng hiện tại: tốt nếu <=15%, cảnh báo nếu <=35%, rủi ro nếu >35%.

## KPI 11. Tỷ lệ bot bỏ sót xin số điện thoại

Định nghĩa: số lần bot đáng lẽ cần hỏi SĐT nhưng không hỏi, chia cho tổng cơ hội cần hỏi SĐT.

Event dùng:

- `phone_should_ask`
- `phone_ask_missed`

Công thức:

```sql
COUNT(kpi_events.id WHERE event_type = 'phone_ask_missed')
/ COUNT(kpi_events.id WHERE event_type IN ('phone_should_ask', 'phone_ask_missed'))
```

Chart: miss rate SĐT. Đây là KPI inverse, càng thấp càng tốt.

Ngưỡng hiện tại: tốt nếu <=5%, cảnh báo nếu <=20%, rủi ro nếu >20%.

## KPI 12. Tỷ lệ bot bỏ sót xin nhu cầu

Định nghĩa: số lần bot đáng lẽ cần hỏi nhu cầu nhưng không hỏi, chia cho tổng cơ hội cần hỏi nhu cầu.

Event dùng:

- `need_should_ask`
- `need_ask_missed`

Công thức:

```sql
COUNT(kpi_events.id WHERE event_type = 'need_ask_missed')
/ COUNT(kpi_events.id WHERE event_type IN ('need_should_ask', 'need_ask_missed'))
```

Chart: miss rate nhu cầu. Đây là KPI inverse, càng thấp càng tốt.

Ngưỡng hiện tại: tốt nếu <=5%, cảnh báo nếu <=20%, rủi ro nếu >20%.

## KPI 13. Thời gian trung bình từ lead đến sale follow-up

Định nghĩa: trung bình thời gian từ `SalesLead.created_at` đến `SalesLead.first_human_touch_at`.

Công thức:

```sql
AVG(sales_leads.first_human_touch_at - sales_leads.created_at)
WHERE first_human_touch_at IS NOT NULL
```

Chart: điểm SLA 4 giờ. Điểm 100 nếu follow-up trung bình <=4 giờ, giảm dần về 0 khi tới 24 giờ.

Ngưỡng trạng thái: tốt nếu <=4 giờ, cần theo dõi nếu <=24 giờ, rủi ro nếu >24 giờ.

## KPI 14. Chi phí trung bình trên mỗi lead

Định nghĩa: tổng chi phí AI/API/infra chia cho tổng lead trong kỳ.

Công thức:

```sql
SUM(ai_usage_cost.total_cost_vnd) / COUNT(sales_leads.id)
```

Chart: chi phí tương đối so với KPI 15 trong cùng kỳ.

Ghi chú: dashboard hiện chưa đặt ngưỡng tốt/xấu tuyệt đối vì cần target business, ví dụ `<= X VND/lead`.

## KPI 15. Chi phí trung bình trên mỗi full DB lead

Định nghĩa: tổng chi phí AI/API/infra chia cho số full DB lead trong kỳ.

Công thức:

```sql
SUM(ai_usage_cost.total_cost_vnd) / COUNT(full_db_leads)
```

Chart: chi phí tương đối so với KPI 14 trong cùng kỳ.

Ghi chú: KPI này thường cao hơn KPI 14. Nên đặt target sau khi có baseline đủ dài, ví dụ 30-90 ngày.
