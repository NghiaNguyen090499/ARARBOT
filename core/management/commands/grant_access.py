"""
Cấp quyền truy cập cho một email — lệnh duy nhất cần dùng khi onboard người mới.

Danh tính là email (xem core/accounts.py), nên lệnh này nhận email chứ không
nhận username.

    # Quản trị hệ thống, không thuộc công ty nào
    python manage.py grant_access sep@arar.vn --superuser

    # Nhân viên của một công ty đã có
    python manage.py grant_access nv@congty.vn --company mobilecity --role agent

    # Tạo luôn công ty mới rồi gán người này làm admin của nó
    python manage.py grant_access chu@congty.vn --company cong-ty-moi \\
        --company-name "Công ty Mới" --create-company --role admin

Mặc định tài khoản tạo ra **không có mật khẩu** và chỉ đăng nhập bằng Google.
Dùng --password nếu cần đăng nhập bằng mật khẩu (ví dụ tài khoản dự phòng).
"""
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from core.accounts import (
    EmailAlreadyUsed,
    InvalidEmail,
    clean_email,
    create_user_by_email,
    get_user_by_email,
)
from core.admin_models import Company, UserRole


class Command(BaseCommand):
    help = 'Cấp quyền truy cập hệ thống cho một email (tạo user nếu chưa có).'

    def add_arguments(self, parser):
        parser.add_argument('email', type=str, help='Email đăng nhập')
        parser.add_argument('--company', type=str, default='', help='Slug hoặc mã công ty')
        parser.add_argument('--company-name', type=str, default='', help='Tên công ty khi tạo mới')
        parser.add_argument('--create-company', action='store_true',
                            help='Tạo công ty nếu slug chưa tồn tại')
        parser.add_argument('--role', type=str, default='agent',
                            choices=[code for code, _ in UserRole.ROLE_CHOICES],
                            help='Vai trò trong công ty (mặc định: agent)')
        parser.add_argument('--superuser', action='store_true',
                            help='Cấp quyền quản trị toàn hệ thống')
        parser.add_argument('--no-superuser', action='store_true',
                            help='Thu hồi quyền quản trị toàn hệ thống')
        parser.add_argument('--password', type=str, default='',
                            help='Đặt mật khẩu (mặc định: chỉ đăng nhập bằng Google)')
        parser.add_argument('--first-name', type=str, default='')
        parser.add_argument('--last-name', type=str, default='')

    @transaction.atomic
    def handle(self, *args, **options):
        if options['superuser'] and options['no_superuser']:
            raise CommandError('Không thể vừa --superuser vừa --no-superuser.')

        try:
            email = clean_email(options['email'])
        except InvalidEmail as exc:
            raise CommandError(str(exc))

        user = get_user_by_email(email, active_only=False)
        if user is None:
            try:
                user = create_user_by_email(
                    email,
                    password=options['password'] or None,
                    first_name=options['first_name'],
                    last_name=options['last_name'],
                )
            except (InvalidEmail, EmailAlreadyUsed) as exc:
                raise CommandError(str(exc))
            self.stdout.write(self.style.SUCCESS(f'✓ Đã tạo tài khoản {email}'))
        else:
            self.stdout.write(f'• Tài khoản {email} đã tồn tại')
            if options['password']:
                user.set_password(options['password'])
            for field in ('first_name', 'last_name'):
                if options[field]:
                    setattr(user, field, options[field])

        if options['superuser']:
            user.is_superuser = True
            user.is_staff = True
        elif options['no_superuser']:
            user.is_superuser = False
            user.is_staff = False

        user.is_active = True
        user.save()

        if user.is_superuser:
            self.stdout.write(self.style.SUCCESS('✓ Quyền quản trị toàn hệ thống: BẬT'))

        company = self._resolve_company(options)
        if company:
            role, created = UserRole.objects.get_or_create(
                user=user,
                company=company,
                defaults={'role': options['role'], 'is_active': True},
            )
            if not created:
                role.role = options['role']
                role.is_active = True
                role.save(update_fields=['role', 'is_active'])
            verb = 'Đã gán' if created else 'Đã cập nhật'
            self.stdout.write(
                self.style.SUCCESS(f'✓ {verb} vai trò {options["role"]} tại {company.name}')
            )

        self._report_destination(user, company)

    def _resolve_company(self, options):
        slug = (options['company'] or '').strip()
        if not slug:
            return None

        company = Company.objects.filter(slug=slug).first() or Company.objects.filter(code=slug).first()
        if company:
            return company

        if not options['create_company']:
            raise CommandError(
                f'Không tìm thấy công ty "{slug}". Thêm --create-company để tạo mới.'
            )

        company = Company.objects.create(
            name=options['company_name'] or slug,
            code=slug.upper().replace('-', '_'),
            slug=slug,
            is_active=True,
        )
        self.stdout.write(self.style.SUCCESS(f'✓ Đã tạo công ty {company.name} (/{company.slug}/)'))
        return company

    def _report_destination(self, user, company):
        """In ra nơi người dùng sẽ vào sau khi đăng nhập, để kiểm chứng ngay."""
        from core.views import _default_login_redirect_url

        destination = _default_login_redirect_url(user) or '(bị chặn: chưa thuộc công ty nào)'
        self.stdout.write(f'→ Sau khi đăng nhập sẽ vào: {destination}')
        if not user.has_usable_password():
            self.stdout.write('→ Tài khoản này chỉ đăng nhập được bằng Google.')
