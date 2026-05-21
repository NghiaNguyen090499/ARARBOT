# 🔨 Build Widget - Hướng dẫn

## Lỗi encoding trong PowerShell?

Nếu gặp lỗi encoding khi chạy `build-widget.ps1`, hãy sử dụng version đơn giản:

```powershell
.\build-widget-simple.ps1
```

---

## Cách sử dụng

### Windows (PowerShell)

**Option 1: Simple version (Recommended)**
```powershell
.\build-widget-simple.ps1
```

**Option 2: Vietnamese version**
```powershell
.\build-widget.ps1
```

### Linux/Mac (Bash)

```bash
chmod +x build-widget.sh
./build-widget.sh
```

---

## Yêu cầu

1. **Node.js và npm** đã được cài đặt
2. **javascript-obfuscator** (script sẽ tự động cài nếu chưa có)

### Cài đặt thủ công javascript-obfuscator

```bash
npm install -g javascript-obfuscator
```

---

## Kết quả

Sau khi chạy script, bạn sẽ có:

- **Input**: `core/static/js/mobilecity-widget.min.js` (~20KB)
- **Output**: `core/static/js/mobilecity-widget.obf.js` (~45KB)

---

## Sử dụng file đã obfuscate

Thay đổi từ:
```html
<script src="/static/js/mobilecity-widget.min.js" async></script>
```

Thành:
```html
<script src="/static/js/mobilecity-widget.obf.js" async></script>
```

---

## Troubleshooting

### Lỗi: "File not found"

Đảm bảo bạn đang chạy script từ thư mục root của project:

```powershell
cd D:\Server_moi\chatdash
.\build-widget-simple.ps1
```

### Lỗi: "javascript-obfuscator not found"

Cài đặt thủ công:

```powershell
npm install -g javascript-obfuscator
```

### Lỗi encoding trong PowerShell

Sử dụng file simple version:

```powershell
.\build-widget-simple.ps1
```

---

## So sánh file size

| File | Size | Mô tả |
|------|------|-------|
| mobilecity-widget.min.js | ~20KB | Minified, dễ đọc |
| mobilecity-widget.obf.js | ~45KB | Obfuscated, khó đọc |
| Sau khi gzip | ~6KB | Trên production server |

---

## Khuyến nghị

- **Development**: Dùng file `.min.js` để dễ debug
- **Production**: Dùng file `.obf.js` để bảo mật code
- **Best practice**: Enable gzip trên server để giảm size xuống ~6KB

---

## Gzip trên server

### Nginx

```nginx
gzip on;
gzip_types text/javascript application/javascript;
gzip_min_length 1000;
```

### Apache

```apache
<IfModule mod_deflate.c>
  AddOutputFilterByType DEFLATE text/javascript application/javascript
</IfModule>
```

---

## Test

Sau khi build, test file:

1. Mở `widget-simple-demo.html`
2. Thay URL script thành file `.obf.js`
3. Test xem widget vẫn hoạt động bình thường

```html
<script src="http://127.0.0.1:8000/static/js/mobilecity-widget.obf.js" async></script>
```

---

## Lưu ý

- File obfuscated sẽ lớn hơn file gốc (~2x)
- Nhưng sau khi gzip, chênh lệch rất nhỏ
- Code sẽ rất khó đọc và reverse engineer
- Performance không bị ảnh hưởng

---

**Made with ❤️ by Mobile City Team**












