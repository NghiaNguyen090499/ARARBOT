# 🚀 Mobile City Chat Widget - Hướng dẫn nhanh

## ✨ Tính năng

- ✅ **AI Chatbot** - Tích hợp Flowise AI, hỗ trợ tự động 24/7
- ✅ **Agent Takeover** - Nhân viên có thể takeover cuộc hội thoại real-time
- ✅ **Dashboard Sync** - Đồng bộ toàn bộ tin nhắn vào Dashboard
- ✅ **Responsive** - Hoạt động mượt mà trên mọi thiết bị
- ✅ **Dễ nhúng** - Chỉ cần 1 đoạn code nhỏ

---

## 📦 Files

```
core/static/
├── js/
│   ├── chat-widget.js    # Widget chính (30KB)
│   └── embed.js           # Script loader (2KB)
└── css/
    └── chat-widget.css   # Styles (15KB)

WIDGET_INTEGRATION.md      # Hướng dẫn chi tiết
widget-demo.html           # File demo
```

---

## 🔥 Nhúng nhanh (30 giây)

### Bước 1: Copy code này vào website (trước `</body>`)

```html
<script>
  window.MOBILECITY_CONFIG = {
    flowiseUrl: 'https://chat.mobilecity.vn/api/v1/prediction/',
    flowId: 'YOUR_FLOW_ID',
    apiToken: 'YOUR_API_TOKEN',
    dashboardUrl: 'https://your-domain.com/api',
    dashboardToken: 'YOUR_DASHBOARD_TOKEN',
  };
</script>
<script src="https://your-domain.com/static/js/embed.js" async></script>
```

### Bước 2: Thay thế các giá trị

- `YOUR_FLOW_ID` - Flow ID từ Flowise
- `YOUR_API_TOKEN` - API Token từ Flowise  
- `dashboardUrl` - URL của Dashboard API
- `YOUR_DASHBOARD_TOKEN` - Token từ Dashboard

### Bước 3: Xong! 🎉

Widget sẽ tự động xuất hiện ở góc dưới bên phải.

---

## 🎨 Tùy chỉnh

```javascript
window.MOBILECITY_CONFIG = {
  // Required
  flowiseUrl: 'https://chat.mobilecity.vn/api/v1/prediction/',
  flowId: 'YOUR_FLOW_ID',
  apiToken: 'YOUR_API_TOKEN',
  dashboardUrl: 'https://your-domain.com/api',
  dashboardToken: 'YOUR_DASHBOARD_TOKEN',
  
  // Optional
  title: 'Hỗ trợ khách hàng',           // Tiêu đề widget
  subtitle: 'Chúng tôi luôn sẵn sàng',  // Phụ đề
  position: 'right',                     // 'right' hoặc 'left'
  welcomeMessage: 'Xin chào!',          // Tin nhắn chào
  toggleImage: 'https://...',           // URL hình toggle
  enableDashboardSync: true,            // Bật/tắt sync
};
```

---

## 📱 Test local

1. Khởi động Django server:
```bash
python manage.py runserver
```

2. Mở file `widget-demo.html` trong browser

3. Click vào nút chat để test

---

## 🌐 Deploy production

### 1. Upload files lên server

```bash
# Copy files vào thư mục static
cp core/static/js/chat-widget.js /path/to/static/js/
cp core/static/js/embed.js /path/to/static/js/
cp core/static/css/chat-widget.css /path/to/static/css/
```

### 2. Collect static files (Django)

```bash
python manage.py collectstatic
```

### 3. Cập nhật URL trong embed script

Sửa file `embed.js`:
```javascript
var baseUrl = config.baseUrl || 'https://your-production-domain.com';
```

### 4. Test trên production

- Mở website production
- Kiểm tra Console (F12) có lỗi không
- Test chat với bot
- Test agent takeover từ Dashboard

---

## 🔧 Troubleshooting

### Widget không hiển thị?

✅ Kiểm tra Console có lỗi không  
✅ Đảm bảo script URL đúng  
✅ Kiểm tra CORS settings

### Không kết nối được Dashboard?

✅ Kiểm tra `dashboardUrl` và token  
✅ Kiểm tra API có hoạt động không  
✅ Kiểm tra CORS cho phép domain của bạn

### Tin nhắn bị duplicate?

✅ Đảm bảo không load script 2 lần  
✅ Clear cache browser (Ctrl+Shift+R)  
✅ Kiểm tra không có conflict với script khác

---

## 📖 Hướng dẫn chi tiết

Xem file [WIDGET_INTEGRATION.md](WIDGET_INTEGRATION.md) để biết:
- Hướng dẫn tích hợp cho WordPress, Shopify
- API reference đầy đủ
- Customization nâng cao
- Best practices

---

## 💡 Ví dụ sử dụng

### Nhúng vào HTML tĩnh

```html
<!DOCTYPE html>
<html>
<body>
    <h1>My Website</h1>
    
    <!-- Widget code ở đây -->
    <script>
      window.MOBILECITY_CONFIG = { ... };
    </script>
    <script src="https://your-domain.com/static/js/embed.js" async></script>
</body>
</html>
```

### Nhúng vào React

```jsx
// App.js
useEffect(() => {
  window.MOBILECITY_CONFIG = {
    flowiseUrl: '...',
    flowId: '...',
    // ...
  };
  
  const script = document.createElement('script');
  script.src = 'https://your-domain.com/static/js/embed.js';
  script.async = true;
  document.body.appendChild(script);
  
  return () => {
    document.body.removeChild(script);
  };
}, []);
```

### Nhúng vào Vue

```vue
<template>
  <div id="app">
    <!-- Your content -->
  </div>
</template>

<script>
export default {
  mounted() {
    window.MOBILECITY_CONFIG = {
      // Config here
    };
    
    const script = document.createElement('script');
    script.src = 'https://your-domain.com/static/js/embed.js';
    script.async = true;
    document.body.appendChild(script);
  }
}
</script>
```

---

## 📞 Hỗ trợ

- 📧 Email: support@mobilecity.vn
- 📱 Hotline: 1900-xxxx
- 💬 Chat: Dùng widget này trên website của chúng tôi! 😄

---

## 📄 License

Copyright © 2025 Mobile City. All rights reserved.












