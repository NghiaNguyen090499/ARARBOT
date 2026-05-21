#!/bin/bash

# Mobile City Chat Widget - Build Script
# Minify và obfuscate widget code

echo "🚀 Mobile City Widget Build Script"
echo "=================================="
echo ""

# Check if javascript-obfuscator is installed
if ! command -v javascript-obfuscator &> /dev/null; then
    echo "⚠️  javascript-obfuscator chưa được cài đặt"
    echo "📦 Cài đặt bằng: npm install -g javascript-obfuscator"
    echo ""
    read -p "Bạn có muốn cài đặt ngay không? (y/n) " -n 1 -r
    echo ""
    if [[ $REPLY =~ ^[Yy]$ ]]; then
        echo "📦 Đang cài đặt javascript-obfuscator..."
        npm install -g javascript-obfuscator
    else
        echo "❌ Hủy build"
        exit 1
    fi
fi

# Input and output files
INPUT_FILE="core/static/js/mobilecity-widget.min.js"
OUTPUT_FILE="core/static/js/mobilecity-widget.obf.js"

# Check if input file exists
if [ ! -f "$INPUT_FILE" ]; then
    echo "❌ Không tìm thấy file: $INPUT_FILE"
    exit 1
fi

echo "📝 Input file: $INPUT_FILE"
echo "📤 Output file: $OUTPUT_FILE"
echo ""

# Get original file size
ORIGINAL_SIZE=$(wc -c < "$INPUT_FILE" | tr -d ' ')
echo "📊 Kích thước gốc: $(numfmt --to=iec-i --suffix=B $ORIGINAL_SIZE)"
echo ""

# Obfuscate
echo "🔒 Đang obfuscate code..."
javascript-obfuscator "$INPUT_FILE" \
  --output "$OUTPUT_FILE" \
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

# Check if obfuscation succeeded
if [ $? -eq 0 ]; then
    echo "✅ Obfuscate thành công!"
    echo ""
    
    # Get obfuscated file size
    OBF_SIZE=$(wc -c < "$OUTPUT_FILE" | tr -d ' ')
    echo "📊 Kích thước sau obfuscate: $(numfmt --to=iec-i --suffix=B $OBF_SIZE)"
    
    # Calculate percentage increase
    INCREASE=$((($OBF_SIZE - $ORIGINAL_SIZE) * 100 / $ORIGINAL_SIZE))
    echo "📈 Tăng: $INCREASE%"
    echo ""
    
    echo "✨ Build hoàn tất!"
    echo ""
    echo "📝 Sử dụng file đã obfuscate:"
    echo "<script src=\"/static/js/mobilecity-widget.obf.js\" async></script>"
else
    echo "❌ Obfuscate thất bại!"
    exit 1
fi












