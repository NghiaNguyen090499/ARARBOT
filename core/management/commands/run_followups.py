"""
Nhắc lại khách Facebook im lặng — chạy mỗi 5 phút từ crontab host:

    */5 * * * * docker exec ararbot-asa-web-1 python manage.py run_followups

Bước A lên lịch các đợt im lặng mới, bước B xử lý bản ghi đến hạn (hỏi bot, gửi hoặc
đưa vào hàng chờ duyệt), cuối cùng đóng các bản chờ duyệt đã quá hạn 24h.
Xem core/followup.py.
"""
from django.core.management.base import BaseCommand
from django.utils import timezone

from core.followup import expire_pending_reviews, process_due, schedule_candidates


class Command(BaseCommand):
    help = 'Lên lịch và gửi tin nhắc lại cho khách Facebook im lặng.'

    def add_arguments(self, parser):
        parser.add_argument('--limit', type=int, default=50, help='Số bản ghi đến hạn xử lý mỗi lượt.')

    def handle(self, *args, **options):
        now = timezone.now()
        scheduled = schedule_candidates(now)
        processed = process_due(now, limit=options['limit'])
        expired = expire_pending_reviews(now)
        self.stdout.write(
            f'{timezone.localtime(now):%Y-%m-%d %H:%M} follow-up: '
            f'lên lịch {scheduled}, xử lý {processed}, hết hạn chờ duyệt {expired}'
        )
