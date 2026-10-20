"""
Phân quyền cho các trang marketing nội bộ của ARAR (/fanpage/, /bai-viet/).

"Soạn ≠ duyệt":

* admin   — soạn, sửa, duyệt / xuất bản / hẹn giờ, gỡ.
* manager — soạn và sửa nháp, gửi duyệt; KHÔNG được đưa nội dung ra công khai.
* agent   — chỉ xem.
* viewer / người ngoài — không thấy trang.

Vai trò lấy từ ``UserRole`` trong công ty nội bộ ``FANPAGE_COMPANY_SLUG``;
superuser luôn là admin. Đây là kênh của chính ARAR chứ không phải của khách,
nên không dùng phạm vi công ty theo session như các trang vận hành.
"""
from django.conf import settings


def marketing_role(user):
    """'admin' | 'manager' | 'agent' | None."""
    if not user or not getattr(user, 'is_authenticated', False):
        return None
    if user.is_superuser:
        return 'admin'
    slug = getattr(settings, 'FANPAGE_COMPANY_SLUG', '')
    if not slug:
        return None

    from .admin_models import UserRole

    role = (
        UserRole.objects.filter(user=user, company__slug=slug, is_active=True)
        .values_list('role', flat=True)
        .first()
    )
    return role if role in ('admin', 'manager', 'agent') else None


def can_edit(role):
    return role in ('admin', 'manager')


def can_publish(role):
    return role == 'admin'
