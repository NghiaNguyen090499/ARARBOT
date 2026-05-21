"""
Management command để migrate kết nối cũ sang công ty
Usage: python manage.py migrate_to_company --company-code "MC001" --assign-to-user "username"
"""
from django.core.management.base import BaseCommand
from django.contrib.auth.models import User
from core.admin_models import Company, UserRole
from core.zalo_models import ZaloOfficialAccount
from core.facebook_models import FacebookPage


class Command(BaseCommand):
    help = 'Migrate các kết nối cũ (không có company) sang công ty'

    def add_arguments(self, parser):
        parser.add_argument(
            '--company-code',
            type=str,
            required=True,
            help='Mã công ty (hoặc tạo mới nếu chưa có)'
        )
        parser.add_argument(
            '--company-name',
            type=str,
            default='',
            help='Tên công ty (nếu tạo mới)'
        )
        parser.add_argument(
            '--assign-to-user',
            type=str,
            default='',
            help='Username của user sẽ được gán quyền Admin (tùy chọn)'
        )
        parser.add_argument(
            '--dry-run',
            action='store_true',
            help='Chỉ hiển thị những gì sẽ làm, không thực hiện'
        )

    def handle(self, *args, **options):
        company_code = options['company_code']
        company_name = options['company_name'] or company_code
        assign_to_user = options['assign_to_user']
        dry_run = options['dry_run']

        if dry_run:
            self.stdout.write(self.style.WARNING('🔍 DRY RUN MODE - Không thực hiện thay đổi\n'))

        # Tìm hoặc tạo công ty
        try:
            company = Company.objects.get(code=company_code)
            self.stdout.write(
                self.style.SUCCESS(f'✅ Tìm thấy công ty: {company.name} ({company.code})')
            )
        except Company.DoesNotExist:
            if dry_run:
                self.stdout.write(
                    self.style.WARNING(f'⚠️ Sẽ tạo công ty mới: {company_name} ({company_code})')
                )
                company = None
            else:
                # Tạo công ty mới
                company = Company.objects.create(
                    name=company_name,
                    code=company_code,
                    description=f'Công ty được tạo tự động từ migration'
                )
                self.stdout.write(
                    self.style.SUCCESS(f'✅ Đã tạo công ty: {company.name} ({company.code})')
                )

        if not dry_run and company:
            # Đếm kết nối cũ
            zalo_count = ZaloOfficialAccount.objects.filter(company__isnull=True).count()
            facebook_count = FacebookPage.objects.filter(company__isnull=True).count()

            self.stdout.write(f'\n📊 Thống kê kết nối cũ:')
            self.stdout.write(f'   - Zalo OA: {zalo_count}')
            self.stdout.write(f'   - Facebook Page: {facebook_count}')

            # Migrate Zalo OA
            if zalo_count > 0:
                zalo_updated = ZaloOfficialAccount.objects.filter(company__isnull=True).update(company=company)
                self.stdout.write(
                    self.style.SUCCESS(f'✅ Đã chuyển {zalo_updated} Zalo OA sang công ty {company.name}')
                )

            # Migrate Facebook Page
            if facebook_count > 0:
                facebook_updated = FacebookPage.objects.filter(company__isnull=True).update(company=company)
                self.stdout.write(
                    self.style.SUCCESS(f'✅ Đã chuyển {facebook_updated} Facebook Page sang công ty {company.name}')
                )

            # Gán quyền cho user nếu có
            if assign_to_user:
                try:
                    user = User.objects.get(username=assign_to_user)
                    user_role, created = UserRole.objects.get_or_create(
                        user=user,
                        company=company,
                        defaults={
                            'role': 'admin',
                        }
                    )
                    if created:
                        self.stdout.write(
                            self.style.SUCCESS(f'✅ Đã gán quyền Admin cho {user.username}')
                        )
                    else:
                        user_role.role = 'admin'
                        user_role.is_active = True
                        user_role.save()
                        self.stdout.write(
                            self.style.SUCCESS(f'✅ Đã cập nhật quyền Admin cho {user.username}')
                        )
                except User.DoesNotExist:
                    self.stdout.write(
                        self.style.ERROR(f'❌ Không tìm thấy user: {assign_to_user}')
                    )
                    self.stdout.write(
                        self.style.WARNING('💡 Tạo user trước: python manage.py createsuperuser')
                    )

            # Hiển thị kết quả
            self.stdout.write(f'\n📋 Kết quả:')
            stats = company.get_connection_stats()
            self.stdout.write(f'   - Zalo OA: {stats["zalo"]["total"]} (Active: {stats["zalo"]["active"]})')
            self.stdout.write(f'   - Facebook Page: {stats["facebook"]["total"]} (Active: {stats["facebook"]["active"]})')
            self.stdout.write(f'\n🔗 Truy cập:')
            self.stdout.write(f'   - Chi tiết công ty: /admin-console/companies/{company.id}/')
            self.stdout.write(f'   - Dashboard: /admin-console/')

        elif dry_run:
            # Dry run - chỉ hiển thị
            zalo_count = ZaloOfficialAccount.objects.filter(company__isnull=True).count()
            facebook_count = FacebookPage.objects.filter(company__isnull=True).count()
            
            self.stdout.write(f'\n📊 Sẽ migrate:')
            self.stdout.write(f'   - {zalo_count} Zalo OA')
            self.stdout.write(f'   - {facebook_count} Facebook Page')
            
            if assign_to_user:
                try:
                    user = User.objects.get(username=assign_to_user)
                    self.stdout.write(f'   - Gán quyền Admin cho: {user.username}')
                except User.DoesNotExist:
                    self.stdout.write(
                        self.style.ERROR(f'   - ❌ User không tồn tại: {assign_to_user}')
                    )

        self.stdout.write(self.style.SUCCESS('\n🎉 Hoàn tất!'))

