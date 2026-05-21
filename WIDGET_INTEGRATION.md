# Mobile City Chat Widget - Hướng dẫn nhúng

## 📦 Giới thiệu

Widget chat có thể nhúng vào bất kỳ website nào chỉ với vài dòng code. Widget hỗ trợ:
- ✅ Tích hợp Flowise AI chatbot
- ✅ Kết nối với Dashboard để agent có thể takeover
- ✅ Responsive trên mọi thiết bị
- ✅ Dễ dàng tùy chỉnh giao diện
- ✅ Không conflict với các script khác

---

## 🚀 Cách 1: Nhúng đơn giản (Khuyến nghị)

### Bước 1: Thêm code sau vào trước thẻ `</body>`

```html
<!-- Mobile City Chat Widget -->
<script>
  window.MOBILECITY_CONFIG = {
    // API Configuration
    flowiseUrl: 'https://chat.mobilecity.vn/api/v1/prediction/',
    flowId: '578b97cb-7363-4f31-bfc9-02747e8d0cb5',
    apiToken: 'REQUIRED_FLOWISE_TOKEN_AT_RUNTIME',
    
    // Dashboard Configuration
    dashboardUrl: 'https://your-domain.com/api',
    dashboardToken: 'YOUR_DASHBOARD_TOKEN',
    
    // Widget Settings
    title: 'Trợ lý ảo Mobile City',
    subtitle: 'Trực tuyến • Hãy để tôi được phục vụ bạn',
    position: 'right', // 'right' hoặc 'left'
    channel: 'web',
    enableDashboardSync: true,
  };
</script>
<script src="https://your-domain.com/static/js/embed.js" async></script>
```

### Bước 2: Thay thế các giá trị

- `dashboardUrl`: URL của dashboard backend
- `dashboardToken`: API token của bạn
- `title`: Tiêu đề widget
- `position`: Vị trí hiển thị (`right` hoặc `left`)

---

## 🎨 Cách 2: Nhúng tùy chỉnh (Nâng cao)

### Load trực tiếp script chính

```html
<!-- Load CSS -->
<link rel="stylesheet" href="https://your-domain.com/static/css/chat-widget.css">

<!-- Load JS -->
<script src="https://your-domain.com/static/js/chat-widget.js"></script>

<!-- Khởi tạo widget -->
<script>
  window.initMobileCityWidget({
    flowiseUrl: 'https://chat.mobilecity.vn/api/v1/prediction/',
    flowId: '578b97cb-7363-4f31-bfc9-02747e8d0cb5',
    apiToken: 'YOUR_API_TOKEN',
    dashboardUrl: 'https://your-domain.com/api',
    dashboardToken: 'YOUR_DASHBOARD_TOKEN',
    
    // Tùy chỉnh giao diện
    title: 'Hỗ trợ khách hàng',
    subtitle: 'Chúng tôi luôn sẵn sàng hỗ trợ bạn',
    welcomeMessage: 'Xin chào! Bạn cần hỗ trợ gì?',
    position: 'right',
    
    // Tùy chỉnh hình ảnh toggle button
    toggleImage: 'https://your-domain.com/path/to/image.png',
    
    // Bật/tắt đồng bộ với dashboard
    enableDashboardSync: true,
  });
</script>
```

---

## ⚙️ Các tùy chọn cấu hình

### API Configuration

| Tham số | Mô tả | Mặc định |
|---------|-------|----------|
| `flowiseUrl` | URL Flowise API | `https://chat.mobilecity.vn/api/v1/prediction/` |
| `flowId` | ID của Flow trong Flowise | Required |
| `apiToken` | API Token của Flowise | Required |
| `dashboardUrl` | URL Dashboard API | Required |
| `dashboardToken` | Dashboard API Token | Required |

### Widget Settings

| Tham số | Mô tả | Mặc định |
|---------|-------|----------|
| `title` | Tiêu đề widget | `Trợ lý ảo Mobile City` |
| `subtitle` | Phụ đề | `Trực tuyến • Hãy để tôi được phục vụ bạn` |
| `welcomeMessage` | Tin nhắn chào mừng | `Xin chào! Tôi là trợ lý ảo...` |
| `position` | Vị trí hiển thị | `right` (`right` hoặc `left`) |
| `channel` | Kênh tracking | `web` |
| `toggleImage` | URL hình ảnh toggle button | null |
| `enableDashboardSync` | Bật đồng bộ với dashboard | `true` |

---

## 📝 Ví dụ đầy đủ

### Trang HTML đơn giản

```html
<!DOCTYPE html>
<html lang="vi">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>My Website</title>
</head>
<body>
    <h1>Chào mừng đến với website của tôi</h1>
    <p>Nội dung trang web...</p>
    
    <!-- Mobile City Chat Widget -->
    <script>
      window.MOBILECITY_CONFIG = {
        flowiseUrl: 'https://chat.mobilecity.vn/api/v1/prediction/',
        flowId: '578b97cb-7363-4f31-bfc9-02747e8d0cb5',
        apiToken: 'REQUIRED_FLOWISE_TOKEN_AT_RUNTIME',
        dashboardUrl: 'http://127.0.0.1:8000/api',
        dashboardToken: 'REQUIRED_API_TOKEN_AT_RUNTIME',
        title: 'Hỗ trợ khách hàng',
        position: 'right',
      };
    </script>
    <script src="http://127.0.0.1:8000/static/js/embed.js" async></script>
</body>
</html>
```

### WordPress

Thêm vào file `footer.php` hoặc sử dụng plugin "Insert Headers and Footers":

```html
<!-- Mobile City Chat Widget -->
<script>
  window.MOBILECITY_CONFIG = {
    flowiseUrl: 'https://chat.mobilecity.vn/api/v1/prediction/',
    flowId: '578b97cb-7363-4f31-bfc9-02747e8d0cb5',
    apiToken: 'YOUR_API_TOKEN',
    dashboardUrl: 'https://your-domain.com/api',
    dashboardToken: 'YOUR_DASHBOARD_TOKEN',
  };
</script>
<script src="https://your-domain.com/static/js/embed.js" async></script>
```

### Shopify

Vào **Settings > Checkout** và thêm vào **Additional scripts**:

```html
<script>
  window.MOBILECITY_CONFIG = {
    flowiseUrl: 'https://chat.mobilecity.vn/api/v1/prediction/',
    flowId: '578b97cb-7363-4f31-bfc9-02747e8d0cb5',
    apiToken: 'YOUR_API_TOKEN',
    dashboardUrl: 'https://your-domain.com/api',
    dashboardToken: 'YOUR_DASHBOARD_TOKEN',
  };
</script>
<script src="https://your-domain.com/static/js/embed.js" async></script>
```

---

## 🎯 Tính năng

### 1. Chat với AI Bot
- Khách hàng có thể chat trực tiếp với Flowise AI bot
- Hỗ trợ tự động 24/7

### 2. Agent Takeover
- Agent có thể takeover cuộc hội thoại từ Dashboard
- Khi agent takeover, bot sẽ tự động ngừng phản hồi
- Tin nhắn từ agent hiển thị real-time cho khách hàng

### 3. Lưu lịch sử
- Tất cả tin nhắn được đồng bộ vào Dashboard
- Agent có thể xem toàn bộ lịch sử chat

### 4. Responsive
- Tự động điều chỉnh giao diện trên mobile và desktop
- Hoạt động mượt mà trên mọi thiết bị

---

## 🔧 Xử lý sự cố

### Widget không hiển thị

1. Kiểm tra Console (F12) có lỗi không
2. Đảm bảo script được load sau khi DOM ready
3. Kiểm tra URL của script có đúng không

### Widget không kết nối được

1. Kiểm tra `dashboardUrl` và `dashboardToken` có đúng không
2. Kiểm tra CORS settings trên backend
3. Kiểm tra API có hoạt động không

### Tin nhắn bị duplicate

- Widget đã có cơ chế chống duplicate tự động
- Nếu vẫn bị, kiểm tra không load script 2 lần

---

## 📞 Hỗ trợ

Nếu cần hỗ trợ, vui lòng liên hệ:
- Email: support@mobilecity.vn
- Hotline: 1900-xxxx

---

## 📄 License

Copyright © 2025 Mobile City. All rights reserved.


