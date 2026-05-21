"""
Django management command to test email configuration
Usage: python manage.py test_email
"""
from django.core.management.base import BaseCommand
from django.core.mail import send_mail
from django.conf import settings


class Command(BaseCommand):
    help = 'Test email configuration by sending a test email'

    def add_arguments(self, parser):
        parser.add_argument(
            '--to',
            type=str,
            help='Email address to send test email to (default: ADMIN_EMAIL from settings)'
        )

    def handle(self, *args, **options):
        self.stdout.write(self.style.SUCCESS('📧 Testing email configuration...'))
        self.stdout.write('')

        # Check email configuration
        self.stdout.write('📋 Email Configuration:')
        self.stdout.write(f'  EMAIL_BACKEND: {getattr(settings, "EMAIL_BACKEND", "Not set")}')
        self.stdout.write(f'  EMAIL_HOST: {getattr(settings, "EMAIL_HOST", "Not set")}')
        self.stdout.write(f'  EMAIL_PORT: {getattr(settings, "EMAIL_PORT", "Not set")}')
        self.stdout.write(f'  EMAIL_USE_TLS: {getattr(settings, "EMAIL_USE_TLS", "Not set")}')
        self.stdout.write(f'  EMAIL_HOST_USER: {getattr(settings, "EMAIL_HOST_USER", "Not set")}')
        self.stdout.write(f'  DEFAULT_FROM_EMAIL: {getattr(settings, "DEFAULT_FROM_EMAIL", "Not set")}')
        self.stdout.write(f'  ADMIN_EMAIL: {getattr(settings, "ADMIN_EMAIL", "Not set")}')
        self.stdout.write('')

        # Check if email is configured
        if not hasattr(settings, 'EMAIL_HOST') or not settings.EMAIL_HOST:
            self.stdout.write(self.style.ERROR('❌ EMAIL_HOST chưa được cấu hình!'))
            return

        # Get recipient email
        recipient = options.get('to') or getattr(settings, 'ADMIN_EMAIL', None)
        if not recipient:
            self.stdout.write(self.style.ERROR('❌ Không có email người nhận!'))
            self.stdout.write(self.style.WARNING('   Vui lòng cấu hình ADMIN_EMAIL trong settings.py hoặc dùng --to'))
            return

        # Send test email
        self.stdout.write(f'📤 Sending test email to: {recipient}')
        self.stdout.write('')

        try:
            subject = '✅ ChatDash - Test Email Configuration'
            message = f"""
Xin chào!

Đây là email test từ ChatDash để kiểm tra cấu hình email.

Nếu bạn nhận được email này, có nghĩa là:
✅ Email đã được cấu hình đúng
✅ SMTP server hoạt động bình thường
✅ Hệ thống có thể gửi email cảnh báo token

Thông tin cấu hình:
- EMAIL_HOST: {getattr(settings, 'EMAIL_HOST', 'N/A')}
- EMAIL_PORT: {getattr(settings, 'EMAIL_PORT', 'N/A')}
- FROM: {getattr(settings, 'DEFAULT_FROM_EMAIL', 'N/A')}
- TO: {recipient}

Thời gian: {settings.TIME_ZONE}

---
ChatDash System
"""
            
            send_mail(
                subject,
                message,
                getattr(settings, 'DEFAULT_FROM_EMAIL', 'noreply@chatdash.com'),
                [recipient],
                fail_silently=False,
            )
            
            self.stdout.write(self.style.SUCCESS('✅ Email đã được gửi thành công!'))
            self.stdout.write('')
            self.stdout.write(f'📬 Vui lòng kiểm tra hộp thư: {recipient}')
            self.stdout.write('')
            self.stdout.write(self.style.WARNING('💡 Lưu ý:'))
            self.stdout.write('   - Kiểm tra cả thư mục Spam/Junk nếu không thấy')
            self.stdout.write('   - Nếu dùng Gmail, có thể mất vài phút để nhận được')
            
        except Exception as e:
            self.stdout.write(self.style.ERROR(f'❌ Lỗi khi gửi email: {str(e)}'))
            self.stdout.write('')
            self.stdout.write(self.style.WARNING('💡 Các lỗi thường gặp:'))
            self.stdout.write('   1. EMAIL_HOST_PASSWORD sai (cần App Password cho Gmail)')
            self.stdout.write('   2. EMAIL_HOST hoặc EMAIL_PORT sai')
            self.stdout.write('   3. Firewall chặn kết nối SMTP')
            self.stdout.write('   4. Gmail chặn "Less secure app access" (cần bật App Password)')
            self.stdout.write('')
            self.stdout.write(self.style.WARNING('🔧 Cách sửa:'))
            self.stdout.write('   1. Vào Gmail → Settings → Security')
            self.stdout.write('   2. Bật "2-Step Verification"')
            self.stdout.write('   3. Tạo "App Password"')
            self.stdout.write('   4. Dùng App Password thay vì mật khẩu thường')
            import traceback
            self.stdout.write('')
            self.stdout.write(self.style.ERROR('Chi tiết lỗi:'))
            self.stdout.write(traceback.format_exc())

