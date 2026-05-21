# Hướng dẫn Mã hóa JavaScript Widget

## 📚 Mục lục
1. [Tổng quan](#tổng-quan)
2. [Cách 1: JavaScript Obfuscator (Khuyến nghị)](#cách-1-javascript-obfuscator)
3. [Cách 2: UglifyJS](#cách-2-uglifyjs)
4. [Cách 3: Terser](#cách-3-terser)
5. [Cách 4: Online Tools](#cách-4-online-tools)
6. [So sánh các phương pháp](#so-sánh)
7. [Best Practices](#best-practices)

---

## 🎯 Tổng quan

### Tại sao cần mã hóa?
- 🔒 **Bảo vệ logic nghiệp vụ**
- 🚫 **Khó đọc và reverse engineer**
- 📦 **Giảm kích thước file**
- 🛡️ **Chống copy code**

### Các cấp độ bảo vệ

| Cấp độ | Minify | Obfuscate | Performance | Bảo mật |
|--------|--------|-----------|-------------|---------|
| 1 - Cơ bản | ✅ | ❌ | 100% | Thấp |
| 2 - Trung bình | ✅ | ✅ (Medium) | 95% | Trung bình |
| 3 - Cao | ✅ | ✅ (High) | 85% | Cao |
| 4 - Rất cao | ✅ | ✅ (Very High) | 70% | Rất cao |

---

## 🔧 Cách 1: JavaScript Obfuscator (Khuyến nghị)

### Cài đặt

```bash
# Global install
npm install -g javascript-obfuscator

# Hoặc local trong project
npm install --save-dev javascript-obfuscator
```

### Sử dụng cơ bản

```bash
# Mã hóa file đơn giản
javascript-obfuscator mobilecity-widget.min.js --output mobilecity-widget.obf.js

# Với options tùy chỉnh
javascript-obfuscator mobilecity-widget.min.js \
  --output mobilecity-widget.obf.js \
  --compact true \
  --control-flow-flattening true \
  --dead-code-injection true \
  --string-array true \
  --string-array-encoding 'base64'
```

### Config file (obfuscator.config.json)

```json
{
  "compact": true,
  "controlFlowFlattening": true,
  "controlFlowFlatteningThreshold": 0.75,
  "deadCodeInjection": true,
  "deadCodeInjectionThreshold": 0.4,
  "debugProtection": false,
  "debugProtectionInterval": 0,
  "disableConsoleOutput": false,
  "identifierNamesGenerator": "hexadecimal",
  "log": false,
  "numbersToExpressions": true,
  "renameGlobals": false,
  "selfDefending": true,
  "simplify": true,
  "splitStrings": true,
  "splitStringsChunkLength": 10,
  "stringArray": true,
  "stringArrayCallsTransform": true,
  "stringArrayCallsTransformThreshold": 0.75,
  "stringArrayEncoding": ["base64"],
  "stringArrayIndexShift": true,
  "stringArrayRotate": true,
  "stringArrayShuffle": true,
  "stringArrayWrappersCount": 2,
  "stringArrayWrappersChainedCalls": true,
  "stringArrayWrappersParametersMaxCount": 4,
  "stringArrayWrappersType": "function",
  "stringArrayThreshold": 0.75,
  "transformObjectKeys": true,
  "unicodeEscapeSequence": false
}
```

### Sử dụng config file

```bash
javascript-obfuscator mobilecity-widget.min.js \
  --output mobilecity-widget.obf.js \
  --config obfuscator.config.json
```

### Node.js Script

Tạo file `obfuscate.js`:

```javascript
const JavaScriptObfuscator = require('javascript-obfuscator');
const fs = require('fs');

// Đọc file gốc
const sourceCode = fs.readFileSync('core/static/js/mobilecity-widget.min.js', 'utf8');

// Options
const options = {
  compact: true,
  controlFlowFlattening: true,
  controlFlowFlatteningThreshold: 0.75,
  deadCodeInjection: true,
  deadCodeInjectionThreshold: 0.4,
  stringArray: true,
  stringArrayEncoding: ['base64'],
  stringArrayThreshold: 0.75,
  selfDefending: true,
  transformObjectKeys: true,
};

// Obfuscate
const obfuscationResult = JavaScriptObfuscator.obfuscate(sourceCode, options);

// Lưu file
fs.writeFileSync('core/static/js/mobilecity-widget.obf.js', obfuscationResult.getObfuscatedCode());

console.log('✅ Obfuscation complete!');
console.log('📁 Output: core/static/js/mobilecity-widget.obf.js');
```

Chạy:
```bash
node obfuscate.js
```

---

## 🔧 Cách 2: UglifyJS

### Cài đặt

```bash
npm install -g uglify-js
```

### Sử dụng

```bash
# Basic minify
uglifyjs mobilecity-widget.min.js -o mobilecity-widget.obf.js

# Với compression và mangling
uglifyjs mobilecity-widget.min.js \
  -o mobilecity-widget.obf.js \
  --compress \
  --mangle \
  --mangle-props

# Advanced options
uglifyjs mobilecity-widget.min.js \
  -o mobilecity-widget.obf.js \
  --compress passes=3,drop_console=true,dead_code=true \
  --mangle toplevel=true \
  --mangle-props regex=/^_/
```

---

## 🔧 Cách 3: Terser (Modern)

### Cài đặt

```bash
npm install -g terser
```

### Sử dụng

```bash
# Basic
terser mobilecity-widget.min.js -o mobilecity-widget.obf.js

# Advanced
terser mobilecity-widget.min.js \
  -o mobilecity-widget.obf.js \
  --compress \
  --mangle \
  --mangle-props \
  --toplevel
```

### Config file (terser.config.json)

```json
{
  "compress": {
    "dead_code": true,
    "drop_console": false,
    "drop_debugger": true,
    "keep_classnames": false,
    "keep_fnames": false,
    "passes": 3
  },
  "mangle": {
    "toplevel": true,
    "keep_classnames": false,
    "keep_fnames": false
  },
  "format": {
    "comments": false
  }
}
```

---

## 🌐 Cách 4: Online Tools

### 1. ObfuscatorIO (Khuyến nghị)
**URL**: https://obfuscator.io/

**Cách dùng**:
1. Truy cập https://obfuscator.io/
2. Copy nội dung `mobilecity-widget.min.js`
3. Paste vào ô bên trái
4. Chọn options:
   - String Array: ✅
   - String Array Encoding: Base64
   - Dead Code Injection: ✅
   - Control Flow Flattening: ✅
5. Click "Obfuscate"
6. Copy code đã mã hóa
7. Lưu vào `mobilecity-widget.obf.js`

**Settings khuyến nghị**:
```
- Compact: true
- Control Flow Flattening: true (0.75)
- Dead Code Injection: true (0.4)
- String Array: true
- String Array Encoding: base64
- Self Defending: true
- Transform Object Keys: true
```

### 2. JSObfuscate
**URL**: https://jsobfuscate.com/

### 3. BeautifyTools
**URL**: https://beautifytools.com/javascript-obfuscator.php

---

## 📊 So sánh các phương pháp

### Performance Impact

| Tool | File Size | Speed | Protection Level |
|------|-----------|-------|------------------|
| Original | 100% | 100% | 0% |
| Minify (Terser) | 70% | 98% | 20% |
| Obfuscate (Medium) | 150% | 90% | 60% |
| Obfuscate (High) | 200% | 75% | 85% |
| Obfuscate (Very High) | 250% | 60% | 95% |

### Khi nào dùng gì?

| Scenario | Recommendation |
|----------|----------------|
| Development | Không mã hóa |
| Testing | Minify only |
| Production (Public) | Obfuscate Medium |
| Production (Sensitive) | Obfuscate High |
| Enterprise/Commercial | Obfuscate Very High |

---

## 🎯 Workflow hoàn chỉnh

### Script tự động (package.json)

```json
{
  "scripts": {
    "build": "npm run minify && npm run obfuscate",
    "minify": "terser core/static/js/mobilecity-widget.js -o core/static/js/mobilecity-widget.min.js",
    "obfuscate": "node obfuscate.js",
    "obfuscate:high": "javascript-obfuscator core/static/js/mobilecity-widget.min.js --output core/static/js/mobilecity-widget.obf.js --config obfuscator.high.json",
    "obfuscate:medium": "javascript-obfuscator core/static/js/mobilecity-widget.min.js --output core/static/js/mobilecity-widget.obf.js --config obfuscator.medium.json"
  }
}
```

### Build script hoàn chỉnh (build.js)

```javascript
const JavaScriptObfuscator = require('javascript-obfuscator');
const fs = require('fs');
const path = require('path');

console.log('🚀 Building Mobile City Widget...\n');

// Paths
const SOURCE = 'core/static/js/mobilecity-widget.js';
const MIN = 'core/static/js/mobilecity-widget.min.js';
const OBF = 'core/static/js/mobilecity-widget.obf.js';

// Step 1: Minify with Terser
console.log('1️⃣ Minifying...');
const { exec } = require('child_process');
exec(`terser ${SOURCE} -o ${MIN} --compress --mangle`, (error) => {
  if (error) {
    console.error('❌ Minify error:', error);
    return;
  }
  console.log('✅ Minified!');
  
  // Step 2: Obfuscate
  console.log('\n2️⃣ Obfuscating...');
  const code = fs.readFileSync(MIN, 'utf8');
  
  const result = JavaScriptObfuscator.obfuscate(code, {
    compact: true,
    controlFlowFlattening: true,
    controlFlowFlatteningThreshold: 0.75,
    deadCodeInjection: true,
    deadCodeInjectionThreshold: 0.4,
    stringArray: true,
    stringArrayEncoding: ['base64'],
    stringArrayThreshold: 0.75,
    selfDefending: true,
    transformObjectKeys: true,
  });
  
  fs.writeFileSync(OBF, result.getObfuscatedCode());
  console.log('✅ Obfuscated!');
  
  // Step 3: Stats
  console.log('\n📊 Stats:');
  const sourceSize = fs.statSync(SOURCE).size;
  const minSize = fs.statSync(MIN).size;
  const obfSize = fs.statSync(OBF).size;
  
  console.log(`Original:    ${(sourceSize / 1024).toFixed(2)} KB`);
  console.log(`Minified:    ${(minSize / 1024).toFixed(2)} KB (${((minSize / sourceSize) * 100).toFixed(1)}%)`);
  console.log(`Obfuscated:  ${(obfSize / 1024).toFixed(2)} KB (${((obfSize / sourceSize) * 100).toFixed(1)}%)`);
  
  console.log('\n✅ Build complete!');
});
```

Chạy:
```bash
node build.js
```

---

## 🛡️ Best Practices

### 1. Giữ source code gốc
```
core/static/js/
├── mobilecity-widget.js        ← Source (development)
├── mobilecity-widget.min.js    ← Minified (testing)
└── mobilecity-widget.obf.js    ← Obfuscated (production)
```

### 2. Git ignore
```gitignore
# .gitignore
core/static/js/*.obf.js
core/static/js/*.min.js
```

### 3. Version control
```javascript
// Thêm vào đầu file obfuscated
/**
 * Mobile City Widget - Obfuscated
 * Version: 1.1.0
 * Build: 2025-10-23T15:30:00Z
 * DO NOT EDIT THIS FILE
 */
```

### 4. Testing
```bash
# Test minified version
npm run test:min

# Test obfuscated version
npm run test:obf
```

### 5. Source maps (Optional)
```bash
# Tạo source map để debug
javascript-obfuscator input.js --output output.js --source-map true
```

---

## ⚠️ Lưu ý quan trọng

### Performance
- ⚠️ File obfuscated lớn hơn 50-150%
- ⚠️ Tốc độ chạy chậm hơn 5-30%
- ✅ Cân nhắc trade-off giữa bảo mật và performance

### Debugging
- ❌ Rất khó debug file obfuscated
- ✅ Giữ source map cho development
- ✅ Chỉ dùng obfuscated cho production

### Legal
- ⚠️ Obfuscation không phải encryption
- ⚠️ Vẫn có thể reverse engineer
- ✅ Kết hợp với legal protection (license, terms)

### Browser Compatibility
- ✅ Test trên tất cả browsers
- ✅ Check console errors
- ✅ Verify tất cả features hoạt động

---

## 🎯 Quy trình Production

### Bước 1: Development
```javascript
// mobilecity-widget.js
// Code dễ đọc, có comments
```

### Bước 2: Testing
```bash
# Minify
npm run minify
# Test
npm test
```

### Bước 3: Production
```bash
# Obfuscate
npm run obfuscate:high
# Verify
npm run verify
```

### Bước 4: Deploy
```bash
# Deploy obfuscated version
cp core/static/js/mobilecity-widget.obf.js /var/www/static/js/
```

### Bước 5: Update HTML
```html
<!-- Development -->
<script src="/static/js/mobilecity-widget.js"></script>

<!-- Testing -->
<script src="/static/js/mobilecity-widget.min.js"></script>

<!-- Production -->
<script src="/static/js/mobilecity-widget.obf.js"></script>
```

---

## 🔍 Kiểm tra kết quả

### Trước mã hóa
```javascript
function sendMessage(text) {
  console.log('Sending:', text);
  return fetch(API_URL, {
    method: 'POST',
    body: JSON.stringify({ text })
  });
}
```

### Sau mã hóa (Medium)
```javascript
function _0x1a2b(c,d){return fetch(_0x3c4d,{method:'POST',body:JSON[_0x5e6f]({text:c})});}
```

### Sau mã hóa (High)
```javascript
var _0xa1b2c3=function(){var _0xd4e5f6=!![];return function(_0x7g8h9i,_0x0j1k2l){var _0x3m4n5o=_0xd4e5f6?function(){if(_0x0j1k2l){var _0x6p7q8r=_0x0j1k2l['apply'](_0x7g8h9i,arguments);return _0x0j1k2l=null,_0x6p7q8r;}}:function(){};return _0xd4e5f6=![],_0x3m4n5o;};}();
```

---

## 📚 Resources

### Documentation
- [JavaScript Obfuscator](https://github.com/javascript-obfuscator/javascript-obfuscator)
- [Terser](https://terser.org/)
- [UglifyJS](https://github.com/mishoo/UglifyJS)

### Tools
- [ObfuscatorIO](https://obfuscator.io/)
- [JScrambler](https://jscrambler.com/) (Commercial)
- [Closure Compiler](https://developers.google.com/closure/compiler)

### Learning
- [JavaScript Obfuscation Techniques](https://www.youtube.com/watch?v=...)
- [Code Protection Best Practices](https://...)

---

## ✅ Quick Start

### Cách nhanh nhất

```bash
# 1. Install
npm install -g javascript-obfuscator

# 2. Obfuscate
cd D:\Server_moi\chatdash
javascript-obfuscator \
  core/static/js/mobilecity-widget.min.js \
  --output core/static/js/mobilecity-widget.obf.js \
  --compact true \
  --control-flow-flattening true \
  --dead-code-injection true \
  --string-array true \
  --string-array-encoding base64 \
  --self-defending true

# 3. Update HTML
# Đổi từ mobilecity-widget.min.js → mobilecity-widget.obf.js

# 4. Test
http://127.0.0.1:8000/template-message
```

**Done!** Widget của bạn đã được mã hóa! 🎉

---

**Version**: 1.0  
**Last Updated**: 23/10/2025  
**Author**: ChatDash Team




