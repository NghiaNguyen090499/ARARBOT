"""
Email là danh tính của người dùng.

Hệ thống vẫn dùng bảng ``auth_user`` của Django (đổi ``AUTH_USER_MODEL`` trên
một DB đã có dữ liệu là việc Django khuyến cáo tránh — 15 quan hệ đang trỏ tới
User, gồm cả ``admin.LogEntry``), nhưng **``username`` luôn bằng email**:

- ``UnicodeUsernameValidator`` cho phép ``@ . + - _`` nên email là username hợp lệ.
- Ràng buộc unique sẵn có trên ``username`` cho ta email duy nhất, miễn phí.
- Thêm unique index trên ``LOWER(email)`` để chặn trùng do khác hoa/thường.

Mọi chỗ tạo hoặc tra cứu người dùng phải đi qua module này, đừng gọi thẳng
``User.objects.create_user()`` — nếu không sẽ sinh ra user có username không
phải email và phá vỡ giả định trên.
"""
import logging

from django.contrib.auth.models import User
from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from django.db import transaction
from django.db.models.functions import Lower

logger = logging.getLogger(__name__)

MAX_EMAIL_LENGTH = 150  # giới hạn của trường username trong Django


class InvalidEmail(ValueError):
    """Email không hợp lệ hoặc quá dài để làm danh tính."""


class EmailAlreadyUsed(ValueError):
    """Đã có người dùng khác dùng email này."""


def normalize_email(email):
    """Chuẩn hoá email về dạng dùng để so khớp: bỏ khoảng trắng, chữ thường."""
    return str(email or '').strip().lower()


def clean_email(email):
    """Chuẩn hoá và kiểm tra hợp lệ, trả về email đã chuẩn hoá."""
    normalized = normalize_email(email)
    if not normalized:
        raise InvalidEmail('Email không được để trống.')
    if len(normalized) > MAX_EMAIL_LENGTH:
        raise InvalidEmail(f'Email vượt quá {MAX_EMAIL_LENGTH} ký tự.')
    try:
        validate_email(normalized)
    except ValidationError:
        raise InvalidEmail(f'Email không hợp lệ: {email}')
    return normalized


def get_user_by_email(email, active_only=True):
    """
    Tìm người dùng theo email, không phân biệt hoa thường.

    Trả về ``None`` nếu không có, hoặc nếu có nhiều hơn một (dữ liệu cũ trước
    khi có unique index) — không đoán bừa khi danh tính nhập nhằng.
    """
    normalized = normalize_email(email)
    if not normalized:
        return None

    queryset = User.objects.annotate(email_lower=Lower('email')).filter(email_lower=normalized)
    if active_only:
        queryset = queryset.filter(is_active=True)

    candidates = list(queryset[:2])
    if len(candidates) == 1:
        return candidates[0]
    if len(candidates) > 1:
        logger.error('Email %s đang gắn với %d người dùng — từ chối đăng nhập', normalized, len(candidates))
    return None


def create_user_by_email(email, password=None, first_name='', last_name='', **extra):
    """
    Tạo người dùng với email làm danh tính (``username == email``).

    ``password=None`` tạo tài khoản chỉ đăng nhập được bằng Google
    (``set_unusable_password``), đúng cho quy trình mời nhân viên.
    """
    normalized = clean_email(email)

    if User.objects.filter(username__iexact=normalized).exists() or get_user_by_email(
        normalized, active_only=False
    ):
        raise EmailAlreadyUsed(f'Email {normalized} đã được sử dụng.')

    user = User(
        username=normalized,
        email=normalized,
        first_name=first_name[:150],
        last_name=last_name[:150],
        **extra,
    )
    if password:
        user.set_password(password)
    else:
        user.set_unusable_password()
    user.save()
    return user


@transaction.atomic
def ensure_user_workspace(
    user,
    *,
    source='email_identity',
    display_name='',
    code_prefix='WORKSPACE',
):
    """
    Bảo đảm một tài khoản email có không gian dữ liệu riêng để dùng ngay.

    ``Company`` vẫn được giữ như ranh giới tenant nội bộ, nhưng người dùng
    không phải tạo/chọn công ty. Nếu tài khoản đã từng bị vô hiệu hoá role hoặc
    workspace thì không tự tạo cái mới để lách chính sách khoá.
    """
    from core.admin_models import Company, UserRole

    if (
        user is None
        or not getattr(user, 'is_active', False)
        or getattr(user, 'is_superuser', False)
    ):
        return None

    active_role = (
        UserRole.objects.filter(
            user=user,
            is_active=True,
            company__is_active=True,
        )
        .select_related('company')
        .first()
    )
    if active_role:
        return active_role.company

    # Có phân quyền cũ nhưng đã bị khoá: không tự cấp tenant khác.
    if UserRole.objects.filter(user=user).exists():
        return None

    try:
        email = clean_email(user.email)
    except InvalidEmail:
        # Tài khoản legacy không có email vẫn đăng nhập được, nhưng không đủ
        # danh tính để tự sinh tenant.
        return None
    owner_name = (
        str(display_name or '').strip()
        or user.get_full_name().strip()
        or email.split('@', 1)[0]
    )
    company, _ = Company.objects.get_or_create(
        code=f'{code_prefix}-{user.pk}',
        defaults={
            'name': f'Không gian của {owner_name}'[:255],
            'slug': f'workspace-{user.pk}',
            'contact_email': email,
            'description': 'Không gian được tạo tự động từ tài khoản email.',
            'is_active': True,
            'metadata': {
                'auto_provisioned': True,
                'source': source,
            },
            'created_by': user,
        },
    )
    if not company.is_active:
        return None

    UserRole.objects.update_or_create(
        user=user,
        company=company,
        defaults={
            'role': 'admin',
            'is_active': True,
            'created_by': user,
        },
    )
    return company


# Vai trò càng cao càng được coi là chủ sở hữu khi một công ty có nhiều người.
_OWNER_ROLE_PRIORITY = {'admin': 0, 'manager': 1, 'agent': 2, 'viewer': 3}


def owner_for_company(company):
    """
    Tài khoản đại diện cho một công ty.

    Tầng bot/intent đã chuyển sang khoá theo tài khoản, nhưng ``ApiToken`` và
    một số đường gọi cũ vẫn cầm ``Company``. Hàm này là chỗ dịch duy nhất giữa
    hai cách khoá, để logic ưu tiên vai trò không bị chép ra nhiều nơi.

    Trả ``None`` khi công ty không có ai đang hoạt động — người gọi phải tự
    quyết định, tuyệt đối không rơi về một công ty mặc định nào.
    """
    if company is None:
        return None

    from core.admin_models import UserRole

    roles = list(
        UserRole.objects.filter(company=company, is_active=True).select_related('user')
    )
    if not roles:
        return None
    roles.sort(key=lambda item: _OWNER_ROLE_PRIORITY.get(item.role, 99))
    return roles[0].user


@transaction.atomic
def provision_google_identity(identity):
    """
    Tự cấp tài khoản cho một Google identity đã được xác thực.

    Multi-tenant scoping vẫn cần ``Company`` ở tầng dữ liệu, nên người dùng
    không phải tự chọn/gán công ty: hệ thống tạo một workspace cá nhân và gán
    họ làm admin. Hàm idempotent, đăng nhập lại không sinh thêm workspace.

    User đã bị vô hiệu hoá không bao giờ được tự kích hoạt lại.
    Superuser hiện có giữ nguyên quyền toàn hệ thống và không bị ép tạo company.
    """
    email = clean_email(identity.get('email'))
    first_name = str(identity.get('given_name') or '').strip()[:150]
    last_name = str(identity.get('family_name') or '').strip()[:150]
    full_name = (
        str(identity.get('full_name') or '').strip()
        or ' '.join(part for part in (first_name, last_name) if part).strip()
        or email.split('@', 1)[0]
    )

    user = get_user_by_email(email, active_only=False)
    created = False
    if user is None:
        # username=email là unique; get_or_create làm callback retry/concurrent
        # không tạo hai tài khoản cho cùng một danh tính.
        user, created = User.objects.get_or_create(
            username=email,
            defaults={
                'email': email,
                'first_name': first_name,
                'last_name': last_name,
                'is_active': True,
                'is_staff': False,
                'is_superuser': False,
            },
        )
        if created:
            user.set_unusable_password()
            user.save(update_fields=['password'])
        elif user.email and normalize_email(user.email) != email:
            # Không gắn Google identity vào một tài khoản có username trùng
            # nhưng email sở hữu thực tế khác.
            raise EmailAlreadyUsed(f'Email {email} xung đột với tài khoản hiện có.')

    if not user.is_active:
        return None

    # Tài khoản cũ có username trùng email nhưng trường email còn trống.
    updates = []
    if not user.email:
        user.email = email
        updates.append('email')
    if not user.first_name and first_name:
        user.first_name = first_name
        updates.append('first_name')
    if not user.last_name and last_name:
        user.last_name = last_name
        updates.append('last_name')
    if updates:
        user.save(update_fields=updates)

    if user.is_superuser:
        return user

    ensure_user_workspace(
        user,
        source='google_oauth',
        display_name=full_name,
        code_prefix='GOOGLE',
    )
    return user


def change_user_email(user, email):
    """Đổi email đăng nhập của một người dùng (đồng bộ luôn username)."""
    normalized = clean_email(email)

    clash = User.objects.filter(username__iexact=normalized).exclude(pk=user.pk).exists()
    if clash or (get_user_by_email(normalized, active_only=False) or user).pk != user.pk:
        raise EmailAlreadyUsed(f'Email {normalized} đã được sử dụng.')

    user.username = normalized
    user.email = normalized
    user.save(update_fields=['username', 'email'])
    return user


def display_name(user):
    """Tên hiển thị ưu tiên họ tên, không có thì dùng email."""
    if user is None:
        return ''
    return user.get_full_name() or user.email or user.username
