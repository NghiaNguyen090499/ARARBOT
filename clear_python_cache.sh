#!/bin/bash

# Script để xóa Python cache (.pyc files) và __pycache__ directories
# Usage: ./clear_python_cache.sh

echo "🧹 Đang xóa Python cache..."

# Tìm và xóa tất cả __pycache__ directories
find . -type d -name "__pycache__" -exec rm -r {} + 2>/dev/null

# Tìm và xóa tất cả .pyc files
find . -type f -name "*.pyc" -delete 2>/dev/null

# Tìm và xóa tất cả .pyo files
find . -type f -name "*.pyo" -delete 2>/dev/null

echo "✅ Đã xóa Python cache!"
echo ""
echo "💡 Bây giờ chạy lại command:"
echo "   python3 manage.py auto_refresh_tokens --send-email"

