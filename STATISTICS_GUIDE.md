# Hướng dẫn sử dụng tính năng Thống kê và Xuất file

## ✨ Tính năng mới

### 1. **Trang Thống kê (Statistics)**
Dashboard phân tích toàn diện với:
- 📊 Biểu đồ cột theo ngày
- 📱 Biểu đồ tròn phân bổ kênh
- 👥 Bảng xếp hạng nhân viên
- 📈 Các chỉ số quan trọng (KPIs)

### 2. **Xuất file Excel**
Export dữ liệu với nhiều tùy chọn:
- 📊 Xuất tất cả hội thoại
- 📅 Lọc theo thời gian (7/30 ngày)
- 📱 Lọc theo kênh (Facebook/Zalo/Web)
- 📋 2 sheets: Hội thoại + Chi tiết tin nhắn

## 🚀 Cách sử dụng

### Xem thống kê

1. **Truy cập trang thống kê**
   - Click nút "📊 Thống kê" trên navbar
   - Hoặc vào: http://127.0.0.1:8000/statistics

2. **Xem các chỉ số**
   - **Tổng hội thoại**: Số lượng hội thoại tổng cộng
   - **Tổng tin nhắn**: Số lượng tin nhắn tổng cộng
   - **Đang hoạt động**: Hội thoại có tin nhắn trong 24h
   - **Chế độ bot**: Số hội thoại bot vs nhân viên

3. **Chọn khoảng thời gian**
   - Dropdown: 7/14/30/90 ngày qua
   - Tự động tải lại với dữ liệu mới

4. **Xem biểu đồ**
   - **Xu hướng theo ngày**: Bar chart hiển thị số tin nhắn mỗi ngày
   - **Phân bổ theo kênh**: Pie chart Facebook/Zalo/Web
   - **Top nhân viên**: Bảng xếp hạng theo số hội thoại

### Xuất file Excel

1. **Xuất tất cả**
   ```
   Click "📊 Xuất tất cả"
   → Tải file: chatdash_export_YYYYMMDD_HHMMSS.xlsx
   ```

2. **Xuất theo thời gian**
   ```
   Click "📅 7 ngày qua" hoặc "📆 30 ngày qua"
   → Chỉ xuất dữ liệu trong khoảng thời gian đó
   ```

3. **Xuất theo kênh**
   ```
   Click "📘 Facebook", "💙 Zalo", hoặc "🌐 Web"
   → Chỉ xuất hội thoại từ kênh đó
   ```

### Cấu trúc file Excel

File xuất ra có 2 sheets:

#### Sheet 1: "Hội thoại"
| STT | Mã phiên | Kênh | Chế độ | Người xử lý | Tin nhắn cuối | Ngày tạo |
|-----|----------|------|--------|-------------|---------------|----------|
| 1 | web:user_abc | Web | bot | - | 23/10/2025 15:30 | 23/10/2025 10:00 |
| 2 | facebook:123 | Facebook | Nhân viên | agent1 | 23/10/2025 14:20 | 22/10/2025 09:15 |

#### Sheet 2: "Chi tiết tin nhắn"
| STT | Mã phiên | Hướng | Loại | Nội dung | Thời gian |
|-----|----------|-------|------|----------|-----------|
| 1 | web:user_abc | Đến | text | Xin chào | 23/10/2025 10:00:15 |
| 2 | web:user_abc | Đi | text | Chào bạn | 23/10/2025 10:00:20 |

**Lưu ý**: Sheet 2 giới hạn 100 conversations đầu tiên để tránh file quá lớn.

## 📊 Các chỉ số thống kê

### KPIs chính

1. **Tổng hội thoại** (`total_conversations`)
   - Tổng số hội thoại từ trước đến nay
   - Badge màu xanh: số hội thoại mới trong khoảng thời gian

2. **Tổng tin nhắn** (`total_messages`)
   - Tổng số tin nhắn từ trước đến nay
   - Badge màu xanh: số tin nhắn mới

3. **Đang hoạt động** (`active_conversations`)
   - Số hội thoại có tin nhắn trong 24h qua
   - Thể hiện mức độ tương tác hiện tại

4. **Chế độ bot** (`mode_stats`)
   - Số hội thoại ở chế độ bot
   - Số hội thoại ở chế độ nhân viên

### Biểu đồ

1. **Xu hướng theo ngày** (`daily_stats`)
   - Biểu đồ cột (bar chart)
   - Hiển thị số tin nhắn mỗi ngày
   - Hover để xem chi tiết
   - Động theo khoảng thời gian chọn

2. **Phân bổ theo kênh** (`channel_stats`)
   - Biểu đồ tròn (pie chart)
   - Facebook: màu xanh dương (#4f46e5)
   - Zalo: màu tím (#8b5cf6)
   - Web: màu tím nhạt (#a78bfa)
   - Legend hiển thị số lượng chi tiết

3. **Top nhân viên** (`top_assignees`)
   - Bảng xếp hạng top 5
   - Hiển thị tên và số hội thoại xử lý
   - Badge số thứ hạng màu gradient

## 🎨 Giao diện

### Thiết kế hiện đại
- ✨ Gradient màu tím đẹp mắt
- 🎯 Animation mượt mà
- 📱 Responsive trên mọi thiết bị
- 💫 Hover effects ấn tượng

### Color scheme
```css
Primary: #4f46e5 (Indigo)
Secondary: #8b5cf6 (Purple)
Accent: #a78bfa (Light Purple)
Success: #10b981 (Green)
Background: #f8fafc (Light Gray)
```

### Components
- **Stat Cards**: 4 thẻ KPI chính
- **Bar Chart**: Biểu đồ cột responsive
- **Pie Chart**: Biểu đồ tròn với gradient
- **Top List**: Danh sách xếp hạng
- **Export Buttons**: Nút export với icon

## 🔧 Customization

### Thay đổi khoảng thời gian mặc định

Trong `views.py`:
```python
days = int(request.GET.get('days', 7))  # Đổi 7 thành số ngày khác
```

### Thay đổi số lượng top assignees

Trong `views.py`:
```python
.order_by('-count')[:5]  # Đổi 5 thành số khác
```

### Thay đổi giới hạn messages trong export

Trong `views.py`:
```python
session_ids = [conv.session_id for conv in conversations[:100]]  # Đổi 100
```

### Thêm màu cho biểu đồ

Trong `statistics.html`:
```css
.bar {
    background: linear-gradient(180deg, #your-color1, #your-color2);
}
```

## 📱 Responsive Design

### Desktop (>1024px)
- Grid 4 cột cho stat cards
- Biểu đồ tròn ngang
- Export buttons inline

### Tablet (768px - 1024px)
- Grid 2 cột cho stat cards
- Biểu đồ tròn thu nhỏ
- Export buttons wrap

### Mobile (<768px)
- Grid 1 cột
- Biểu đồ tròn dọc
- Export buttons full width
- Navbar rút gọn

## ⚠️ Lưu ý quan trọng

### Performance
1. **Dữ liệu lớn**: Nếu có >10,000 conversations, export có thể chậm
2. **Giới hạn**: Sheet 2 giới hạn 100 conversations để tránh quá tải
3. **Cache**: Consider adding cache cho statistics nếu traffic cao

### Bảo mật
1. **Authentication**: Phải đăng nhập mới xem statistics
2. **Authorization**: Consider thêm role-based access
3. **Data**: Không export sensitive data như tokens

### Excel Library
- Cần cài `openpyxl`: `pip install openpyxl`
- Đã có trong `requirements.txt`
- Kiểm tra `EXCEL_AVAILABLE` flag

## 🐛 Troubleshooting

### Lỗi: "Không thể xuất file Excel"
```bash
# Cài đặt openpyxl
pip install openpyxl

# Hoặc
pip install -r requirements.txt
```

### Lỗi: Biểu đồ không hiển thị
- Kiểm tra browser console
- Đảm bảo CSS đã load
- Clear cache và reload

### Lỗi: "Vui lòng đăng nhập"
- Đăng nhập trước khi vào trang statistics
- Session có thể đã hết hạn

### File Excel bị lỗi encoding
- Django tự động xử lý UTF-8
- Mở file bằng Excel 2016+ hoặc LibreOffice

## 🚀 Tính năng tương lai

### Có thể thêm:
- [ ] Chart.js/D3.js cho biểu đồ đẹp hơn
- [ ] Real-time updates với WebSocket
- [ ] Export PDF format
- [ ] Scheduled reports (email tự động)
- [ ] Advanced filters (date range picker)
- [ ] Comparison mode (so sánh 2 khoảng thời gian)
- [ ] Sentiment analysis charts
- [ ] Response time metrics
- [ ] Agent performance dashboard
- [ ] Custom report builder

## 📚 API Endpoints

### Statistics Page
```
GET /statistics?days=7
→ Hiển thị trang thống kê với dữ liệu 7 ngày
```

### Export Conversations
```
GET /export
→ Xuất tất cả hội thoại

GET /export?days=7
→ Xuất hội thoại 7 ngày qua

GET /export?channel=facebook
→ Xuất hội thoại từ Facebook

GET /export?channel=zalo&days=30
→ Xuất hội thoại Zalo trong 30 ngày
```

## 💡 Best Practices

1. **Regular Exports**: Export dữ liệu định kỳ để backup
2. **Monitor KPIs**: Theo dõi active conversations hàng ngày
3. **Team Performance**: Dùng top assignees để đánh giá
4. **Trend Analysis**: Xem daily stats để phát hiện patterns
5. **Channel Mix**: Cân bằng resources theo channel distribution

---

**Version**: 1.0  
**Last Updated**: 23/10/2025  
**Status**: ✅ Production Ready




