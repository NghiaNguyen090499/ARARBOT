"""
Tóm tắt lịch sử khách hàng (core/customer_summary.py) cho hồ sơ đã có.

    manage.py summarize_customers --company ircvn --dry-run        # đếm, không gọi mô hình
    manage.py summarize_customers --company ircvn --with-phone     # khách gọi được trước
    manage.py summarize_customers --company ircvn --workers 4
    manage.py summarize_customers --company ircvn --force          # viết lại từ đầu

Idempotent: hồ sơ không có tin nhắn mới sau mốc tóm tắt thì bỏ qua, nên chạy lại
chỉ tốn lượt gọi cho phần thực sự mới.
"""
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import timedelta

from django.core.management.base import BaseCommand, CommandError
from django.db import close_old_connections
from django.db.models import Count, F, Q
from django.utils import timezone

from core.admin_models import Company
from core.customer_summary import MIN_MESSAGES, summarize_customer
from core.models import Customer, Message


class Command(BaseCommand):
    help = 'Tóm tắt lịch sử khách hàng bằng LLM'

    def add_arguments(self, parser):
        parser.add_argument('--company', required=True, help='Mã công ty (Company.code)')
        parser.add_argument('--with-phone', action='store_true', help='Chỉ khách đã có SĐT')
        parser.add_argument('--days', type=int, help='Chỉ hội thoại có tin nhắn trong N ngày')
        parser.add_argument('--limit', type=int, help='Tối đa bao nhiêu hồ sơ')
        parser.add_argument('--workers', type=int, default=4, help='Số lượt gọi song song (1–8)')
        parser.add_argument('--force', action='store_true', help='Viết lại từ đầu, bỏ bản cũ')
        parser.add_argument('--dry-run', action='store_true', help='Chỉ đếm')

    def handle(self, *args, **opts):
        company = Company.objects.filter(code=opts['company']).first()
        if company is None:
            raise CommandError(f"Không có công ty mã {opts['company']!r}")

        qs = Customer.objects.filter(company=company).select_related('conversation', 'company')
        if opts['with_phone']:
            qs = qs.exclude(phone='')
        if opts['days']:
            qs = qs.filter(conversation__last_message_at__gte=timezone.now() - timedelta(days=opts['days']))
        if not opts['force']:
            # Chỉ những hồ sơ có tin nhắn sau mốc tóm tắt (hoặc chưa từng tóm tắt).
            qs = qs.filter(
                Q(history_summary_until__isnull=True)
                | Q(conversation__last_message_at__gt=F('history_summary_until'))
            )
        qs = qs.order_by(F('conversation__last_message_at').desc(nulls_last=True))
        if opts['limit']:
            qs = qs[:opts['limit']]
        customers = list(qs)

        counts = dict(
            Message.objects.filter(session_id__in=[c.conversation.session_id for c in customers])
            .values_list('session_id').annotate(n=Count('id')).values_list('session_id', 'n')
        )
        eligible = [c for c in customers if c.history_summary or counts.get(c.conversation.session_id, 0) >= MIN_MESSAGES]
        total_msgs = sum(counts.get(c.conversation.session_id, 0) for c in eligible)
        self.stdout.write(
            f'{company.code}: {len(customers)} hồ sơ có tin mới · {len(eligible)} đủ dài để tóm tắt '
            f'(≥{MIN_MESSAGES} tin) · ~{total_msgs} tin nhắn'
        )
        if opts['dry_run']:
            return

        workers = max(1, min(int(opts['workers']), 8))
        results = {}

        def run(customer):
            close_old_connections()
            try:
                return summarize_customer(customer, force=opts['force'])
            finally:
                close_old_connections()

        done = 0
        with ThreadPoolExecutor(max_workers=workers) as pool:
            futures = [pool.submit(run, c) for c in eligible]
            for future in as_completed(futures):
                try:
                    status = future.result()
                except Exception as exc:  # một hồ sơ hỏng không dừng cả lượt
                    status = 'error'
                    self.stderr.write(f'  ✗ {exc}')
                results[status] = results.get(status, 0) + 1
                done += 1
                if done % 100 == 0:
                    self.stdout.write(f'  … {done}/{len(eligible)} {results}')

        self.stdout.write(self.style.SUCCESS(f'Xong: {results}'))
        if results.get('error'):
            self.stdout.write(self.style.WARNING(
                f"  {results['error']} hồ sơ gọi mô hình lỗi — bản cũ được giữ; chạy lại lệnh để thử tiếp."
            ))
