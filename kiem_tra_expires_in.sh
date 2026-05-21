#!/bin/bash

# Script để kiểm tra expires_in từ log

# --- Functions ---
print_info() {
    echo -e "\033[0;34mℹ️  $1\033[0m"
}

print_success() {
    echo -e "\033[0;32m✅ $1\033[0m"
}

print_warning() {
    echo -e "\033[1;33m⚠️  $1\033[0m"
}

print_error() {
    echo -e "\033[0;31m❌ $1\033[0m"
}

# --- Main Script ---
print_info "🔍 Kiểm tra expires_in từ log..."

# Tìm log file
LOG_FILES=(
    "/var/log/django.log"
    "/var/log/chatdash/django.log"
    "./logs/django.log"
    "./django.log"
)

LOG_FILE=""
for file in "${LOG_FILES[@]}"; do
    if [ -f "$file" ]; then
        LOG_FILE="$file"
        break
    fi
done

if [ -z "$LOG_FILE" ]; then
    print_warning "Không tìm thấy log file. Đang tìm trong các file log khác..."
    # Tìm file log gần đây nhất
    LOG_FILE=$(find . -name "*.log" -type f -mtime -1 2>/dev/null | head -1)
fi

if [ -z "$LOG_FILE" ] || [ ! -f "$LOG_FILE" ]; then
    print_error "Không tìm thấy log file."
    print_info "Vui lòng chỉ định log file:"
    echo "  $0 /path/to/log/file"
    exit 1
fi

print_success "Tìm thấy log file: $LOG_FILE"

# Tìm log về expires_in
print_info "Tìm log về expires_in..."
echo ""

# Tìm log về token exchange
print_info "📋 Log về Token Exchange (10 dòng gần nhất):"
grep -i "Token exchange successful" "$LOG_FILE" | tail -10 | while IFS= read -r line; do
    if echo "$line" | grep -q "expires_in"; then
        echo "$line"
    fi
done

echo ""

# Tìm log về DEBUG Access token
print_info "📋 Log về DEBUG Access token (10 dòng gần nhất):"
grep -i "DEBUG.*Access token" "$LOG_FILE" | tail -10 | while IFS= read -r line; do
    if echo "$line" | grep -q "expires_in"; then
        echo "$line"
    fi
done

echo ""

# Tìm cảnh báo về expires_in
print_info "📋 Cảnh báo về expires_in (10 dòng gần nhất):"
grep -i "WARNING.*expires_in" "$LOG_FILE" | tail -10

echo ""

# Tìm log về token refresh
print_info "📋 Log về Token Refresh (10 dòng gần nhất):"
grep -i "Token refreshed successfully" "$LOG_FILE" | tail -10

echo ""

# Tìm response từ Zalo API
print_info "📋 Log về Zalo API Response (10 dòng gần nhất):"
grep -i "Zalo API response" "$LOG_FILE" | tail -10

echo ""
print_info "Kiểm tra hoàn tất!"

