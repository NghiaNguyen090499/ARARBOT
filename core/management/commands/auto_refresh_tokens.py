"""
Django management command to auto-refresh Zalo OA and Facebook Page tokens
Usage: python manage.py auto_refresh_tokens

This command should be run periodically via cron job to ensure tokens are always valid
"""
import logging
from datetime import timedelta
from django.core.management.base import BaseCommand
from django.utils import timezone
from django.core.mail import send_mail
from django.conf import settings

from core.zalo_models import ZaloOfficialAccount
from core.facebook_models import FacebookPage

logger = logging.getLogger(__name__)


class Command(BaseCommand):
    help = 'Auto-refresh Zalo OA and Facebook Page access tokens before they expire'

    def add_arguments(self, parser):
        parser.add_argument(
            '--days-before-expiry',
            type=int,
            default=30,
            help='Number of days before expiry to refresh token (default: 30 for Zalo, 20 for Facebook)'
        )
        parser.add_argument(
            '--send-email',
            action='store_true',
            help='Send email notification for tokens that need manual intervention'
        )
        parser.add_argument(
            '--dry-run',
            action='store_true',
            help='Dry run mode - do not actually refresh tokens'
        )

    def handle(self, *args, **options):
        days_before = options['days_before_expiry']
        send_email = options['send_email']
        dry_run = options['dry_run']

        self.stdout.write(self.style.SUCCESS(f'🔄 Starting auto-refresh tokens...'))
        if dry_run:
            self.stdout.write(self.style.WARNING('🧪 DRY RUN MODE - No tokens will be refreshed'))

        # Refresh Zalo OA tokens
        zalo_results = self.refresh_zalo_tokens(days_before, dry_run)
        
        # Refresh Facebook Page tokens
        facebook_results = self.refresh_facebook_tokens(days_before, dry_run)

        # Summary
        self.stdout.write('')
        self.stdout.write(self.style.SUCCESS('=' * 60))
        self.stdout.write(self.style.SUCCESS('📊 SUMMARY'))
        self.stdout.write(self.style.SUCCESS('=' * 60))
        
        self.stdout.write(f"📱 Zalo OA:")
        self.stdout.write(f"  ✅ Refreshed: {zalo_results['refreshed']}")
        self.stdout.write(f"  ❌ Failed: {zalo_results['failed']}")
        self.stdout.write(f"  ⚠️  Need manual: {zalo_results['need_manual']}")
        
        self.stdout.write(f"📘 Facebook Page:")
        self.stdout.write(f"  ✅ Refreshed: {facebook_results['refreshed']}")
        self.stdout.write(f"  ❌ Failed: {facebook_results['failed']}")
        self.stdout.write(f"  ⚠️  Need manual: {facebook_results['need_manual']}")

        # Send email notification if enabled
        if send_email and (zalo_results['need_manual'] > 0 or facebook_results['need_manual'] > 0):
            self.send_notification_email(zalo_results, facebook_results)

        self.stdout.write(self.style.SUCCESS('✅ Auto-refresh completed!'))

    def refresh_zalo_tokens(self, days_before, dry_run=False):
        """Refresh Zalo OA tokens that are about to expire"""
        self.stdout.write('')
        self.stdout.write(self.style.SUCCESS('📱 Checking Zalo OA tokens...'))
        
        # Zalo tokens hết hạn sau 90 ngày, refresh trước 30 ngày để an toàn
        zalo_days_before = 30
        threshold = timezone.now() + timedelta(days=zalo_days_before)
        
        # Get all active OAs with tokens expiring soon
        oas = ZaloOfficialAccount.objects.filter(
            is_active=True,
            token_expires_at__lte=threshold
        )
        
        results = {
            'refreshed': 0,
            'failed': 0,
            'need_manual': 0,
            'details': []
        }
        
        self.stdout.write(f"Found {oas.count()} Zalo OA(s) needing refresh")
        
        for oa in oas:
            days_left = (oa.token_expires_at - timezone.now()).days if oa.token_expires_at else 0
            
            self.stdout.write(f"  🔍 OA: {oa.oa_name} ({oa.oa_id})")
            self.stdout.write(f"     ⏰ Expires in: {days_left} days")
            
            if dry_run:
                self.stdout.write(self.style.WARNING(f"     🧪 DRY RUN - Would refresh token"))
                continue
            
            if not oa.refresh_token:
                self.stdout.write(self.style.ERROR(f"     ⚠️  No refresh token - need manual OAuth"))
                results['need_manual'] += 1
                results['details'].append({
                    'type': 'zalo',
                    'name': oa.oa_name,
                    'id': oa.oa_id,
                    'issue': 'No refresh token'
                })
                continue
            
            # Try to refresh
            success, error_msg = oa.refresh_access_token()
            
            if success:
                self.stdout.write(self.style.SUCCESS(f"     ✅ Token refreshed successfully"))
                new_expires = (oa.token_expires_at - timezone.now()).days if oa.token_expires_at else 0
                self.stdout.write(f"     ⏰ New expiry: {new_expires} days")
                results['refreshed'] += 1
            else:
                error_display = error_msg or 'Unknown error'
                self.stdout.write(self.style.ERROR(f"     ❌ Failed to refresh: {error_display}"))
                self.stdout.write(self.style.WARNING(f"     ⚠️  Cần kết nối lại OAuth từ Django Admin"))
                results['failed'] += 1
                results['need_manual'] += 1
                results['details'].append({
                    'type': 'zalo',
                    'name': oa.oa_name,
                    'id': oa.oa_id,
                    'issue': error_display
                })
        
        return results

    def refresh_facebook_tokens(self, days_before, dry_run=False):
        """Refresh Facebook Page tokens that are about to expire"""
        self.stdout.write('')
        self.stdout.write(self.style.SUCCESS('📘 Checking Facebook Page tokens...'))
        
        # Facebook tokens hết hạn sau 60 ngày, refresh trước 20 ngày để an toàn
        facebook_days_before = 20
        threshold = timezone.now() + timedelta(days=facebook_days_before)
        
        # Get all active Pages with tokens expiring soon
        pages = FacebookPage.objects.filter(
            is_active=True,
            token_expires_at__lte=threshold
        )
        
        results = {
            'refreshed': 0,
            'failed': 0,
            'need_manual': 0,
            'details': []
        }
        
        self.stdout.write(f"Found {pages.count()} Facebook Page(s) needing refresh")
        
        for page in pages:
            days_left = (page.token_expires_at - timezone.now()).days if page.token_expires_at else 0
            
            self.stdout.write(f"  🔍 Page: {page.page_name} ({page.page_id})")
            self.stdout.write(f"     ⏰ Expires in: {days_left} days")
            
            if dry_run:
                self.stdout.write(self.style.WARNING(f"     🧪 DRY RUN - Would refresh token"))
                continue
            
            if not page.user_access_token:
                self.stdout.write(self.style.ERROR(f"     ⚠️  No user access token - need manual OAuth"))
                results['need_manual'] += 1
                results['details'].append({
                    'type': 'facebook',
                    'name': page.page_name,
                    'id': page.page_id,
                    'issue': 'No user access token'
                })
                continue
            
            # Try to refresh
            success, error_msg = page.refresh_access_token()
            
            if success:
                self.stdout.write(self.style.SUCCESS(f"     ✅ Token refreshed successfully"))
                new_expires = (page.token_expires_at - timezone.now()).days if page.token_expires_at else 0
                self.stdout.write(f"     ⏰ New expiry: {new_expires} days")
                results['refreshed'] += 1
            else:
                error_display = error_msg or 'Unknown error'
                self.stdout.write(self.style.ERROR(f"     ❌ Failed to refresh: {error_display}"))
                self.stdout.write(self.style.WARNING(f"     ⚠️  Cần kết nối lại OAuth từ Django Admin"))
                results['failed'] += 1
                results['need_manual'] += 1
                results['details'].append({
                    'type': 'facebook',
                    'name': page.page_name,
                    'id': page.page_id,
                    'issue': error_display
                })
        
        return results

    def send_notification_email(self, zalo_results, facebook_results):
        """Send email notification for tokens that need manual intervention"""
        subject = '⚠️ ChatDash: Tokens cần kết nối lại OAuth'
        
        message_parts = [
            'Có một số kết nối cần được làm mới thủ công:',
            '',
        ]
        
        if zalo_results['need_manual'] > 0:
            message_parts.append('📱 ZALO OA:')
            for detail in zalo_results['details']:
                if detail['type'] == 'zalo':
                    message_parts.append(f"  - {detail['name']} ({detail['id']}): {detail['issue']}")
            message_parts.append('')
        
        if facebook_results['need_manual'] > 0:
            message_parts.append('📘 FACEBOOK PAGE:')
            for detail in facebook_results['details']:
                if detail['type'] == 'facebook':
                    message_parts.append(f"  - {detail['name']} ({detail['id']}): {detail['issue']}")
            message_parts.append('')
        
        message_parts.extend([
            'Vui lòng:',
            '1. Vào Django Admin',
            '2. Tìm OA/Page tương ứng',
            '3. Click "Connect OAuth" hoặc "Refresh OAuth Token"',
            '4. Cấp quyền lại',
            '',
            f'Dashboard: {settings.SITE_URL}/admin/' if hasattr(settings, 'SITE_URL') else 'Dashboard: /admin/',
        ])
        
        message = '\n'.join(message_parts)
        
        try:
            # Check if email is configured
            if not hasattr(settings, 'EMAIL_HOST') or not settings.EMAIL_HOST:
                self.stdout.write(self.style.WARNING('⚠️  Email chưa được cấu hình. Bỏ qua gửi email.'))
                self.stdout.write(self.style.WARNING('   Để nhận email cảnh báo, cấu hình EMAIL_* trong settings.py'))
                return
            
            send_mail(
                subject,
                message,
                getattr(settings, 'DEFAULT_FROM_EMAIL', 'noreply@chatdash.com'),
                [settings.ADMIN_EMAIL] if hasattr(settings, 'ADMIN_EMAIL') else ['admin@example.com'],
                fail_silently=True,  # Don't crash if email fails
            )
            self.stdout.write(self.style.SUCCESS('📧 Notification email sent'))
        except Exception as e:
            self.stdout.write(self.style.WARNING(f'⚠️  Không thể gửi email: {str(e)}'))
            self.stdout.write(self.style.WARNING('   Vui lòng kiểm tra cấu hình email trong settings.py'))

