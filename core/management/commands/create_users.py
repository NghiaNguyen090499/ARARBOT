"""
Management command to create sample users for development
"""
import secrets
from django.core.management.base import BaseCommand, CommandError
from django.contrib.auth.models import User


class Command(BaseCommand):
    help = 'Tạo các tài khoản mẫu cho development'

    def add_arguments(self, parser):
        parser.add_argument(
            '--username',
            type=str,
            help='Tên đăng nhập',
        )
        parser.add_argument(
            '--password',
            type=str,
            help='Mật khẩu',
        )
        parser.add_argument(
            '--admin',
            action='store_true',
            help='Tạo tài khoản admin',
        )
        parser.add_argument(
            '--samples',
            action='store_true',
            help='Tạo các tài khoản mẫu',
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
        if options['samples']:
            # Tạo các tài khoản mẫu
            self.create_sample_users()
        elif options['username'] and options['password']:
            # Tạo một tài khoản cụ thể
            self.create_user(
                options['username'],
                options['password'],
                is_admin=options.get('admin', False)
            )
        else:
            self.stdout.write(self.style.WARNING('⚠️  Vui lòng chỉ định --samples hoặc --username và --password'))
            self.stdout.write('\nVí dụ:')
            self.stdout.write('  python manage.py create_users --samples')
            self.stdout.write('  python manage.py create_users --username agent1 --password <strong-password>')
            self.stdout.write('  python manage.py create_users --username admin --password <strong-password> --admin')

    def create_user(self, username, password, is_admin=False):
        """Tạo một tài khoản người dùng"""
        if User.objects.filter(username=username).exists():
            self.stdout.write(self.style.WARNING(f'⚠️  Tài khoản "{username}" đã tồn tại'))
            return

        user = User.objects.create_user(
            username=username,
            password=password,
            is_superuser=is_admin,
            is_staff=is_admin
        )

        role = 'Quản trị viên' if is_admin else 'Người dùng'
        self.stdout.write(self.style.SUCCESS(f'✅ Đã tạo {role}: {username}'))

    def create_sample_users(self):
        """Tạo các tài khoản mẫu"""
        self.stdout.write(self.style.NOTICE('\n🔧 Đang tạo các tài khoản mẫu...\n'))

        users = [
            {
                'username': 'admin',
                'is_admin': True,
                'description': 'Quản trị viên hệ thống'
            },
            {
                'username': 'agent1',
                'is_admin': False,
                'description': 'Nhân viên CSKH 1'
            },
            {
                'username': 'agent2',
                'is_admin': False,
                'description': 'Nhân viên CSKH 2'
            },
            {
                'username': 'supervisor',
                'is_admin': False,
                'description': 'Giám sát viên'
            },
        ]

        created_count = 0
        existing_count = 0

        for user_data in users:
            username = user_data['username']
            description = user_data['description']

            if User.objects.filter(username=username).exists():
                self.stdout.write(f'⚠️  {description}: {username} (đã tồn tại)')
                existing_count += 1
            else:
                generated_password = secrets.token_urlsafe(10)
                User.objects.create_user(
                    username=username,
                    password=generated_password,
                    is_superuser=user_data.get('is_admin', False),
                    is_staff=user_data.get('is_admin', False)
                )
                self.stdout.write(self.style.SUCCESS(f'✅ {description}: {username}'))
                self.stdout.write(self.style.WARNING(f'   Temporary password: {generated_password}'))
                created_count += 1

        # Tổng kết
        self.stdout.write('\n' + '='*50)
        self.stdout.write(self.style.SUCCESS(f'✅ Đã tạo: {created_count} tài khoản'))
        if existing_count > 0:
            self.stdout.write(self.style.WARNING(f'⚠️  Đã tồn tại: {existing_count} tài khoản'))
        self.stdout.write('='*50)

        # Hiển thị thông tin đăng nhập
        self.stdout.write('\n' + self.style.NOTICE('🎉 Hoàn thành!'))
        self.stdout.write(self.style.WARNING('⚠️  LƯU Ý: Đổi mật khẩu trước khi đưa vào production!\n'))




