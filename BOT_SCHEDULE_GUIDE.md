# Bật bot theo giờ

Đặt khung giờ bot tự trả lời khách. Ngoài khung giờ đó bot **không tắt**: AI vẫn
đọc tin và soạn sẵn câu trả lời, nhưng câu đó dừng ở trang **Duyệt tin**
(`/duyet-tin/`) chờ người trực bấm gửi. Tới giờ mở lại, hội thoại tự quay về
chạy tự động.

## Đặt lịch ở đâu

Vào `/facebook/pages/`:

- **Đặt giờ mặc định** (dải trên cùng): lịch dùng chung cho cả workspace.
- **Đặt giờ bot** (trên từng thẻ Page): lịch riêng của Page đó.

Page có lịch riêng thì lịch riêng thắng, kể cả khi workspace đã có lịch mặc
định. Bỏ chọn *Giới hạn giờ bot tự trả lời* ở Page sẽ xoá lịch riêng và trả Page
về lịch mặc định của workspace.

Ô **Khung giờ bot** trên mỗi thẻ Page cho biết hiện đang *Trong giờ*, *Ngoài
giờ*, *Đang tắt* hay *Chưa đặt*; rê chuột vào để xem giờ đóng/mở kế tiếp.

## Các bước đặt lịch

1. Bấm **Đặt giờ bot** (hoặc **Đặt giờ mặc định**) — hộp thoại mở ra.
2. Tích **"Giới hạn giờ bot tự trả lời"**. Chưa tích thì 7 ngày bị ẩn, nghĩa là
   không giới hạn giờ.
3. Bấm một mẫu ở hàng **Chọn nhanh** để điền sẵn cả tuần:

   | Mẫu | Điền vào |
   |---|---|
   | Ca đêm 22:00 – 08:00 | Cả 7 ngày — đêm bot trực, ban ngày người trực duyệt |
   | Giờ hành chính 08:00 – 17:30 | Thứ Hai đến Thứ Sáu |
   | Nghỉ trưa 08:00–12:00, 13:30–17:30 | Thứ Hai đến Thứ Bảy |
   | Cửa hàng 08:00 – 22:00 | Cả 7 ngày |

   Giờ trong mẫu là **giờ bot tự trả lời**, không phải giờ nghỉ.

4. Muốn chỉnh tay: ở từng ngày bấm **+ Thêm khung giờ** rồi nhập giờ bắt đầu và
   giờ kết thúc. Một ngày đặt được nhiều khung.
5. Đặt xong Thứ Hai có thể bấm **"Chép giờ Thứ Hai cho cả tuần"** rồi sửa lại
   Thứ Bảy / Chủ Nhật.
6. Bấm **Lưu khung giờ**. Trang tự tải lại.

Bỏ lịch: mở lại hộp thoại, **bỏ tích** ô "Giới hạn giờ", bấm Lưu.

Vài kiểu nhập hay dùng:

- **Nghỉ trưa**: hai khung trong cùng một ngày, `08:00–12:00` và `13:30–17:30`.
- **Nghỉ cả ngày**: để ngày đó trống, không thêm khung nào.
- **Ca đêm**: `22:00–08:00` — giờ kết thúc nhỏ hơn giờ bắt đầu là tự hiểu vắt
  qua nửa đêm.
- **Trực 24h ngày đó**: `00:00–00:00`.

## Khung giờ phát sinh

Dùng khi cần bot chạy **thêm** vào một ngày cụ thể mà không đụng lịch hằng tuần —
vd chiều nay người trực bận, cho bot tự trả lời 14:30–22:00.

1. Mở **Đặt giờ bot**, kéo xuống phần **Khung giờ phát sinh**.
2. Bấm **+ Thêm khung phát sinh** (mặc định: hôm nay, từ nửa giờ tới đến 22:00),
   sửa ngày/giờ nếu cần, ghi lý do (tuỳ chọn).
3. Bấm **Lưu khung giờ**.

- Chỉ **cộng thêm** giờ bot chạy, không bớt.
- Qua ngày là hết hiệu lực, không lặp lại tuần sau; khung đã xong quá một ngày tự
  biến khỏi danh sách.
- Cùng quy ước với lịch tuần: giờ kết thúc nhỏ hơn giờ bắt đầu là qua đêm.
- Thẻ Page hiện nhãn **+N phát sinh** khi có khung sắp hoặc đang chạy; trong lúc
  khung chạy, dòng trạng thái ghi "Trong giờ (khung phát sinh: lý do)".
- Lịch chỉ có khung phát sinh, không có khung tuần nào, cũng hợp lệ: bình thường
  người trực, riêng những ngày đã đặt thì bot chạy.

## Cách lịch làm việc với các công tắc sẵn có

Ba thứ chồng lên nhau, xét theo thứ tự này:

| Tình huống | Bot tự gửi cho khách? | AI có soạn câu không? |
|---|---|---|
| Công tắc bot **tắt** | Không | Không |
| Chế độ **duyệt tin** bật | Không | Có, vào hàng chờ duyệt |
| **Ngoài khung giờ** | Không | Có, vào hàng chờ duyệt |
| Trong giờ, mọi thứ bật | Có | Có |

Lịch chỉ thu hẹp chứ không bao giờ mở rộng: công tắc bot tắt thì lịch không bật
bot lên được.

## Chế độ hội thoại tự đổi theo giờ

Ngoài giờ, hội thoại đang ở `mode='bot'` được hạ xuống `mode='human'` và mang cờ
`metadata.bot_auto_paused = true`. Tới giờ mở cửa, đúng những hội thoại mang cờ
đó và **chưa có ai nhận** (`assignee` trống) sẽ tự quay lại `mode='bot'`.

Hội thoại mà nhân viên đã tiếp quản thì giữ nguyên — người thật đang nói chuyện
dở với khách, lịch không được cướp lại.

## Hình dạng dữ liệu

Lịch nằm trong `metadata['bot_schedule']` của `FacebookPage` hoặc `Company`:

```json
{
  "enabled": true,
  "timezone": "Asia/Ho_Chi_Minh",
  "windows": {
    "mon": [["08:00", "12:00"], ["13:30", "17:30"]],
    "sat": [["08:00", "12:00"]],
    "sun": []
  },
  "extra": [
    {"date": "2026-10-05", "start": "14:30", "end": "22:00", "note": "Người trực bận"}
  ]
}
```

- Ngày không có khung nào = nghỉ cả ngày.
- `end` nhỏ hơn `start` là khung qua đêm (`22:00` → `02:00`).
- `end` bằng `start` là chạy trọn 24 giờ của ngày đó.
- Giờ được tính theo `timezone` của chính lịch, không theo giờ máy chủ.

## API

```
POST /facebook/pages/<page_id>/schedule/   # lịch riêng của Page
POST /facebook/pages/schedule/             # lịch mặc định của workspace
Content-Type: application/json

{"enabled": true, "windows": {"mon": [["08:00", "17:30"]]}}
```

`{"enabled": false}` xoá lịch ở tầng đó. Lịch bật mà không có khung giờ hợp lệ
nào sẽ bị từ chối với HTTP 400.

## Lưu ý khi vận hành

- **Nháp quá hạn.** Nháp mở quá `DRAFT_REVIEW_EXPIRY_MINUTES` (mặc định 30 phút)
  bị chuyển sang `expired`. Nếu bật lịch qua đêm, gần như toàn bộ nháp buổi tối
  sẽ hiện là quá hạn vào sáng hôm sau. Muốn giữ chúng ở trạng thái chờ duyệt thì
  tăng `DRAFT_REVIEW_EXPIRY_MINUTES` cho hợp với độ dài ca nghỉ.
- **Phạm vi kênh.** Lịch hiện chỉ áp cho Facebook. Zalo và widget web chưa có
  công tắc bot phân tầng nên chưa đọc lịch này.
- **Deploy.** Luồng ngoài giờ có chạy qua Celery (gom ảnh), nên khi deploy phải
  build lại cả `web` lẫn `celery`, không chỉ `web`.
