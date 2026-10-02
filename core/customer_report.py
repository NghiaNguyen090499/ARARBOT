"""
Báo cáo khách hàng theo kỳ — trang /sales/report/.

Trang Khách hàng và Bảng Sales là công cụ làm việc: danh sách để gọi, lọc,
cập nhật trạng thái. Chúng không trả lời được câu hỏi một chủ doanh nghiệp hỏi
khi đọc báo cáo: *tháng này bao nhiêu người nhắn, bao nhiêu người để lại số,
họ hỏi gì, và trung tâm đã gọi lại được bao nhiêu*. Trên ASA, IRC có 614 cơ hội
nhưng cả 614 vẫn ở trạng thái "Mới" — các thẻ "Tỷ lệ chốt 0%", "Doanh thu 0đ"
đọc như thất bại trong khi thực ra chỉ là chưa ai cập nhật.

Mốc thời gian của mọi chỉ số là ``Conversation.created_at`` (lần đầu khách
nhắn). Không dùng ``Customer.created_at``: hồ sơ khách được dựng lại hàng loạt
bằng backfill, nên toàn bộ 2.397 hồ sơ IRC mang ngày tháng 9 dù hội thoại trải
từ 21/07. ``phone_collected_at`` cũng không dùng được — chỉ 69/418 hồ sơ có.

Mỗi chỉ số đếm trên cùng một nhóm người (cohort): những ai bắt đầu nhắn trong
kỳ. Nhờ vậy phễu luôn giảm dần và các tỉ lệ cộng trừ được với nhau.
"""
import re
import unicodedata
from dataclasses import dataclass
from datetime import date, datetime, timedelta

from django.db.models import Count, Q
from django.db.models.functions import ExtractHour, TruncDate, TruncWeek
from django.utils import timezone

from .company_scope import scope_queryset

# Giờ làm việc dùng để tách "ngoài giờ". Khớp mốc 8h–18h của báo cáo IRC
# 07/09 để hai báo cáo không lệch nhau.
BUSINESS_HOUR_START = 8
BUSINESS_HOUR_END = 18

# Trang báo cáo thường được in ra; danh sách đầy đủ nằm trong file .csv.
CALLBACK_LIST_LIMIT = 30

# Trạng thái lead cho biết đã có người của doanh nghiệp chạm tới khách.
CONTACTED_STATUSES = ('contacted', 'qualified', 'proposal', 'negotiation', 'deposit', 'won')
CLOSED_WON_STATUSES = ('deposit', 'won')

PERIOD_CHOICES = (
    ('7d', '7 ngày qua'),
    ('30d', '30 ngày qua'),
    ('this_month', 'Tháng này'),
    ('last_month', 'Tháng trước'),
    ('custom', 'Tuỳ chọn'),
)


# ---------------------------------------------------------------- bảng từ khoá dự phòng
#
# Chủ đề do LLM phân loại và lưu trên hồ sơ (core/need_topics.py). Bảng dưới
# đây chỉ còn là lưới an toàn khi gọi mô hình lỗi; kết quả của nó được đánh dấu
# need_topic_source='rules' và tự được mô hình phân loại lại ở lượt sau.

def _fold(text):
    """Chữ thường, bỏ dấu, đ→d: khách gõ không dấu vẫn khớp."""
    text = (text or '').lower().replace('đ', 'd')
    text = unicodedata.normalize('NFD', text)
    return ''.join(ch for ch in text if unicodedata.category(ch) != 'Mn')


@dataclass(frozen=True)
class Topic:
    code: str
    label: str
    patterns: tuple

    def matches(self, lower, folded):
        # Mẫu có dấu khớp trên chữ gốc, mẫu không dấu khớp trên chữ đã bỏ dấu.
        # Cần cả hai vì vài từ chỉ phân biệt được nhờ dấu: "gối" (khớp gối)
        # và "gói" (gói điều trị) bỏ dấu đều thành "goi". Mẫu bắt đầu bằng
        # "=" là chữ không dấu nhưng vẫn phải khớp trên chữ gốc: "vai" (bả vai)
        # khác "vài" (vài ngày).
        for pattern in self.patterns:
            if pattern.startswith('='):
                pattern, haystack = pattern[1:], lower
            else:
                haystack = folded if pattern.isascii() else lower
            if re.search(pattern, haystack):
                return True
        return False


def _first_match(topics, text):
    lower = (text or '').lower()
    folded = _fold(text)
    for topic in topics:
        if topic.matches(lower, folded):
            return topic.code
    return None


# Thứ tự là thứ tự ưu tiên: mỗi câu chỉ vào đúng một nhóm, để các thanh cộng
# lại đúng 100% và người đọc báo cáo không phải hỏi "sao tổng lớn hơn số khách".
# "Giảm giá" đứng trước "Giá"; "Đặt lịch" đứng đầu vì đó là tín hiệu mạnh nhất.
GENERIC_TOPICS = (
    Topic('booking', 'Đặt lịch / đặt chỗ', (
        r'dat lich', r'lich hen', r'len lich', r'dat hen', r'hen kham',
        r'dang k[yi] (kham|lich|tap)', r'\bdki\b', r'dat ban', r'dat cho',
    )),
    Topic('promo', 'Ưu đãi / giảm giá / bảo hiểm', (
        r'giam gia', r'uu dai', r'khuyen mai', r'bao hiem', r'tra gop',
    )),
    Topic('price', 'Hỏi giá / chi phí', (
        r'(?<!tham )\bgia\b(?! dinh)', r'chi phi', r'bao nhieu tien', r'\bphi\b',
        r'bang gia', r'hoc phi',
    )),
    Topic('location', 'Địa chỉ / giờ làm việc', (
        r'dia chi', r'o dau', r'co so', r'chi nhanh', r'gio lam viec',
        r'thoi gian lam viec', r'mo cua', r'khu vuc', r'\bnam o\b',
    )),
)

HEALTHCARE_TOPICS = GENERIC_TOPICS + (
    Topic('recovery_time', 'Thời gian / lộ trình phục hồi', (
        r'bao lau', r'lo trinh', r'thoi gian phuc hoi', r'mat bao',
    )),
    Topic('remote', 'Tập tại nhà / online / ở tỉnh', (
        r'online', r'tai nha', r'tu xa', r'o tinh', r'\bo xa\b', r'xa qua',
    )),
    Topic('services', 'Dịch vụ / chuyên khoa / bác sĩ', (
        r'gioi thieu', r'chuyen khoa', r'chuyen gia', r'dieu tri .*nao',
        r'chuong trinh', r'dich vu', r'chuan bi', r'\bbac si\b',
    )),
    Topic('condition', 'Kể tình trạng, xin tư vấn', (
        r'\bbi\b', r'\bdau\b', r'chan thuong', r'\bmo\b', r'phau thuat',
        r'\bdut\b', r'\brach\b', r'\bgay\b', r'thoai hoa', r'sung', r'teo co',
        r'tu van', r'viem', r'phuc hoi', r'vat ly tri lieu', r'\bkhop\b', r'tai bi',
        r'\bpain\b', r'\binjur', r'consult',
    )),
)

# Vùng cơ thể khách nhắc tới — câu hỏi riêng của ngành y, không có nghĩa với
# cửa hàng điện thoại, nên chỉ healthcare có.
BODY_REGIONS = (
    Topic('knee', 'Gối, dây chằng, sụn chêm', (
        r'gối', r'day chang', r'sun chem', r'\bacl\b', r'\bpcl\b', r'banh che', r'\bknee',
    )),
    Topic('ankle', 'Gân Achilles, cổ chân, bàn chân', (
        r'achil', r'achin', r'gan got', r'got chan', r'co chan', r'mat ca',
        r'ban chan', r'lat chan',
    )),
    Topic('shoulder_neck', 'Vai, cổ, gáy', (
        r'=\bvai\b', r'gáy', r'đau cổ', r'cot song co',
    )),
    Topic('back', 'Lưng, cột sống, đĩa đệm', (
        r'lưng', r'cot song', r'dia dem', r'thoat vi',
    )),
    Topic('hip_thigh', 'Hông, đùi', (
        # \b bắt buộc: không có nó thì "hông" khớp vào giữa chữ "không".
        r'\bhông\b', r'\bdui\b', r'khop hang', r'co khep',
    )),
    Topic('arm', 'Tay, khuỷu, cổ tay', (
        r'khuyu', r'co tay', r'ban tay', r'ngon tay', r'canh tay',
    )),
    Topic('muscle', 'Cơ (rách, căng, teo cơ)', (
        r'rach co', r'cang co', r'teo co', r'gian co',
    )),
)


def topics_for(industry):
    if industry == 'healthcare':
        return HEALTHCARE_TOPICS, BODY_REGIONS
    return GENERIC_TOPICS, ()


def classify_need(text, topics):
    return _first_match(topics, text) or 'other'


def classify_region(text, regions):
    return _first_match(regions, text)


# ---------------------------------------------------------------- kỳ báo cáo

@dataclass
class Period:
    code: str
    start: date   # ngày đầu, tính cả
    end: date     # ngày cuối, tính cả

    @property
    def days(self):
        return (self.end - self.start).days + 1

    def bounds(self):
        tz = timezone.get_current_timezone()
        start = timezone.make_aware(datetime.combine(self.start, datetime.min.time()), tz)
        end = timezone.make_aware(
            datetime.combine(self.end + timedelta(days=1), datetime.min.time()), tz
        )
        return start, end

    def previous(self):
        """Kỳ liền trước, cùng độ dài — mốc so sánh cho các thẻ chỉ số."""
        end = self.start - timedelta(days=1)
        return Period('previous', end - timedelta(days=self.days - 1), end)

    @property
    def label(self):
        return f'{self.start:%d/%m/%Y} – {self.end:%d/%m/%Y}'


def _parse_date(value):
    try:
        return datetime.strptime((value or '').strip(), '%Y-%m-%d').date()
    except ValueError:
        return None


def resolve_period(params, today=None):
    today = today or timezone.localdate()
    code = params.get('period') or '30d'

    if code == 'custom':
        start = _parse_date(params.get('date_from'))
        end = _parse_date(params.get('date_to'))
        if start and end:
            if start > end:
                start, end = end, start
            # Giữ trong một năm: kỳ dài hơn thì biểu đồ theo tuần cũng thành bụi.
            start = max(start, end - timedelta(days=365))
            return Period('custom', start, end)
        code = '30d'

    if code == '7d':
        return Period(code, today - timedelta(days=6), today)
    if code == 'this_month':
        return Period(code, today.replace(day=1), today)
    if code == 'last_month':
        end = today.replace(day=1) - timedelta(days=1)
        return Period(code, end.replace(day=1), end)
    return Period('30d', today - timedelta(days=29), today)


# ---------------------------------------------------------------- số liệu

def _pct(part, whole):
    return round(part * 100 / whole, 1) if whole else 0


def _delta(current, previous):
    """Chênh lệch so với kỳ trước; None khi kỳ trước không có gì để so."""
    if not previous:
        return None
    return round((current - previous) * 100 / previous)


def _cohort_counts(request, start, end):
    from .models import Conversation, Customer

    conversations = scope_queryset(Conversation.objects.all(), request).filter(
        created_at__gte=start, created_at__lt=end,
    )
    customers = scope_queryset(Customer.objects.all(), request).filter(
        conversation__in=conversations,
    )
    profile = customers.aggregate(
        need=Count('id', filter=~Q(needs_latest='')),
        phone=Count('id', filter=~Q(phone='')),
    )
    return conversations, customers, {
        'people': conversations.count(),
        'need': profile['need'] or 0,
        'phone': profile['phone'] or 0,
    }


def _lead_progress(request, conversations, customers):
    """
    Bao nhiêu khách trong nhóm đã được doanh nghiệp liên hệ / chốt.

    Lead nối với hội thoại qua FK ``conversation``, nhưng lead nhập tay hoặc
    import CSV thì không có FK đó — nên khớp thêm theo SĐT. Đếm theo khách,
    không theo lead: một khách có hai lead vẫn là một người.
    """
    from .sales_models import SalesLead

    phones = [p for p in customers.exclude(phone='').values_list('phone', flat=True)]
    leads = scope_queryset(SalesLead.objects.all(), request).filter(
        Q(conversation__in=conversations) | Q(customer__phone__in=phones)
    )
    stats = leads.aggregate(
        any=Count('customer', distinct=True),
        contacted=Count('customer', distinct=True, filter=Q(status__in=CONTACTED_STATUSES)),
        won=Count('customer', distinct=True, filter=Q(status__in=CLOSED_WON_STATUSES)),
    )
    return {key: value or 0 for key, value in stats.items()}


def _trend(conversations, customers, period):
    """Người nhắn mới và người để lại SĐT theo ngày (kỳ ≤ 45 ngày) hoặc tuần."""
    tz = timezone.get_current_timezone()
    weekly = period.days > 45
    trunc = TruncWeek if weekly else TruncDate

    people = dict(
        conversations.annotate(bucket=trunc('created_at', tzinfo=tz))
        .values_list('bucket').annotate(n=Count('id')).values_list('bucket', 'n')
    )
    phones = dict(
        customers.exclude(phone='')
        .annotate(bucket=trunc('conversation__created_at', tzinfo=tz))
        .values_list('bucket').annotate(n=Count('id')).values_list('bucket', 'n')
    )

    def key(value):
        return value.date() if isinstance(value, datetime) else value

    people = {key(k): v for k, v in people.items()}
    phones = {key(k): v for k, v in phones.items()}

    buckets = []
    step = timedelta(days=7 if weekly else 1)
    cursor = period.start - timedelta(days=period.start.weekday()) if weekly else period.start
    while cursor <= period.end:
        total = people.get(cursor, 0)
        phone = min(phones.get(cursor, 0), total)
        buckets.append({
            'date': cursor,
            'label': f'Tuần {cursor:%d/%m}' if weekly else f'{cursor:%d/%m}',
            'people': total,
            'phone': phone,
            'no_phone': total - phone,
        })
        cursor += step

    peak = max((b['people'] for b in buckets), default=0) or 1
    # Hơn ~16 nhãn thì chữ trục chồng lên nhau; giữ mỗi nhãn thứ n và nhãn cuối.
    label_every = max(1, -(-len(buckets) // 12))
    for i, b in enumerate(buckets):
        b['show_label'] = i % label_every == 0 or i == len(buckets) - 1
    for b in buckets:
        b['phone_pct'] = round(b['phone'] * 100 / peak, 2)
        b['no_phone_pct'] = round(b['no_phone'] * 100 / peak, 2)
    return {'weekly': weekly, 'buckets': buckets, 'peak': peak}


def _hours(request, start, end):
    """Tin khách gửi theo giờ trong ngày — để thấy phần ngoài giờ không ai trực."""
    from .models import Message

    tz = timezone.get_current_timezone()
    rows = dict(
        scope_queryset(Message.objects.all(), request)
        .filter(direction='in', ts__gte=start, ts__lt=end)
        .annotate(hour=ExtractHour('ts', tzinfo=tz))
        .values_list('hour').annotate(n=Count('id')).values_list('hour', 'n')
    )
    total = sum(rows.values())
    peak = max(rows.values(), default=0) or 1
    hours = [
        {
            'hour': h,
            'count': rows.get(h, 0),
            'pct': round(rows.get(h, 0) * 100 / peak, 2),
            'business': BUSINESS_HOUR_START <= h < BUSINESS_HOUR_END,
        }
        for h in range(24)
    ]
    off_hours = sum(h['count'] for h in hours if not h['business'])
    busiest = max(hours, key=lambda h: h['count']) if total else None
    return {
        'hours': hours,
        'total': total,
        'off_hours': off_hours,
        'off_hours_pct': _pct(off_hours, total),
        'busiest': busiest,
    }


def _distribution(customers, field, labels):
    """
    Phân bố theo một trường đã phân loại sẵn (``need_topic`` / ``body_region``).

    Đếm bằng SQL trên kết quả LLM đã lưu — trang không phân loại lại gì. Ví dụ
    của mỗi nhóm là câu lặp lại nhiều nhất trong nhóm: đại diện hơn một câu
    ngẫu nhiên, và với phần lớn nhóm nó là câu hỏi mẫu khách bấm trên fanpage.
    """
    rows = list(
        customers.exclude(needs_latest='').exclude(**{field: ''})
        .values_list(field, 'needs_latest').annotate(n=Count('id'))
    )
    counts, examples = {}, {}
    for code, text, n in rows:
        counts[code] = counts.get(code, 0) + n
        if n > examples.get(code, ('', 0))[1]:
            examples[code] = (text, n)

    total = sum(counts.values())
    peak = max(counts.values(), default=0) or 1
    ordered = sorted(counts.items(), key=lambda item: (item[0] == 'other', -item[1]))
    return {
        'total': total,
        'rows': [
            {
                'code': code,
                'label': labels.get(code, code),
                'count': n,
                'share': _pct(n, total),
                'bar': round(n * 100 / peak, 2),
                'example': examples[code][0],
            }
            for code, n in ordered
        ],
    }


def _callback_list(request, customers):
    """Khách để lại SĐT trong kỳ, kèm trạng thái lead nếu sales đã chạm tới."""
    from .sales_models import SalesLead

    rows = list(
        customers.exclude(phone='')
        .select_related('conversation')
        .order_by('-conversation__created_at')[:CALLBACK_LIST_LIMIT]
    )
    phones = [c.phone for c in rows]
    status_by_phone = {}
    labels = dict(SalesLead.STATUS_CHOICES)
    leads = (
        scope_queryset(SalesLead.objects.all(), request)
        .filter(customer__phone__in=phones)
        .select_related('customer')
        .order_by('updated_at')
    )
    for lead in leads:
        # order_by tăng dần: lead cập nhật sau cùng thắng.
        status_by_phone[lead.customer.phone] = {
            'code': lead.status,
            'label': labels.get(lead.status, lead.status),
            'customer_id': lead.customer_id,
        }
    return [
        {
            'customer': c,
            'first_contact': c.conversation.created_at,
            'lead': status_by_phone.get(c.phone),
        }
        for c in rows
    ]


def build_report(request, period, company=None):
    start, end = period.bounds()
    conversations, customers, current = _cohort_counts(request, start, end)
    prev_start, prev_end = period.previous().bounds()
    _, _, previous = _cohort_counts(request, prev_start, prev_end)

    progress = _lead_progress(request, conversations, customers)

    from .need_topics import taxonomy_for

    taxonomy = taxonomy_for(company)
    need_topics = _distribution(customers, 'need_topic', taxonomy.topic_labels)
    need_topics['unclassified'] = customers.exclude(needs_latest='').filter(need_topic='').count()
    need_topics['by_rules'] = customers.exclude(needs_latest='').filter(need_topic_source='rules').count()
    body_regions = (
        _distribution(customers, 'body_region', taxonomy.region_labels)
        if taxonomy.regions else None
    )

    people = current['people']
    funnel = [
        {'label': 'Bắt đầu nhắn tin', 'count': people,
         'note': 'Người nhắn tin lần đầu trong kỳ'},
        {'label': 'Đã hỏi / nêu nhu cầu', 'count': current['need'],
         'note': 'Hệ thống đọc được khách muốn gì'},
        # Không in phần trăm cho bước này: số người nhắn trên fanpage gồm cả người
        # đã có SĐT của trung tâm, người chỉ bấm câu hỏi mẫu rồi đi, người hỏi hộ
        # — chia SĐT cho tổng đó ra một "tỉ lệ để lại SĐT" không đo đúng điều
        # người đọc tưởng nó đo.
        {'label': 'Để lại số điện thoại', 'count': current['phone'],
         'note': 'Có thể gọi lại được', 'hide_pct': True},
        {'label': 'Đã được liên hệ', 'count': progress['contacted'],
         'note': 'Có cơ hội được chuyển khỏi trạng thái "Mới" trên Bảng Sales'},
        {'label': 'Đặt cọc / chốt', 'count': progress['won'],
         'note': 'Cơ hội ở trạng thái Đặt cọc hoặc Chốt thành công'},
    ]
    for step in funnel:
        step['pct'] = _pct(step['count'], people)
        step['bar'] = round(step['count'] * 100 / people, 2) if people else 0

    return {
        'period': period,
        'previous_period': period.previous(),
        'kpis': {
            'people': people,
            'people_delta': _delta(people, previous['people']),
            'phone': current['phone'],
            'phone_delta': _delta(current['phone'], previous['phone']),
            'need': current['need'],
            'need_rate': _pct(current['need'], people),
            'contacted': progress['contacted'],
            'contacted_rate': _pct(progress['contacted'], current['phone']),
        },
        # Không ai cập nhật trạng thái lead thì hai bậc cuối của phễu luôn bằng
        # 0. Phải nói ra lý do, nếu không người đọc hiểu là "gọi mà không ai
        # chốt" trong khi thật ra là "chưa ghi nhận cuộc gọi nào".
        'pipeline_unused': current['phone'] > 0 and progress['contacted'] == 0,
        'funnel': funnel,
        'trend': _trend(conversations, customers, period),
        'hours': _hours(request, start, end),
        'need_topics': need_topics,
        'body_regions': body_regions,
        'callbacks': _callback_list(request, customers),
        'business_hours': (BUSINESS_HOUR_START, BUSINESS_HOUR_END),
    }
