"""Badge "Nhắc lại" cho danh sách hội thoại (core/followup.py)."""
from datetime import timedelta

from django import template
from django.utils import timezone

register = template.Library()

_BADGES = {
    'scheduled': ('Sắp nhắc', 'Bot sẽ xét nhắc lại khách này'),
    'pending_review': ('Chờ duyệt nhắc', 'Tin nhắc lại đang chờ nhân viên duyệt'),
    'sent': ('Đã nhắc', 'Đã nhắc lại, khách chưa trả lời'),
    'replied': ('Đã nhắc · trả lời', 'Khách đã trả lời tin nhắc lại'),
}


@register.simple_tag
def followup_badge(conv):
    """``(nhãn, mô tả)`` cho hội thoại Facebook có lần nhắc đang mở hoặc vừa gửi (48h), ngược lại None."""
    if getattr(conv, 'channel', '') != 'facebook':
        return None
    from core.models import FollowUp

    latest = (
        FollowUp.objects.filter(session_id=conv.session_id, created_at__gte=timezone.now() - timedelta(hours=48))
        .exclude(status__in=(FollowUp.STATUS_SKIPPED, FollowUp.STATUS_CANCELLED,
                             FollowUp.STATUS_EXPIRED, FollowUp.STATUS_FAILED))
        .order_by('-created_at').values('status', 'customer_replied_at').first()
    )
    if not latest:
        return None
    key = 'replied' if latest['status'] == 'sent' and latest['customer_replied_at'] else latest['status']
    return _BADGES.get(key)
