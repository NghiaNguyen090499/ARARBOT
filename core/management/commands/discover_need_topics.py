"""
Để mô hình đề xuất bộ chủ đề nhu cầu từ những câu khách thực sự đã hỏi.

    manage.py discover_need_topics --company ircvn            # xem đề xuất
    manage.py discover_need_topics --company ircvn --apply    # lưu + phân loại lại

Bộ chủ đề lưu ở Company.metadata['need_taxonomy']. Thay bộ chủ đề làm mọi kết
quả cũ hết hạn (mã băm đổi), nên --apply phân loại lại toàn bộ công ty.
"""
from django.core.management.base import BaseCommand, CommandError
from django.db.models import Count

from core.admin_models import Company
from core.models import Customer
from core.need_topics import classify_customers, discover_taxonomy, save_taxonomy, taxonomy_for


class Command(BaseCommand):
    help = 'Đề xuất bộ chủ đề nhu cầu cho một công ty bằng LLM'

    def add_arguments(self, parser):
        parser.add_argument('--company', required=True, help='Mã công ty (Company.code)')
        parser.add_argument('--sample', type=int, default=300, help='Số câu khác nhau gửi cho mô hình')
        parser.add_argument('--apply', action='store_true', help='Lưu bộ đề xuất và phân loại lại')

    def handle(self, *args, **opts):
        company = Company.objects.filter(code=opts['company']).first()
        if company is None:
            raise CommandError(f"Không có công ty mã {opts['company']!r}")

        texts = list(
            Customer.objects.filter(company=company).exclude(needs_latest='')
            .values_list('needs_latest').annotate(n=Count('id')).order_by('-n')
            .values_list('needs_latest', 'n')[:opts['sample']]
        )
        if len(texts) < 20:
            raise CommandError(f'Mới có {len(texts)} câu nhu cầu — quá ít để đề xuất bộ chủ đề.')

        current = taxonomy_for(company)
        proposed = discover_taxonomy(company, texts)
        if proposed is None:
            raise CommandError('Mô hình không trả được đề xuất (xem log).')

        self.stdout.write(f'Bộ hiện tại ({current.source}): ' + ', '.join(current.topic_codes))
        self.stdout.write('Đề xuất:')
        for t in proposed.topics:
            mark = '' if t['code'] in current.topic_codes else '  [mới]'
            self.stdout.write(f"  {t['code']:<16} {t['label']}{mark}\n      {t['description']}")
        if proposed.regions:
            self.stdout.write('Vùng cơ thể: ' + ', '.join(f"{r['code']} ({r['label']})" for r in proposed.regions))

        if not opts['apply']:
            self.stdout.write(self.style.WARNING('Chưa lưu. Thêm --apply để dùng bộ này.'))
            return
        save_taxonomy(company, proposed)
        stats = classify_customers(Customer.objects.filter(company=company), force=True)
        self.stdout.write(self.style.SUCCESS(
            f"Đã lưu và phân loại lại: mô hình {stats['llm']} · dự phòng {stats['rules']}"
        ))
