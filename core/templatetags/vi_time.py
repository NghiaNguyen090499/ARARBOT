"""
``{{ dt|since }}`` — khoảng thời gian tiếng Việt, một đơn vị: "5 phút", "2 ngày".

Bản dịch tiếng Việt đi kèm Django không có các chuỗi của ``timesince``, nên
``{{ dt|timesince }}`` in ra "23 hours, 22 minutes trước" trên mọi trang. Một
đơn vị là đủ cho người đọc ("chờ 2 ngày" chứ không phải "2 ngày, 6 giờ").

Thư viện này nằm trong ``TEMPLATES['OPTIONS']['builtins']`` nên không cần
``{% load %}``.
"""
from datetime import datetime

from django import template
from django.utils import timezone

register = template.Library()

_UNITS = (
    (365 * 24 * 3600, 'năm'),
    (30 * 24 * 3600, 'tháng'),
    (7 * 24 * 3600, 'tuần'),
    (24 * 3600, 'ngày'),
    (3600, 'giờ'),
    (60, 'phút'),
)


@register.filter(name='since')
def since(value, now=None):
    if not isinstance(value, datetime):
        return ''
    now = now or timezone.now()
    if timezone.is_naive(value) and timezone.is_aware(now):
        value = timezone.make_aware(value, timezone.get_current_timezone())
    seconds = int((now - value).total_seconds())
    if seconds < 60:
        return 'vừa xong' if seconds >= 0 else ''
    for size, unit in _UNITS:
        if seconds >= size:
            return f'{seconds // size} {unit}'
    return ''


@register.filter(name='ago')
def ago(value):
    """``{{ dt|ago }}`` — "5 phút trước", hoặc "vừa xong"."""
    text = since(value)
    if not text or text == 'vừa xong':
        return text
    return f'{text} trước'
