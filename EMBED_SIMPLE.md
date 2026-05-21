# 🚀 Mobile City Chat Widget - Nhúng Đơn Giản (1 File JS)

## ✨ Đặc điểm

- ✅ **1 FILE DUY NHẤT** - Bao gồm cả CSS và JavaScript
- ✅ **Không cần file CSS riêng** - Tất cả được embed trong JS
- ✅ **Nhúng cực đơn giản** - Chỉ cần 1 thẻ `<script>`
- ✅ **Minified & Obfuscated** - Code được nén và khó đọc
- ✅ **Self-contained** - Không phụ thuộc thư viện ngoài

---

## 📦 Cách nhúng (CHỈ 1 DÒNG)

### Cách 1: Auto-init (Đơn giản nhất)

Thêm vào trước thẻ `</body>`:

```html
<script>
  window.MOBILECITY_CONFIG = {
    flowiseUrl: 'https://chat.mobilecity.vn/api/v1/prediction/',
    flowId: '578b97cb-7363-4f31-bfc9-02747e8d0cb5',
    apiToken: 'REQUIRED_FLOWISE_TOKEN_AT_RUNTIME',
    dashboardUrl: 'http://127.0.0.1:8000/api',
    dashboardToken: 'REQUIRED_API_TOKEN_AT_RUNTIME',
  };
</script>
<script src="http://127.0.0.1:8000/static/js/mobilecity-widget.min.js" async></script>
```

### Cách 2: Manual init (Tùy chỉnh nhiều hơn)

```html
<script src="http://127.0.0.1:8000/static/js/mobilecity-widget.min.js"></script>
<script>
  window.initMobileCityWidget({
    flowiseUrl: 'https://chat.mobilecity.vn/api/v1/prediction/',
    flowId: '578b97cb-7363-4f31-bfc9-02747e8d0cb5',
    apiToken: 'YOUR_API_TOKEN',
    dashboardUrl: 'https://your-domain.com/api',
    dashboardToken: 'YOUR_DASHBOARD_TOKEN',
    
    // Tùy chỉnh
    title: 'Hỗ trợ khách hàng',
    subtitle: 'Chúng tôi luôn sẵn sàng',
    position: 'right', // 'right' hoặc 'left'
    enableDashboardSync: true,
  });
</script>
```

---

## 🎯 Ví dụ đầy đủ

```html
<!DOCTYPE html>
<html lang="vi">
<head>
    <meta charset="UTF-8">
    <title>My Website</title>
</head>
<body>
    <h1>Chào mừng đến với website của tôi</h1>
    <p>Nội dung trang web...</p>
    
    <!-- Mobile City Chat Widget - CHỈ 2 THẺ SCRIPT -->
    <script>
      window.MOBILECITY_CONFIG = {
        flowiseUrl: 'https://chat.mobilecity.vn/api/v1/prediction/',
        flowId: '578b97cb-7363-4f31-bfc9-02747e8d0cb5',
        apiToken: 'REQUIRED_FLOWISE_TOKEN_AT_RUNTIME',
        dashboardUrl: 'http://127.0.0.1:8000/api',
        dashboardToken: 'REQUIRED_API_TOKEN_AT_RUNTIME',
      };
    </script>
    <script src="http://127.0.0.1:8000/static/js/mobilecity-widget.min.js" async></script>
</body>
</html>
```

---

## ⚙️ Các tùy chọn cấu hình

```javascript
window.MOBILECITY_CONFIG = {
  // ===== BẮT BUỘC =====
  flowiseUrl: 'https://chat.mobilecity.vn/api/v1/prediction/',
  flowId: 'YOUR_FLOW_ID',              // Flow ID từ Flowise
  apiToken: 'YOUR_API_TOKEN',          // API Token từ Flowise
  dashboardUrl: 'https://your-domain.com/api',
  dashboardToken: 'YOUR_DASHBOARD_TOKEN',
  
  // ===== TÙY CHỌN =====
  channel: 'web',                      // Kênh tracking
  title: 'Trợ lý ảo Mobile City',      // Tiêu đề widget
  subtitle: 'Trực tuyến • Hỗ trợ 24/7', // Phụ đề
  welcomeMessage: 'Xin chào!',         // Tin nhắn chào mừng
  position: 'right',                   // 'right' hoặc 'left'
  toggleImage: null,                   // URL hình ảnh nút chat
  enableDashboardSync: true,           // Bật/tắt đồng bộ
};
```

---

## 🔒 Mã hóa code (Obfuscation)

### Bước 1: Cài đặt JavaScript Obfuscator

```bash
npm install -g javascript-obfuscator
```

### Bước 2: Obfuscate code

```bash
javascript-obfuscator core/static/js/mobilecity-widget.min.js \
  --output core/static/js/mobilecity-widget.obf.js \
  --compact true \
  --control-flow-flattening true \
  --control-flow-flattening-threshold 0.75 \
  --dead-code-injection true \
  --dead-code-injection-threshold 0.4 \
  --debug-protection false \
  --disable-console-output false \
  --identifier-names-generator hexadecimal \
  --rename-globals false \
  --self-defending true \
  --string-array true \
  --string-array-encoding base64 \
  --string-array-threshold 0.75 \
  --unicode-escape-sequence false
```

### Bước 3: Sử dụng file đã obfuscate

```html
<script src="http://127.0.0.1:8000/static/js/mobilecity-widget.obf.js" async></script>
```

---

## 📊 So sánh kích thước file

| Version | Kích thước | Mô tả |
|---------|-----------|-------|
| Original | ~30KB | Code gốc, dễ đọc |
| Minified | ~18KB | Đã minify, khó đọc hơn |
| Obfuscated | ~50KB | Đã obfuscate, rất khó đọc |
| Gzipped | ~6KB | Sau khi gzip trên server |

**Khuyến nghị:** Sử dụng file minified + gzip trên server production

---

## 🌐 Deploy production

### 1. Upload file lên server

```bash
# Upload vào thư mục static
scp core/static/js/mobilecity-widget.min.js user@server:/var/www/static/js/
```

### 2. Bật gzip compression (Nginx)

```nginx
# /etc/nginx/nginx.conf
gzip on;
gzip_types text/javascript application/javascript;
gzip_min_length 1000;
```

### 3. Cập nhật URL trong embed code

```html
<script src="https://your-domain.com/static/js/mobilecity-widget.min.js" async></script>
```

### 4. Enable CDN (Optional)

Sử dụng CloudFlare hoặc CDN khác để cache file JS:

```html
<script src="https://cdn.your-domain.com/mobilecity-widget.min.js" async></script>
```

---

## 🎨 Tùy chỉnh CSS (Nếu cần)

Widget sử dụng CSS inline, nếu muốn override:

```html
<style>
  /* Override widget styles */
  .mc-toggle {
    background: linear-gradient(135deg, #ff6b6b, #ee5a6f) !important;
  }
  
  .mc-bubble.mc-bot {
    background: #f0f0f0 !important;
  }
</style>
```

---

## 📱 Platforms hỗ trợ

### WordPress

Thêm vào file `footer.php` hoặc dùng plugin "Insert Headers and Footers":

```html
<script>
  window.MOBILECITY_CONFIG = { /* config */ };
</script>
<script src="https://your-domain.com/static/js/mobilecity-widget.min.js" async></script>
```

### Shopify

Vào **Settings > Checkout > Additional scripts**:

```html
<script>
  window.MOBILECITY_CONFIG = { /* config */ };
</script>
<script src="https://your-domain.com/static/js/mobilecity-widget.min.js" async></script>
```

### Wix

Vào **Settings > Tracking & Analytics > Custom Code**:

```html
<script>
  window.MOBILECITY_CONFIG = { /* config */ };
</script>
<script src="https://your-domain.com/static/js/mobilecity-widget.min.js" async></script>
```

### Google Tag Manager

Tạo tag mới:
- Tag Type: Custom HTML
- Trigger: All Pages

```html
<script>
  window.MOBILECITY_CONFIG = { /* config */ };
</script>
<script src="https://your-domain.com/static/js/mobilecity-widget.min.js" async></script>
```

---

## 🔧 Troubleshooting

### Widget không hiển thị?

```javascript
// Check trong Console (F12)
console.log(window.MobileCityWidget);
console.log(window.MOBILECITY_CONFIG);
```

### CORS Error?

Đảm bảo backend cho phép domain của bạn:

```python
# settings.py
CORS_ALLOWED_ORIGINS = [
    "https://your-website.com",
]
```

### Script bị block bởi Ad Blocker?

Đổi tên file thành tên khác:

```bash
mv mobilecity-widget.min.js widget-support.min.js
```

---

## 📞 Hỗ trợ

- Email: support@mobilecity.vn
- Hotline: 1900-xxxx

---

## 📄 License

Copyright © 2025 Mobile City. All rights reserved.












