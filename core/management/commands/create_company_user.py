"""
Management command để tạo user mới cho công ty và gán quyền Admin
Usage: python manage.py create_company_user --company-code "MC001" --username "mobilecity_admin" --email "admin@mobilecity.vn"
"""
from django.core.management.base import BaseCommand, CommandError
from django.contrib.auth.models import User
from django.core.exceptions import ValidationError
from core.admin_models import Company, UserRole


class Command(BaseCommand):
    help = 'Tạo user mới cho công ty và gán quyền Admin'

    def add_arguments(self, parser):
        parser.add_argument(
            '--company-code',
            type=str,
            required=False,  # lệnh đã ngừng dùng, xem _deprecated(),
            help='Mã công ty'
        )
        parser.add_argument(
            '--username',
            type=str,
            required=False,  # lệnh đã ngừng dùng, xem _deprecated(),
            help='Username cho user mới'
        )
        parser.add_argument(
            '--email',
            type=str,
            default='',
            help='Email cho user mới'
        )
        parser.add_argument(
            '--password',
            type=str,
            default='',
            help='Password cho user (nếu không cung cấp sẽ hỏi)'
        )
        parser.add_argument(
            '--first-name',
            type=str,
            default='',
            help='Tên'
        )
        parser.add_argument(
            '--last-name',
            type=str,
            default='',
            help='Họ'
        )
        parser.add_argument(
            '--role',
            type=str,
            default='admin',
            choices=['admin', 'manager', 'agent', 'viewer'],
            help='Vai trò (mặc định: admin)'
        )
        parser.add_argument(
            '--no-input',
            action='store_true',
            help='Không hỏi password, tự tạo ngẫu nhiên'
        )

    def _deprecated(self):
        raise CommandError(
            'Lệnh này đã ngừng dùng: danh tính người dùng nay là email '
            '(xem core/accounts.py), tạo user theo username sẽ sinh tài khoản '
            'không đăng nhập được bằng Google.\n'
            'Dùng thay thế:\n'
            '  python manage.py grant_access <email> --company <slug> --role admin\n'
            '  python manage.py grant_access <email> --superuser'
        )

    def handle(self, *args, **options):
        self._deprecated()
        company_code = options['company_code']
        username = options['username']
        email = options['email']
        password = options['password']
        first_name = options['first_name']
        last_name = options['last_name']
        role = options['role']
        no_input = options['no_input']

        # Kiểm tra công ty
        try:
            company = Company.objects.get(code=company_code)
            self.stdout.write(
                self.style.SUCCESS(f'✅ Tìm thấy công ty: {company.name} ({company.code})')
            )
        except Company.DoesNotExist:
            self.stdout.write(
                self.style.ERROR(f'❌ Không tìm thấy công ty với mã: {company_code}')
            )
            self.stdout.write(
                self.style.WARNING('💡 Tạo công ty trước: python manage.py setup_company --name "MobileCity" --code "MC001"')
            )
            return

        # Kiểm tra user đã tồn tại chưa
        if User.objects.filter(username=username).exists():
            self.stdout.write(
                self.style.ERROR(f'❌ Username "{username}" đã tồn tại!')
            )
            self.stdout.write(
                self.style.WARNING('💡 Vui lòng chọn username khác hoặc dùng user hiện có')
            )
            return

        # Tạo password nếu chưa có
        if not password:
            if no_input:
                # Tạo password ngẫu nhiên
                import secrets
                import string
                alphabet = string.ascii_letters + string.digits
                password = ''.join(secrets.choice(alphabet) for i in range(16))
                self.stdout.write(
                    self.style.WARNING(f'🔑 Password tự động: {password}')
                )
                self.stdout.write(
                    self.style.WARNING('⚠️ Lưu lại password này!')
                )
            else:
                # Hỏi password
                from getpass import getpass
                password = getpass('Nhập password cho user (ít nhất 8 ký tự): ')
                if len(password) < 8:
                    self.stdout.write(
                        self.style.ERROR('❌ Password phải có ít nhất 8 ký tự')
                    )
                    return
                password_confirm = getpass('Xác nhận password: ')
                if password != password_confirm:
                    self.stdout.write(
                        self.style.ERROR('❌ Password không khớp!')
                    )
                    return

        # Tạo user mới
        try:
            user = User.objects.create_user(
                username=username,
                email=email,
                password=password,
                first_name=first_name,
                last_name=last_name,
                is_staff=False,  # Không phải staff (không vào Django Admin)
                is_superuser=False,  # Không phải superuser
            )
            self.stdout.write(
                self.style.SUCCESS(f'✅ Đã tạo user: {user.username}')
            )
        except Exception as e:
            self.stdout.write(
                self.style.ERROR(f'❌ Lỗi khi tạo user: {str(e)}')
            )
            return

        # Gán quyền cho công ty
        try:
            user_role, created = UserRole.objects.get_or_create(
                user=user,
                company=company,
                defaults={
                    'role': role,
                }
            )
            if created:
                self.stdout.write(
                    self.style.SUCCESS(f'✅ Đã gán quyền {role} cho {user.username} trong công ty {company.name}')
                )
            else:
                user_role.role = role
                user_role.is_active = True
                user_role.save()
                self.stdout.write(
                    self.style.SUCCESS(f'✅ Đã cập nhật quyền {role} cho {user.username}')
                )
        except Exception as e:
            self.stdout.write(
                self.style.ERROR(f'❌ Lỗi khi gán quyền: {str(e)}')
            )
            # Xóa user nếu gán quyền thất bại
            user.delete()
            return

        # Hiển thị thông tin
        self.stdout.write(self.style.SUCCESS('\n🎉 Hoàn tất!'))
        self.stdout.write(f'\n📋 Thông tin user:')
        self.stdout.write(f'   - Username: {user.username}')
        self.stdout.write(f'   - Email: {user.email or "Chưa có"}')
        self.stdout.write(f'   - Tên: {user.get_full_name() or "Chưa có"}')
        self.stdout.write(f'   - Vai trò: {user_role.get_role_display()}')
        self.stdout.write(f'   - Công ty: {company.name} ({company.code})')
        if not no_input and not options['password']:
            self.stdout.write(f'\n🔑 Password: {password}')
        self.stdout.write(f'\n🔗 Truy cập:')
        self.stdout.write(f'   - Đăng nhập: /login/')
        self.stdout.write(f'   - Dashboard: /admin-console/')
        self.stdout.write(f'   - Chi tiết công ty: /admin-console/companies/{company.id}/')

