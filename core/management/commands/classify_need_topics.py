"""
Phân loại chủ đề nhu cầu cho hồ sơ khách còn thiếu hoặc đã cũ.

    manage.py classify_need_topics --company ircvn             # chỉ phần còn thiếu/cũ
    manage.py classify_need_topics --company ircvn --force     # phân loại lại tất cả
    manage.py classify_need_topics --company ircvn --dry-run   # đếm, không gọi mô hình
    manage.py classify_need_topics --all --limit 500

Idempotent: chạy lại chỉ tốn lượt gọi cho phần thực sự thay đổi. Cũng là cách
"thử lại" những hồ sơ đang mang kết quả dự phòng từ bảng từ khoá.
"""
from django.core.management.base import BaseCommand, CommandError

from core.admin_models import Company
from core.models import Customer
from core.need_topics import BATCH_SIZE, _needs_work, classify_customers, taxonomy_for


class Command(BaseCommand):
    help = 'Phân loại chủ đề nhu cầu khách bằng LLM (core/need_topics.py)'

    def add_arguments(self, parser):
        target = parser.add_mutually_exclusive_group(required=True)
        target.add_argument('--company', help='Mã công ty (Company.code)')
        target.add_argument('--all', action='store_true', help='Mọi công ty đang hoạt động')
        parser.add_argument('--force', action='store_true', help='Phân loại lại cả hồ sơ đã xong')
        parser.add_argument('--limit', type=int, default=None, help='Tối đa bao nhiêu hồ sơ')
        parser.add_argument('--dry-run', action='store_true', help='Chỉ đếm, không gọi mô hình')

    def handle(self, *args, **opts):
        if opts['company']:
            companies = list(Company.objects.filter(code=opts['company']))
            if not companies:
                raise CommandError(f"Không có công ty mã {opts['company']!r}")
        else:
            companies = list(Company.objects.filter(is_active=True))

        for company in companies:
            qs = Customer.objects.filter(company=company).exclude(needs_latest='')
            taxonomy = taxonomy_for(company)
            if opts['dry_run']:
                rows = list(qs.values('needs_latest', 'need_topic_source', 'need_topic_hash'))
                todo = [r for r in rows if _needs_work(r, taxonomy, opts['force'])]
                distinct = len({r['needs_latest'].strip() for r in todo})
                self.stdout.write(
                    f'{company.code}: {len(rows)} hồ sơ có nhu cầu, {len(todo)} cần phân loại '
                    f'({distinct} câu khác nhau ≈ {-(-distinct // BATCH_SIZE)} lượt gọi) · bộ chủ đề: {taxonomy.source}'
                )
                continue
            stats = classify_customers(qs, force=opts['force'], limit=opts['limit'])
            self.stdout.write(self.style.SUCCESS(
                f"{company.code}: mô hình {stats['llm']} · dự phòng từ khoá {stats['rules']} · "
                f"bỏ qua (đã xong) {stats['skipped']} · {stats['calls_texts']} câu gửi đi"
            ))
            if stats['rules']:
                self.stdout.write(self.style.WARNING(
                    f"  {stats['rules']} hồ sơ đang dùng kết quả dự phòng — chạy lại lệnh này để mô hình phân loại."
                ))
