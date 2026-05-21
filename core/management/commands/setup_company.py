"""
Management command để setup công ty nhanh
Usage: python manage.py setup_company --name "MobileCity" --code "MC001" --admin-username "admin"
"""
from django.core.management.base import BaseCommand
from django.contrib.auth.models import User
from core.admin_models import Company, UserRole


class Command(BaseCommand):
    help = 'Tạo công ty và gán quyền Admin cho user'

    def add_arguments(self, parser):
        parser.add_argument(
            '--name',
            type=str,
            required=True,
            help='Tên công ty'
        )
        parser.add_argument(
            '--code',
            type=str,
            required=True,
            help='Mã công ty (unique)'
        )
        parser.add_argument(
            '--admin-username',
            type=str,
            required=True,
            help='Username của user sẽ được gán quyền Admin'
        )
        parser.add_argument(
            '--email',
            type=str,
            default='',
            help='Email liên hệ công ty'
        )
        parser.add_argument(
            '--phone',
            type=str,
            default='',
            help='Số điện thoại liên hệ'
        )

    def handle(self, *args, **options):
        name = options['name']
        code = options['code']
        admin_username = options['admin_username']
        email = options['email']
        phone = options['phone']

        # Kiểm tra user
        try:
            user = User.objects.get(username=admin_username)
        except User.DoesNotExist:
            self.stdout.write(
                self.style.ERROR(f'❌ Không tìm thấy user: {admin_username}')
            )
            self.stdout.write(
                self.style.WARNING('💡 Tạo user trước: python manage.py createsuperuser')
            )
            return

        # Tạo công ty
        try:
            company, created = Company.objects.get_or_create(
                code=code,
                defaults={
                    'name': name,
                    'contact_email': email,
                    'contact_phone': phone,
                    'created_by': user,
                }
            )
            if created:
                self.stdout.write(
                    self.style.SUCCESS(f'✅ Đã tạo công ty: {company.name} ({company.code})')
                )
            else:
                self.stdout.write(
                    self.style.WARNING(f'⚠️ Công ty đã tồn tại: {company.name} ({company.code})')
                )
        except Exception as e:
            self.stdout.write(
                self.style.ERROR(f'❌ Lỗi khi tạo công ty: {str(e)}')
            )
            return

        # Gán quyền Admin
        try:
            user_role, created = UserRole.objects.get_or_create(
                user=user,
                company=company,
                defaults={
                    'role': 'admin',
                    'created_by': user,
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
        except Exception as e:
            self.stdout.write(
                self.style.ERROR(f'❌ Lỗi khi gán quyền: {str(e)}')
            )
            return

        self.stdout.write(
            self.style.SUCCESS('\n🎉 Setup hoàn tất!')
        )
        self.stdout.write(f'\n📋 Thông tin:')
        self.stdout.write(f'   - Công ty: {company.name} ({company.code})')
        self.stdout.write(f'   - Admin: {user.username}')
        self.stdout.write(f'\n🔗 Truy cập:')
        self.stdout.write(f'   - Dashboard: /admin-console/')
        self.stdout.write(f'   - Chi tiết công ty: /admin-console/companies/{company.id}/')

