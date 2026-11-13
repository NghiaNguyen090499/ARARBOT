"""
Gạt công tắc bot của các Facebook Page theo lịch giờ (vào ca bật, hết ca tắt).

Webhook và trang quản lý Page đã tự áp lịch khi có người/khách chạm vào, lệnh
này là chốt dự phòng để công tắc đổi đúng giờ kể cả khi không có tin nào tới.
Chạy mỗi phút bằng crontab trên host::

    * * * * * docker exec ararbot-asa-web-1 python manage.py apply_bot_schedules
"""
from django.core.management.base import BaseCommand

from core.facebook_models import FacebookPage
from core.facebook_views import apply_bot_schedule_to_switch


class Command(BaseCommand):
    help = 'Bật/tắt bot Facebook Page theo lịch giờ đã đặt.'

    def handle(self, *args, **options):
        changed = 0
        pages = FacebookPage.objects.filter(is_active=True).select_related('company')
        for page in pages:
            try:
                if apply_bot_schedule_to_switch(page):
                    changed += 1
                    state = 'bật' if page.metadata.get('facebook_bot_enabled') else 'tắt'
                    self.stdout.write(f'{page.page_name or page.page_id}: lịch tự {state} bot')
            except Exception as exc:  # một Page hỏng không được chặn các Page khác
                self.stderr.write(f'{page.page_id}: lỗi áp lịch: {exc}')
        if changed:
            self.stdout.write(f'Đã gạt công tắc {changed} Page.')
