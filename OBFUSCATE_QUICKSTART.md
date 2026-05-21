# Quick Start - Mã hóa Widget

## 🚀 Cách nhanh nhất (3 bước)

### Bước 1: Cài đặt công cụ

```bash
npm install -g javascript-obfuscator
```

### Bước 2: Chạy script

#### Windows (PowerShell):
```powershell
.\obfuscate.ps1
```

#### Mac/Linux:
```bash
node obfuscate.js
```

#### Hoặc dùng CLI trực tiếp:
```bash
javascript-obfuscator core/static/js/mobilecity-widget.min.js \
  --output core/static/js/mobilecity-widget.obf.js \
  --config obfuscator.config.json
```

### Bước 3: Cập nhật HTML

Mở `core/templates/core/widget-simple-demo.html` và đổi:

```html
<!-- TRƯỚC -->
<script src="/static/js/mobilecity-widget.min.js" async></script>

<!-- SAU -->
<script src="/static/js/mobilecity-widget.obf.js" async></script>
```

**Done!** ✅

---

## 📋 Files cần có

```
D:\Server_moi\chatdash\
├── obfuscate.js              ← Node.js script
├── obfuscate.ps1             ← PowerShell script (Windows)
├── obfuscator.config.json    ← Config file
└── core/static/js/
    ├── mobilecity-widget.js      ← Source (giữ để dev)
    ├── mobilecity-widget.min.js  ← Input
    └── mobilecity-widget.obf.js  ← Output (auto generated)
```

---

## 🎯 Output mong đợi

```
🔐 Mobile City Widget Obfuscator

✅ javascript-obfuscator is ready
📖 Reading: core\static\js\mobilecity-widget.min.js
🔄 Obfuscating...
⚙️  Options:
   - Control Flow Flattening: ✅
   - Dead Code Injection: ✅
   - String Array Encoding: base64
   - Self Defending: ✅

✅ Obfuscation complete!

📊 Statistics:
   Input:  core\static\js\mobilecity-widget.min.js
   Output: core\static\js\mobilecity-widget.obf.js
   Original size:    45.23 KB
   Obfuscated size:  78.45 KB
   Size increase:    73.4%

💡 Next steps:
   1. Test: http://127.0.0.1:8000/template-message
   2. Update HTML to use: mobilecity-widget.obf.js
   3. Verify all features work

🎉 Done!
```

---

## 🔍 Kiểm tra kết quả

### 1. Xem file đã được mã hóa
Mở `core/static/js/mobilecity-widget.obf.js` - code phải khó đọc:

```javascript
var _0x1a2b=['\x77\x69\x6e\x64\x6f\x77','\x4d\x6f\x62\x69\x6c\x65\x43\x69\x74\x79'];
(function(_0x3c4d,_0x5e6f){var _0x7g8h=function(_0x9i0j){...
```

✅ Nếu code như thế này = thành công!

### 2. Test trong browser
```
1. Chạy server: python manage.py runserver
2. Mở: http://127.0.0.1:8000/template-message
3. Click widget ở góc phải
4. Chat thử
5. Tất cả phải hoạt động bình thường!
```

### 3. Check Console (F12)
Không có lỗi JavaScript → OK!

---

## ⚠️ Troubleshooting

### Lỗi: "javascript-obfuscator not found"
```bash
npm install -g javascript-obfuscator
```

### Lỗi: "Input file not found"
Đảm bảo file `core/static/js/mobilecity-widget.min.js` tồn tại.

### Lỗi: "Cannot find module"
```bash
cd D:\Server_moi\chatdash
npm install javascript-obfuscator
```

### Widget không hoạt động sau khi obfuscate
1. Check console có lỗi gì
2. Thử với config nhẹ hơn (giảm threshold)
3. Test lại với file min.js trước

---

## 🔧 Tùy chỉnh mức độ mã hóa

### Low (Nhẹ - Nhanh)
```json
{
  "compact": true,
  "stringArray": true,
  "stringArrayThreshold": 0.5
}
```

### Medium (Cân bằng) ⭐ Khuyến nghị
```json
{
  "compact": true,
  "controlFlowFlattening": true,
  "stringArray": true,
  "stringArrayEncoding": ["base64"]
}
```

### High (Mạnh - Chậm)
```json
{
  "compact": true,
  "controlFlowFlattening": true,
  "controlFlowFlatteningThreshold": 0.75,
  "deadCodeInjection": true,
  "stringArray": true,
  "stringArrayEncoding": ["base64"],
  "selfDefending": true
}
```

Chỉnh sửa `obfuscator.config.json` theo nhu cầu!

---

## 📚 Tài liệu đầy đủ

Xem **OBFUSCATE_GUIDE.md** để:
- Hiểu chi tiết các options
- So sánh các công cụ
- Best practices
- Advanced configurations

---

## 💡 Tips

1. **Luôn giữ file gốc**: `mobilecity-widget.js`
2. **Test trước khi deploy**: Kiểm tra kỹ trên nhiều browsers
3. **Git ignore**: Thêm `*.obf.js` vào `.gitignore`
4. **Version control**: Đánh dấu version trong header
5. **Backup**: Lưu cả file min và obf

---

## 🎯 Production Checklist

- [ ] File `.min.js` đã tồn tại
- [ ] Chạy obfuscate thành công
- [ ] File `.obf.js` được tạo
- [ ] Test widget hoạt động OK
- [ ] Check console không có lỗi
- [ ] Update HTML đúng path
- [ ] Commit code
- [ ] Deploy lên server
- [ ] Test trên production
- [ ] Monitor errors

---

**Need help?** Xem file **OBFUSCATE_GUIDE.md** để biết thêm chi tiết!

🎉 **Happy Obfuscating!**




