"""
Email trở thành danh tính đăng nhập.

1. Đồng bộ ``username`` = email (chữ thường) cho mọi user đã có email.
2. Thêm unique index trên ``LOWER(email)`` để chặn hai tài khoản trùng email —
   trường ``email`` của Django vốn KHÔNG unique, đây là lỗ hổng thật: hai user
   cùng email sẽ khiến đăng nhập Google không xác định được là ai.

User chưa có email giữ nguyên username cũ và vẫn đăng nhập bằng mật khẩu được;
quản trị viên bổ sung email sau qua admin console.
"""
from django.db import migrations

# Partial + expression unique index: chạy được trên cả PostgreSQL và SQLite.
CREATE_INDEX = """
CREATE UNIQUE INDEX IF NOT EXISTS auth_user_email_lower_uniq
ON auth_user (LOWER(email))
WHERE email <> '';
"""
DROP_INDEX = "DROP INDEX IF EXISTS auth_user_email_lower_uniq;"


def sync_username_to_email(apps, schema_editor):
    User = apps.get_model('auth', 'User')

    taken = set()
    conflicts = []

    for user in User.objects.exclude(email='').order_by('id'):
        normalized = (user.email or '').strip().lower()
        if not normalized or len(normalized) > 150:
            continue

        # Email trùng nhau ở dữ liệu cũ: giữ tài khoản đầu tiên, các tài khoản
        # sau để nguyên username để quản trị viên xử lý thủ công.
        if normalized in taken:
            conflicts.append((user.pk, normalized))
            continue

        clash = User.objects.filter(username__iexact=normalized).exclude(pk=user.pk).exists()
        if clash:
            conflicts.append((user.pk, normalized))
            continue

        taken.add(normalized)
        if user.username != normalized or user.email != normalized:
            user.username = normalized
            user.email = normalized
            user.save(update_fields=['username', 'email'])

    if conflicts:
        import logging

        logging.getLogger(__name__).warning(
            'Không đồng bộ được username cho %d user do trùng email/username: %s',
            len(conflicts),
            conflicts,
        )


def assert_no_duplicate_emails(apps, schema_editor):
    """
    Dừng migration với thông báo rõ ràng nếu DB còn hai tài khoản trùng email.

    Không có bước này, lệnh tạo unique index bên dưới sẽ ném IntegrityError
    khó truy nguyên giữa lúc deploy. Người vận hành cần tự quyết giữ tài khoản
    nào — không thể đoán hộ.
    """
    from collections import Counter

    User = apps.get_model('auth', 'User')
    emails = [
        (email or '').strip().lower()
        for email in User.objects.exclude(email='').values_list('email', flat=True)
    ]
    duplicates = [email for email, count in Counter(emails).items() if count > 1]
    if duplicates:
        raise RuntimeError(
            'Không thể đặt email làm danh tính: các email sau đang bị trùng giữa '
            'nhiều tài khoản. Hãy hợp nhất hoặc đổi email rồi chạy lại migration.\n  - '
            + '\n  - '.join(sorted(duplicates))
        )


def noop_reverse(apps, schema_editor):
    """Không khôi phục username cũ — giá trị trước đó không được lưu lại."""


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0037_company_industry'),
        ('auth', '0012_alter_user_first_name_max_length'),
    ]

    operations = [
        migrations.RunPython(assert_no_duplicate_emails, noop_reverse),
        migrations.RunPython(sync_username_to_email, noop_reverse),
        migrations.RunSQL(CREATE_INDEX, DROP_INDEX),
    ]
