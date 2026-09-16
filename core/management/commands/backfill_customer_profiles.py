"""
Chạy trích xuất hồ sơ trên các hội thoại đã có.

Tín hiệu ``post_save`` chỉ bắt tin nhắn *mới*, nên sau khi bật đường nạp,
những hội thoại tích luỹ từ trước vẫn không có hồ sơ. Lệnh này quét lại chúng
một lần.

Idempotent: chạy lại chỉ lấp thêm ô còn trống, không nhân bản hồ sơ và không
ghi đè dữ liệu người trực đã nhập (xem ``customer_ingest.apply_profile``).
"""
from django.core.management.base import BaseCommand, CommandError
from django.db.models import Count
from django.utils import timezone


class Command(BaseCommand):
    help = 'Trích xuất hồ sơ khách từ các hội thoại đã có trong cơ sở dữ liệu.'

    def add_arguments(self, parser):
        parser.add_argument(
            '--company',
            help='Chỉ chạy cho một công ty (slug hoặc code). Mặc định: tất cả.',
        )
        parser.add_argument(
            '--days',
            type=int,
            help='Chỉ lấy hội thoại có tin nhắn trong N ngày gần đây.',
        )
        parser.add_argument(
            '--limit',
            type=int,
            help='Dừng sau N hội thoại. Dùng để chạy thử trước khi quét cả kho.',
        )
        parser.add_argument(
            '--create-contacts',
            action='store_true',
            help=(
                'Mở hồ sơ cho cả khách chưa cho số điện thoại (định danh bằng '
                'id kênh). Mặc định chỉ tạo mới khi đã có SĐT, nhưng hồ sơ đã '
                'tồn tại thì luôn được cập nhật.'
            ),
        )
        parser.add_argument(
            '--dry-run',
            action='store_true',
            help='Chỉ đọc và báo cáo, không ghi gì.',
        )

    def handle(self, *args, **options):
        from datetime import timedelta

        from core.admin_models import Company
        from core.customer_ingest import apply_profile, find_sales_customer
        from core.models import Conversation
        from core.profile_extraction import extract_profile

        conversations = (
            Conversation.objects.select_related('company')
            .filter(company__isnull=False)
            .order_by('-last_message_at')
        )

        if options['company']:
            company = (
                Company.objects.filter(slug=options['company']).first()
                or Company.objects.filter(code=options['company']).first()
            )
            if company is None:
                raise CommandError(f"Không tìm thấy công ty: {options['company']}")
            conversations = conversations.filter(company=company)
            self.stdout.write(f'Phạm vi: {company.name}')
        else:
            self.stdout.write('Phạm vi: tất cả công ty')

        if options['days']:
            cutoff = timezone.now() - timedelta(days=options['days'])
            conversations = conversations.filter(last_message_at__gte=cutoff)

        # Hội thoại không có tin nhắn nào thì không có gì để đọc.
        conversations = conversations.annotate(message_count=Count('id'))

        total = conversations.count()
        limit = options['limit']
        if limit:
            conversations = conversations[:limit]
        self.stdout.write(
            f'Số hội thoại sẽ quét: {min(total, limit) if limit else total} / {total}'
        )

        scanned = 0
        found = 0
        applied = 0
        with_phone = 0
        leads = 0
        failures = 0
        skipped_no_phone = 0

        for conversation in conversations.iterator(chunk_size=200):
            scanned += 1
            try:
                profile = extract_profile(conversation)
            except Exception as exc:
                failures += 1
                self.stderr.write(f'  ✗ {conversation.session_id}: {exc}')
                continue

            if profile is None:
                continue
            found += 1
            if profile.get('phone'):
                with_phone += 1

            # Một cái tên hiển thị Facebook chưa phải khách hàng có thể chăm:
            # sales không gọi được, không nhắn lại được ngoài kênh đó. Mặc định
            # không biến mọi người từng nhắn tin thành một dòng trong /sales/;
            # nhưng hồ sơ đã tồn tại thì vẫn được lấp thêm thông tin.
            if not options['create_contacts'] and not profile.get('phone'):
                existing = find_sales_customer(
                    conversation.company, conversation=conversation
                )
                if existing is None:
                    skipped_no_phone += 1
                    continue

            if options['dry_run']:
                continue

            try:
                _, sales_customer, lead = apply_profile(conversation, profile)
            except Exception as exc:
                failures += 1
                self.stderr.write(f'  ✗ {conversation.session_id}: {exc}')
                continue

            if sales_customer is not None:
                applied += 1
            if lead is not None:
                leads += 1

            if scanned % 200 == 0:
                self.stdout.write(f'  … đã quét {scanned}, ghi {applied}')

        self.stdout.write('')
        self.stdout.write(f'Đã quét          {scanned}')
        self.stdout.write(f'Đọc ra hồ sơ     {found}')
        self.stdout.write(f'  trong đó có SĐT {with_phone}')
        if skipped_no_phone:
            self.stdout.write(
                f'Bỏ qua (chưa có SĐT, chưa có hồ sơ) {skipped_no_phone}'
                ' — dùng --create-contacts nếu muốn mở hồ sơ cho cả nhóm này'
            )
        if options['dry_run']:
            self.stdout.write(self.style.WARNING('Chế độ thử — không ghi gì.'))
        else:
            self.stdout.write(f'Đã ghi hồ sơ     {applied}')
            self.stdout.write(f'Lead tạo mới     {leads}')
        if failures:
            self.stdout.write(self.style.ERROR(f'Lỗi              {failures}'))
