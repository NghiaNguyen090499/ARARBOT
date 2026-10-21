"""
Nhắc sale mỗi sáng: những lead "Mới" đã quá 24 giờ chưa ai đánh dấu xử lý.

Sinh ra vì một lead từ 04/09 nằm "Mới" suốt 6 tuần mà không ai biết. Chỉ gửi khi
có lead tồn đọng và đã cấu hình email (LEAD_NOTIFY_EMAILS + EMAIL_HOST_USER).

    python manage.py lead_followup_reminder
"""
from datetime import timedelta

from django.core.management.base import BaseCommand
from django.utils import timezone

from core.lead_capture import notify_configured, send_lead_email
from core.models import MarketingLead


class Command(BaseCommand):
    help = 'Email nhắc các lead "Mới" quá 24 giờ chưa xử lý.'

    def handle(self, *args, **options):
        cutoff = timezone.now() - timedelta(hours=24)
        stale = list(MarketingLead.objects.filter(status='new', created_at__lt=cutoff).order_by('created_at'))
        if not stale:
            self.stdout.write('Không có lead tồn đọng.')
            return
        if not notify_configured():
            self.stdout.write(f'{len(stale)} lead tồn đọng nhưng chưa cấu hình email báo lead.')
            return
        lines = []
        for lead in stale:
            age = (timezone.now() - lead.created_at).days
            lines.append(f'- {lead.name} · {lead.phone} · {lead.industry or "-"} · từ {timezone.localtime(lead.created_at):%d/%m %H:%M} ({age} ngày)')
        from django.conf import settings
        host = (getattr(settings, 'SEO_CANONICAL_HOST', '') or '').rstrip('/')
        body = (
            f'Còn {len(stale)} khách để lại số trên website mà chưa ai đánh dấu đã liên hệ:\n\n'
            + '\n'.join(lines)
            + f'\n\nGọi lại rồi đổi trạng thái tại: {host}/marketing/#leads\n'
        )
        sent = send_lead_email(f'[Nhắc] {len(stale)} lead chưa xử lý', body)
        self.stdout.write('Đã gửi email nhắc.' if sent else 'Gửi email nhắc thất bại (xem log).')
