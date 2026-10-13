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

    # Số hội thoại liên tiếp không gọi được mô hình trước khi dừng hẳn.
    MODEL_FAILURE_LIMIT = 15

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
            '--since',
            help='Chỉ lấy hội thoại có tin nhắn từ thời điểm này (YYYY-MM-DD hoặc YYYY-MM-DDTHH:MM, giờ địa phương).',
        )
        parser.add_argument(
            '--since-outage',
            action='store_true',
            help=(
                'Chỉ lấy hội thoại có tin nhắn trong khung sự cố AI gần nhất '
                '(core/llm_health.py) — đúng những hội thoại đã bị đọc bằng từ khoá. '
                'Dùng kèm --refresh.'
            ),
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
            '--refresh',
            action='store_true',
            help=(
                'Ghi đè nhu cầu và sản phẩm của hồ sơ /customers/ do máy ghi, '
                'thay vì chỉ lấp ô trống. Cần khi bảng từ khoá cũ đã để lại '
                'những giá trị dở mà mô hình giờ đọc đúng hơn. KHÔNG đụng tới '
                'tên/SĐT/địa chỉ, và KHÔNG đụng tới bảng Sales.'
            ),
        )
        parser.add_argument(
            '--sleep',
            type=float,
            default=0.0,
            help=(
                'Nghỉ N giây giữa hai hội thoại. Dùng khi nhà cung cấp giới hạn '
                'tải bền (OpenRouter trả 402 in_flight_budget_exhausted sau vài '
                'trăm lượt liên tiếp). Mã đã tự thử lại; cờ này để chạy êm hơn '
                'nữa mà không phải chờ backoff.'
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
        from core.customer_ingest import (
            apply_profile,
            find_sales_customer,
            profile_is_model_backed,
        )
        from core.models import Conversation
        from core.profile_extraction import extract_profile, resolve_backend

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

        since = None
        if options['since_outage']:
            from django.db.models import Exists, OuterRef

            from core.llm_health import last_outage_window
            from core.models import Message
            from core.tasks import profile_extraction_debounce_seconds

            window = last_outage_window()
            if window is None:
                raise CommandError(
                    'Không có sự cố AI nào được ghi nhận. Dùng --since YYYY-MM-DD để chọn mốc tay.'
                )
            # Lượt đọc chạy sau tin nhắn cuối một khoảng gộp lượt, nên hội thoại
            # bị đọc trong sự cố có thể có tin cuối từ trước lúc sự cố bắt đầu.
            # Không lấy cả mọi hội thoại *từ* lúc đó tới giờ: sự cố 2 giây ngày
            # 12/10/2026 từng kéo theo cả một ngày hội thoại.
            start, end = window
            start -= timedelta(seconds=profile_extraction_debounce_seconds() + 60)
            in_window = Message.objects.filter(session_id=OuterRef('session_id'), ts__gte=start)
            if end is not None:
                in_window = in_window.filter(ts__lte=end)
            conversations = conversations.filter(Exists(in_window))
            self.stdout.write(
                f'Khung sự cố: {timezone.localtime(start):%H:%M:%S %d/%m/%Y} → '
                + (f'{timezone.localtime(end):%H:%M:%S %d/%m/%Y}' if end else 'nay')
            )
        elif options['since']:
            from django.utils.dateparse import parse_date, parse_datetime
            raw = options['since']
            since = parse_datetime(raw) or (
                timezone.datetime.combine(parse_date(raw), timezone.datetime.min.time())
                if parse_date(raw) else None
            )
            if since is None:
                raise CommandError(f'--since không đọc được: {raw!r}')
            if timezone.is_naive(since):
                since = timezone.make_aware(since, timezone.get_current_timezone())
        if since is not None:
            conversations = conversations.filter(last_message_at__gte=since)
            self.stdout.write(f'Từ: {timezone.localtime(since):%H:%M %d/%m/%Y}')

        # Hội thoại không có tin nhắn nào thì không có gì để đọc.
        conversations = conversations.annotate(message_count=Count('id'))

        total = conversations.count()
        limit = options['limit']
        if limit:
            conversations = conversations[:limit]
        self.stdout.write(
            f'Số hội thoại sẽ quét: {min(total, limit) if limit else total} / {total}'
        )

        run_started = timezone.now()

        if options['refresh']:
            # Nói trước phạm vi, vì đây là lần duy nhất trong cả đường nạp có
            # quyền ghi đè dữ liệu đã có.
            self.stdout.write(self.style.WARNING(
                'Chế độ làm mới: sẽ GHI ĐÈ "nhu cầu" và "sản phẩm quan tâm" '
                'của hồ sơ ở /customers/ có nguồn do máy ghi.'
            ))
            self.stdout.write(
                '  Không đụng: tên, SĐT, địa chỉ, và toàn bộ bảng Sales '
                '(/sales/ lấy dữ liệu từ Google Sheet do người nhập).'
            )

        # Cầu dao. Khi nhà cung cấp hết credit nó trả 402 cho mọi lượt, và
        # extract_profile lặng lẽ rơi về bảng từ khoá: lệnh vẫn chạy hết 2.500
        # hội thoại, vẫn báo thành công, nhưng dữ liệu ghi ra là chất lượng
        # bảng từ khoá chứ không phải chất lượng mô hình. Thà dừng và nói ra.
        model_backend = resolve_backend()
        expect_model = model_backend != 'rules'
        consecutive_without_model = 0

        scanned = 0
        found = 0
        refreshed = 0
        applied = 0  # số hồ sơ Sales được tạo hoặc cập nhật
        with_phone = 0
        leads = 0
        failures = 0
        skipped_no_phone = 0

        import time

        pace = max(0.0, float(options['sleep'] or 0.0))

        for conversation in conversations.iterator(chunk_size=200):
            if pace and scanned:
                time.sleep(pace)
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

            if expect_model:
                if profile_is_model_backed(profile):
                    consecutive_without_model = 0
                else:
                    consecutive_without_model += 1
                    if consecutive_without_model >= self.MODEL_FAILURE_LIMIT:
                        raise CommandError(
                            f'Dừng: {self.MODEL_FAILURE_LIMIT} hội thoại liên tiếp '
                            f'không gọi được mô hình (backend={model_backend}). '
                            'Xem log phía trên để biết lý do - thường là hết credit '
                            '(402) hoặc sai khoá (401). Đã ghi được '
                            f'{refreshed} hồ sơ; chạy lại sau khi khắc phục, lệnh '
                            'này idempotent nên phần đã xong không bị làm lại hỏng.'
                        )
            if profile.get('phone'):
                with_phone += 1

            # Quy tắc "chưa có số thì chưa vào bảng Sales" nằm trong
            # apply_profile() để tác vụ nền và lệnh này hành xử giống nhau.
            if not options['create_contacts'] and not profile.get('phone'):
                if find_sales_customer(conversation.company, conversation=conversation) is None:
                    skipped_no_phone += 1

            if options['dry_run']:
                continue

            try:
                customer, sales_customer, lead = apply_profile(
                    conversation,
                    profile,
                    create_contacts=options['create_contacts'],
                    refresh=options['refresh'],
                )
            except Exception as exc:
                failures += 1
                self.stderr.write(f'  ✗ {conversation.session_id}: {exc}')
                continue

            # apply_profile chỉ lưu khi thực sự có gì đổi, nên updated_at là
            # dấu hiệu đáng tin hơn là đếm số lần gọi.
            if customer is not None and customer.updated_at >= run_started:
                refreshed += 1
            if customer is not None:
                # Cùng việc tác vụ nền làm sau mỗi lượt đọc: nhu cầu đổi thì chủ đề
                # phải được phân loại lại, nếu không trang hiện chủ đề của câu cũ.
                from core.need_topics import classify_customer_safely
                classify_customer_safely(customer)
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
                f'Chưa có SĐT nên không vào bảng Sales {skipped_no_phone}'
                ' — hồ sơ hội thoại ở /customers/ vẫn được ghi.'
                ' Dùng --create-contacts nếu muốn đưa cả nhóm này vào /sales/'
            )
        if options['dry_run']:
            self.stdout.write(self.style.WARNING('Chế độ thử — không ghi gì.'))
        else:
            self.stdout.write(f'Hồ sơ /customers/ có thay đổi  {refreshed}')
            self.stdout.write(f'Đã ghi hồ sơ     {applied}')
            self.stdout.write(f'Lead tạo mới     {leads}')
        if failures:
            self.stdout.write(self.style.ERROR(f'Lỗi              {failures}'))
        if options['since_outage'] and not options['dry_run'] and not failures:
            from core.llm_health import mark_outage_backfilled
            mark_outage_backfilled()
            self.stdout.write('Đã đánh dấu sự cố là đã đọc lại — dải nhắc trên giao diện sẽ tắt.')
