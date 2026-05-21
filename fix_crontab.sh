#!/bin/bash

# Script để sửa lại crontab cho đúng format

echo "🔧 Đang sửa lại crontab..."

# Backup crontab hiện tại
crontab -l > /tmp/crontab_backup_$(date +%Y%m%d_%H%M%S).txt
echo "✅ Đã backup crontab hiện tại"

# Tạo crontab mới với format đúng
cat > /tmp/crontab_fixed.txt << 'EOF'
# Auto-refresh tokens - chạy mỗi ngày lúc 3h sáng
0 3 * * * cd /home/nghia/chatdash_v2/chatdash && /usr/bin/python3 manage.py auto_refresh_tokens --send-email >> /var/log/chatdash/token_refresh.log 2>&1

# Cleanup Flowise sessions sau 6 giờ không phản hồi - chạy mỗi giờ
0 * * * * cd /home/nghia/chatdash_v2/chatdash && /usr/bin/python3 manage.py cleanup_flowise_sessions --hours 6 >> /var/log/chatdash/flowise_cleanup.log 2>&1
EOF

# Cài đặt crontab mới
crontab /tmp/crontab_fixed.txt

echo "✅ Đã sửa lại crontab thành công!"
echo ""
echo "📋 Crontab hiện tại:"
crontab -l
echo ""
echo "💾 Backup được lưu tại: /tmp/crontab_backup_*.txt"

