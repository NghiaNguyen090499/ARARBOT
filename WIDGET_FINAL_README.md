# 🚀 Mobile City Chat Widget - Hướng dẫn hoàn chỉnh

## 📦 Tổng quan

Widget chat tự động với AI, có thể nhúng vào bất kỳ website nào chỉ với **1 FILE JS DUY NHẤT**.

### ✨ Đặc điểm nổi bật

- ✅ **Self-Contained** - Bao gồm cả CSS và JavaScript trong 1 file
- ✅ **Zero Dependencies** - Không cần thư viện ngoài
- ✅ **Minified & Obfuscated** - Code được bảo mật
- ✅ **AI Chatbot** - Tích hợp Flowise AI
- ✅ **Agent Takeover** - Nhân viên có thể chat trực tiếp
- ✅ **Real-time Sync** - Đồng bộ với Dashboard
- ✅ **100% Responsive** - Hoạt động mượt mà trên mọi thiết bị

---

## 📂 Cấu trúc files

```
chatdash/
├── core/static/js/
│   ├── mobilecity-widget.min.js    # ⭐ FILE CHÍNH (Self-contained)
│   ├── mobilecity-widget.obf.js    # (Sau khi obfuscate)
│   ├── chat-widget.js              # (Version tách riêng - cũ)
│   └── embed.js                    # (Loader - cũ)
│
├── core/static/css/
│   └── chat-widget.css             # (Version tách riêng - cũ)
│
├── widget-simple-demo.html         # Demo sử dụng 1 file
├── widget-demo.html                # Demo sử dụng nhiều files
│
├── build-widget.sh                 # Build script (Linux/Mac)
├── build-widget.ps1                # Build script (Windows)
│
├── EMBED_SIMPLE.md                 # Hướng dẫn nhúng đơn giản
├── WIDGET_INTEGRATION.md           # Hướng dẫn chi tiết
└── WIDGET_FINAL_README.md          # File này
```

---

## 🎯 Cách sử dụng nhanh (30 giây)

### Bước 1: Copy code này vào website (trước `</body>`)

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

### Bước 2: Thay thế config của bạn

- `flowId` - Flow ID từ Flowise
- `apiToken` - API Token từ Flowise
- `dashboardUrl` - URL Dashboard của bạn
- `dashboardToken` - Token từ Dashboard

### Bước 3: Xong! 🎉

Widget sẽ tự động xuất hiện ở góc dưới bên phải.

---

## 🔧 Tùy chỉnh nâng cao

```javascript
window.MOBILECITY_CONFIG = {
  // ===== BẮT BUỘC =====
  flowiseUrl: 'https://chat.mobilecity.vn/api/v1/prediction/',
  flowId: 'YOUR_FLOW_ID',
  apiToken: 'YOUR_API_TOKEN',
  dashboardUrl: 'https://your-domain.com/api',
  dashboardToken: 'YOUR_DASHBOARD_TOKEN',
  
  // ===== TÙY CHỌN =====
  channel: 'web',                      // Kênh tracking
  title: 'Hỗ trợ khách hàng',          // Tiêu đề
  subtitle: 'Chúng tôi luôn sẵn sàng', // Phụ đề
  welcomeMessage: 'Xin chào!',         // Tin nhắn chào
  position: 'right',                   // 'right' hoặc 'left'
  toggleImage: 'https://...',          // URL hình nút chat
  enableDashboardSync: true,           // Bật/tắt sync
};
```

---

## 🔒 Build & Obfuscate (Mã hóa code)

### Cài đặt công cụ

```bash
npm install -g javascript-obfuscator
```

### Linux/Mac

```bash
chmod +x build-widget.sh
./build-widget.sh
```

### Windows (PowerShell)

```powershell
.\build-widget.ps1
```

### Kết quả

- File gốc: `mobilecity-widget.min.js` (~20KB)
- File obfuscated: `mobilecity-widget.obf.js` (~45KB)
- Sau gzip: ~6KB

**Sử dụng file đã obfuscate:**

```html
<script src="/static/js/mobilecity-widget.obf.js" async></script>
```

---

## 📊 So sánh 2 versions

### Version 1: Self-Contained (Khuyến nghị ⭐)

**Ưu điểm:**
- ✅ Chỉ 1 file duy nhất
- ✅ Không cần file CSS riêng
- ✅ Nhúng cực đơn giản
- ✅ Dễ obfuscate
- ✅ Khó bị conflict

**Nhược điểm:**
- ❌ File size lớn hơn một chút (~20KB vs ~15KB)
- ❌ Khó tùy chỉnh CSS sau khi deploy

**Sử dụng:**
```html
<script src="/static/js/mobilecity-widget.min.js" async></script>
```

### Version 2: Separated Files (Cũ)

**Ưu điểm:**
- ✅ File size nhỏ hơn
- ✅ Dễ tùy chỉnh CSS
- ✅ Cache riêng biệt

**Nhược điểm:**
- ❌ Cần 3 files (JS + CSS + Loader)
- ❌ Phức tạp hơn khi nhúng
- ❌ Dễ bị lỗi nếu thiếu file

**Sử dụng:**
```html
<link rel="stylesheet" href="/static/css/chat-widget.css">
<script src="/static/js/chat-widget.js"></script>
<script>window.initMobileCityWidget({ ... });</script>
```

---

## 🌐 Deploy Production

### 1. Upload file

```bash
# Upload lên server
scp core/static/js/mobilecity-widget.min.js user@server:/var/www/static/js/
```

### 2. Enable Gzip (Nginx)

```nginx
# /etc/nginx/nginx.conf
gzip on;
gzip_types text/javascript application/javascript;
gzip_min_length 1000;
gzip_comp_level 6;
```

### 3. Collect static files (Django)

```bash
python manage.py collectstatic
```

### 4. Sử dụng CDN (Optional)

```html
<!-- CloudFlare CDN -->
<script src="https://cdn.your-domain.com/mobilecity-widget.min.js" async></script>
```

---

## 📱 Tích hợp với các platforms

### WordPress

Thêm vào `footer.php`:

```html
<script>
  window.MOBILECITY_CONFIG = { ... };
</script>
<script src="https://your-domain.com/static/js/mobilecity-widget.min.js" async></script>
```

### Shopify

Settings > Checkout > Additional scripts:

```html
<script>
  window.MOBILECITY_CONFIG = { ... };
</script>
<script src="https://your-domain.com/static/js/mobilecity-widget.min.js" async></script>
```

### Google Tag Manager

Tag Type: Custom HTML, Trigger: All Pages:

```html
<script>
  window.MOBILECITY_CONFIG = { ... };
</script>
<script src="https://your-domain.com/static/js/mobilecity-widget.min.js" async></script>
```

### React

```jsx
useEffect(() => {
  window.MOBILECITY_CONFIG = { ... };
  const script = document.createElement('script');
  script.src = 'https://your-domain.com/static/js/mobilecity-widget.min.js';
  script.async = true;
  document.body.appendChild(script);
  
  return () => document.body.removeChild(script);
}, []);
```

### Vue

```vue
<script>
export default {
  mounted() {
    window.MOBILECITY_CONFIG = { ... };
    const script = document.createElement('script');
    script.src = 'https://your-domain.com/static/js/mobilecity-widget.min.js';
    script.async = true;
    document.body.appendChild(script);
  }
}
</script>
```

---

## 🧪 Test

### Test Local

1. Khởi động Django server:
```bash
python manage.py runserver
```

2. Mở file demo:
```
http://127.0.0.1:8000/widget-simple-demo.html
```

3. Test các tính năng:
- ✅ Click vào nút chat
- ✅ Gửi tin nhắn
- ✅ Kiểm tra phản hồi từ bot
- ✅ Test agent takeover từ Dashboard

### Test Production

1. Deploy lên server
2. Mở Console (F12)
3. Kiểm tra errors
4. Test trên nhiều trình duyệt
5. Test trên mobile

---

## 🔧 Troubleshooting

### Widget không hiển thị?

```javascript
// Check trong Console (F12)
console.log(window.MobileCityWidget);
console.log(window.MOBILECITY_CONFIG);

// Check CSS đã load
console.log(document.getElementById('mc-widget-styles'));
```

### CORS Error?

```python
# Django settings.py
CORS_ALLOWED_ORIGINS = [
    "https://your-website.com",
]
```

### Script bị block?

- Đổi tên file thành tên không bị Ad Blocker chặn
- Sử dụng subdomain khác để serve
- Host trên CDN riêng

### Tin nhắn bị duplicate?

- Đảm bảo không load script 2 lần
- Clear cache browser
- Kiểm tra không có conflict với script khác

---

## 📈 Performance Tips

### 1. Lazy Load

```html
<script src="..." async defer></script>
```

### 2. Preconnect DNS

```html
<link rel="preconnect" href="https://chat.mobilecity.vn">
<link rel="preconnect" href="https://your-domain.com">
```

### 3. Resource Hints

```html
<link rel="prefetch" href="/static/js/mobilecity-widget.min.js">
```

### 4. Conditional Loading

```javascript
// Chỉ load trên desktop
if (window.innerWidth > 768) {
  // Load widget
}
```

---

## 📚 Tài liệu chi tiết

- **EMBED_SIMPLE.md** - Hướng dẫn nhúng nhanh
- **WIDGET_INTEGRATION.md** - Tích hợp chi tiết với các platform
- **WIDGET_README.md** - README ngắn gọn

---

## 🎨 Customization

### Override CSS

```html
<style>
  /* Thay đổi màu nút */
  .mc-toggle {
    background: linear-gradient(135deg, #ff6b6b, #ee5a6f) !important;
  }
  
  /* Thay đổi màu tin nhắn */
  .mc-bubble.mc-bot {
    background: #f0f0f0 !important;
    color: #333 !important;
  }
</style>
```

### Custom Toggle Image

```javascript
window.MOBILECITY_CONFIG = {
  // ...
  toggleImage: 'https://your-domain.com/images/chat-icon.png',
};
```

---

## 📞 Hỗ trợ

- 📧 Email: support@mobilecity.vn
- 📱 Hotline: 1900-xxxx
- 💬 Chat: Sử dụng widget này trên website!

---

## 📄 License

Copyright © 2025 Mobile City. All rights reserved.

---

## 🎉 Changelog

### Version 1.0.0 (2025-01-21)

- ✨ First release
- ✅ Self-contained widget
- ✅ AI Chatbot integration
- ✅ Agent takeover
- ✅ Real-time sync
- ✅ Responsive design
- ✅ Build scripts
- ✅ Documentation

---

**Made with ❤️ by Mobile City Team**












