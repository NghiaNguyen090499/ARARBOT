"""
Django management command to check token status and refresh token
Usage: python manage.py check_token_status [oa_id]
"""
from django.core.management.base import BaseCommand
from django.utils import timezone
from core.zalo_models import ZaloOfficialAccount
from core.facebook_models import FacebookPage


class Command(BaseCommand):
    help = 'Check token status and refresh token for Zalo OA and Facebook Pages'

    def add_arguments(self, parser):
        parser.add_argument(
            '--oa-id',
            type=str,
            help='Zalo OA ID to check (optional, checks all if not provided)'
        )
        parser.add_argument(
            '--page-id',
            type=str,
            help='Facebook Page ID to check (optional, checks all if not provided)'
        )

    def handle(self, *args, **options):
        oa_id = options.get('oa_id')
        page_id = options.get('page_id')

        self.stdout.write(self.style.SUCCESS('🔍 Checking Token Status...'))
        self.stdout.write('')

        # Check Zalo OAs
        if oa_id:
            oas = ZaloOfficialAccount.objects.filter(oa_id=oa_id)
        else:
            oas = ZaloOfficialAccount.objects.all()

        if oas.exists():
            self.stdout.write(self.style.SUCCESS('📱 Zalo Official Accounts:'))
            self.stdout.write('')
            
            for oa in oas:
                self.stdout.write(f'  🔍 OA: {oa.oa_name} ({oa.oa_id})')
                self.stdout.write(f'     Status: {oa.get_status_display()}')
                self.stdout.write(f'     Is Active: {oa.is_active}')
                
                # Check access token
                if oa.access_token:
                    self.stdout.write(f'     ✅ Access Token: Có ({len(oa.access_token)} ký tự)')
                else:
                    self.stdout.write(self.style.ERROR(f'     ❌ Access Token: KHÔNG CÓ'))
                
                # Check refresh token
                if oa.refresh_token:
                    self.stdout.write(f'     ✅ Refresh Token: Có ({len(oa.refresh_token)} ký tự)')
                    # Show first and last 10 chars for verification
                    preview = f"{oa.refresh_token[:10]}...{oa.refresh_token[-10:]}" if len(oa.refresh_token) > 20 else oa.refresh_token
                    self.stdout.write(f'        Preview: {preview}')
                else:
                    self.stdout.write(self.style.ERROR(f'     ❌ Refresh Token: KHÔNG CÓ (ĐÂY LÀ VẤN ĐỀ!)'))
                
                # Check token expiry
                if oa.token_expires_at:
                    days_left = (oa.token_expires_at - timezone.now()).days
                    hours_left = ((oa.token_expires_at - timezone.now()).total_seconds() // 3600) % 24
                    self.stdout.write(f'     ⏰ Token Expires At: {oa.token_expires_at.strftime("%Y-%m-%d %H:%M:%S")}')
                    self.stdout.write(f'     ⏰ Còn lại: {days_left} ngày {int(hours_left)} giờ')
                    
                    if days_left < 0:
                        self.stdout.write(self.style.ERROR(f'     ❌ Token đã hết hạn!'))
                    elif days_left < 7:
                        self.stdout.write(self.style.WARNING(f'     ⚠️  Token sắp hết hạn!'))
                    else:
                        self.stdout.write(self.style.SUCCESS(f'     ✅ Token còn hợp lệ'))
                else:
                    self.stdout.write(self.style.WARNING(f'     ⚠️  Token Expires At: Không có'))
                
                # Check if token is valid
                is_valid = oa.is_token_valid()
                needs_refresh = oa.needs_refresh()
                
                self.stdout.write(f'     Token Valid: {"✅ Có" if is_valid else "❌ Không"}')
                self.stdout.write(f'     Needs Refresh: {"⚠️  Có" if needs_refresh else "✅ Không"}')
                
                # Check created/updated time
                self.stdout.write(f'     Created: {oa.created_at.strftime("%Y-%m-%d %H:%M:%S")}')
                self.stdout.write(f'     Updated: {oa.updated_at.strftime("%Y-%m-%d %H:%M:%S")}')
                
                # Calculate days since creation
                days_since_creation = (timezone.now() - oa.created_at).days
                self.stdout.write(f'     ⏰ Đã tạo: {days_since_creation} ngày trước')
                
                self.stdout.write('')

        # Check Facebook Pages
        if page_id:
            pages = FacebookPage.objects.filter(page_id=page_id)
        else:
            pages = FacebookPage.objects.all()

        if pages.exists():
            self.stdout.write(self.style.SUCCESS('📘 Facebook Pages:'))
            self.stdout.write('')
            
            for page in pages:
                self.stdout.write(f'  🔍 Page: {page.page_name} ({page.page_id})')
                self.stdout.write(f'     Status: {page.get_status_display()}')
                self.stdout.write(f'     Is Active: {page.is_active}')
                
                # Check page access token
                if page.page_access_token:
                    self.stdout.write(f'     ✅ Page Access Token: Có ({len(page.page_access_token)} ký tự)')
                else:
                    self.stdout.write(self.style.ERROR(f'     ❌ Page Access Token: KHÔNG CÓ'))
                
                # Check user access token
                if page.user_access_token:
                    self.stdout.write(f'     ✅ User Access Token: Có ({len(page.user_access_token)} ký tự)')
                else:
                    self.stdout.write(self.style.ERROR(f'     ❌ User Access Token: KHÔNG CÓ (ĐÂY LÀ VẤN ĐỀ!)'))
                
                # Check token expiry
                if page.token_expires_at:
                    days_left = (page.token_expires_at - timezone.now()).days
                    hours_left = ((page.token_expires_at - timezone.now()).total_seconds() // 3600) % 24
                    self.stdout.write(f'     ⏰ Token Expires At: {page.token_expires_at.strftime("%Y-%m-%d %H:%M:%S")}')
                    self.stdout.write(f'     ⏰ Còn lại: {days_left} ngày {int(hours_left)} giờ')
                else:
                    self.stdout.write(self.style.WARNING(f'     ⚠️  Token Expires At: Không có'))
                
                self.stdout.write('')

        # Summary
        self.stdout.write('')
        self.stdout.write(self.style.SUCCESS('=' * 60))
        self.stdout.write(self.style.SUCCESS('📊 SUMMARY'))
        self.stdout.write(self.style.SUCCESS('=' * 60))
        
        total_oas = ZaloOfficialAccount.objects.count()
        oas_with_refresh = ZaloOfficialAccount.objects.exclude(refresh_token='').count()
        oas_without_refresh = total_oas - oas_with_refresh
        
        self.stdout.write(f'📱 Zalo OAs:')
        self.stdout.write(f'   Total: {total_oas}')
        self.stdout.write(f'   ✅ Có refresh token: {oas_with_refresh}')
        if oas_without_refresh > 0:
            self.stdout.write(self.style.ERROR(f'   ❌ KHÔNG có refresh token: {oas_without_refresh}'))
        
        total_pages = FacebookPage.objects.count()
        pages_with_token = FacebookPage.objects.exclude(user_access_token='').count()
        pages_without_token = total_pages - pages_with_token
        
        self.stdout.write(f'📘 Facebook Pages:')
        self.stdout.write(f'   Total: {total_pages}')
        self.stdout.write(f'   ✅ Có user access token: {pages_with_token}')
        if pages_without_token > 0:
            self.stdout.write(self.style.ERROR(f'   ❌ KHÔNG có user access token: {pages_without_token}'))
        
        self.stdout.write('')
        
        # Recommendations
        if oas_without_refresh > 0:
            self.stdout.write(self.style.WARNING('⚠️  CẢNH BÁO:'))
            self.stdout.write(self.style.WARNING('   Có Zalo OA không có refresh token!'))
            self.stdout.write(self.style.WARNING('   Cần kết nối lại OAuth để lấy refresh token.'))
            self.stdout.write('')
        
        if pages_without_token > 0:
            self.stdout.write(self.style.WARNING('⚠️  CẢNH BÁO:'))
            self.stdout.write(self.style.WARNING('   Có Facebook Page không có user access token!'))
            self.stdout.write(self.style.WARNING('   Cần kết nối lại OAuth để lấy user access token.'))
            self.stdout.write('')

