"""
Phân loại chủ đề nhu cầu khách bằng LLM, lưu kết quả trên hồ sơ khách.

Trước đây chủ đề được đoán lại bằng danh sách từ khoá mỗi lần mở trang
(``customer_report.classify_need``). Cách đó có ba nhược điểm: bỏ sót cách nói
không chứa từ khoá ("TTam o dau vay e"), phải sửa code để thêm chủ đề, và mỗi
ngành cần một bộ từ khoá viết tay riêng.

Ở đây:

* **Bộ chủ đề là dữ liệu của từng công ty** (``Company.metadata['need_taxonomy']``),
  mỗi chủ đề có *mô tả* để mô hình đọc — không có từ khoá nào. Chưa khai thì
  dùng bộ mặc định theo ngành. ``discover_taxonomy`` để mô hình tự đề xuất một
  bộ từ chính những câu khách đã hỏi.
* **Mô hình phân loại một lần, kết quả lưu lại** (``Customer.need_topic``,
  ``body_region``). Trang chỉ đọc trường đã lưu, đếm và lọc bằng SQL.
* **Phân loại theo lô**: câu trùng nhau chỉ gửi một lần (60% câu của IRC là câu
  hỏi mẫu bấm sẵn trên fanpage), 40 câu một lượt gọi.
* **Mã băm** của (câu nhu cầu + bộ chủ đề) cho biết lúc nào phải phân loại lại:
  khách nói thêm làm đổi ``needs_latest``, hoặc công ty đổi bộ chủ đề.

Từ khoá chỉ còn là lưới an toàn khi gọi mô hình lỗi, kết quả đó được đánh dấu
``need_topic_source='rules'`` và tự được phân loại lại ở lượt sau.
"""
import hashlib
import json
import logging
import re
from dataclasses import dataclass, field

from django.conf import settings
from django.utils import timezone

logger = logging.getLogger(__name__)

# 30 câu một lượt, ~60 token trả lời mỗi câu. Lần chạy đầu trên IRC dùng 40 câu
# và 30 token/câu: mỗi mục giờ là một *danh sách* chủ đề nên câu trả lời dài
# hơn ước tính, vài lô bị cắt giữa chừng thành JSON hỏng (691/2.315 hồ sơ rơi
# xuống bảng từ khoá).
BATCH_SIZE = 30
TOKENS_PER_ITEM = 60
MAX_TEXT_CHARS = 300
NO_REGION = 'none'
TAXONOMY_METADATA_KEY = 'need_taxonomy'
CODE_RE = re.compile(r'^[a-z][a-z0-9_]{1,40}$')

# --------------------------------------------------------------- bộ chủ đề

# Thứ tự là thứ tự ưu tiên khi một câu có nhiều ý — mô hình được dặn chọn mục
# đứng trước. "Đặt lịch" đứng đầu vì đó là bước gần quyết định nhất.
_COMMON_HEAD = (
    {'code': 'booking', 'label': 'Đặt lịch / đặt chỗ',
     'description': 'Khách muốn đặt lịch hẹn, đăng ký khám/tập, giữ chỗ, hoặc chốt một thời điểm cụ thể để đến.'},
    {'code': 'promo', 'label': 'Ưu đãi / giảm giá / bảo hiểm',
     'description': 'Hỏi khuyến mãi, giảm giá, gói ưu đãi, trả góp, hoặc thanh toán qua bảo hiểm.'},
    {'code': 'price', 'label': 'Hỏi giá / chi phí',
     'description': 'Hỏi giá, chi phí, phí khám, giá gói hoặc giá một buổi.'},
    {'code': 'location', 'label': 'Địa chỉ / giờ làm việc',
     'description': 'Hỏi địa chỉ, cơ sở gần nhất, cách đến, giờ mở cửa, có chi nhánh ở tỉnh/thành nào; hoặc khách cho biết mình ở đâu.'},
)
_OTHER = {'code': 'other', 'label': 'Khác / chưa rõ',
          'description': 'Không thuộc chủ đề nào ở trên, hoặc câu quá ngắn / không rõ ý (vd "cho mình hỏi", "dạ vâng").'}

DEFAULT_TAXONOMIES = {
    'healthcare': {
        'topics': list(_COMMON_HEAD) + [
            {'code': 'recovery_time', 'label': 'Thời gian / lộ trình phục hồi',
             'description': 'Hỏi bao lâu thì khỏi, lộ trình hay số buổi điều trị, tiến độ phục hồi sau mổ.'},
            {'code': 'remote', 'label': 'Tập tại nhà / online / ở xa',
             'description': 'Muốn tập tại nhà, tư vấn hoặc tập online, hoặc ở tỉnh xa không đến được trung tâm.'},
            {'code': 'services', 'label': 'Dịch vụ / chuyên khoa / bác sĩ',
             'description': 'Hỏi trung tâm điều trị được những gì, có chuyên khoa hay chương trình nào, giới thiệu dịch vụ, đội ngũ bác sĩ, giấy phép, cần chuẩn bị gì.'},
            {'code': 'condition', 'label': 'Kể tình trạng, xin tư vấn',
             'description': 'Khách mô tả chấn thương, bệnh, triệu chứng hoặc ca mổ của mình và xin tư vấn — không chủ yếu hỏi giá, địa chỉ hay đặt lịch.'},
            _OTHER,
        ],
        'regions': [
            {'code': 'knee', 'label': 'Gối, dây chằng, sụn chêm', 'description': 'Khớp gối, dây chằng chéo (ACL/PCL), sụn chêm, bánh chè.'},
            {'code': 'ankle', 'label': 'Gân Achilles, cổ chân, bàn chân', 'description': 'Gân gót / Achilles, cổ chân, mắt cá, bàn chân, gót chân.'},
            {'code': 'shoulder_neck', 'label': 'Vai, cổ, gáy', 'description': 'Khớp vai, cổ, vai gáy, cột sống cổ.'},
            {'code': 'back', 'label': 'Lưng, cột sống, đĩa đệm', 'description': 'Lưng, thắt lưng, cột sống, thoát vị đĩa đệm.'},
            {'code': 'hip_thigh', 'label': 'Hông, đùi', 'description': 'Khớp háng, hông, đùi, cơ khép.'},
            {'code': 'arm', 'label': 'Tay, khuỷu, cổ tay', 'description': 'Cánh tay, khuỷu tay, cổ tay, bàn tay, ngón tay.'},
            {'code': 'whole_body', 'label': 'Toàn thân / thần kinh', 'description': 'Tai biến, liệt, teo cơ toàn thân, bệnh lý thần kinh — không khu trú một vùng.'},
        ],
    },
}

GENERIC_TAXONOMY = {
    'topics': list(_COMMON_HEAD) + [
        {'code': 'product', 'label': 'Hỏi thông tin sản phẩm / dịch vụ',
         'description': 'Hỏi tính năng, cấu hình, mẫu mã, còn hàng không, dịch vụ gồm những gì.'},
        {'code': 'support', 'label': 'Bảo hành / hỗ trợ / khiếu nại',
         'description': 'Hỏi bảo hành, sửa chữa, đổi trả, hỗ trợ sau mua, hoặc phàn nàn.'},
        _OTHER,
    ],
    'regions': [],
}


@dataclass
class Taxonomy:
    topics: list
    regions: list = field(default_factory=list)
    source: str = 'default'

    @property
    def topic_codes(self):
        return [t['code'] for t in self.topics]

    @property
    def region_codes(self):
        return [r['code'] for r in self.regions]

    @property
    def topic_labels(self):
        return {t['code']: t['label'] for t in self.topics}

    @property
    def region_labels(self):
        return {r['code']: r['label'] for r in self.regions}

    @property
    def version(self):
        """Đổi khi mã hoặc mô tả đổi — kết quả cũ khi đó không còn đáng tin."""
        raw = json.dumps([self.topics, self.regions], ensure_ascii=False, sort_keys=True)
        return hashlib.sha1(raw.encode('utf-8')).hexdigest()[:8]

    def label(self, code):
        return self.topic_labels.get(code, '')

    def as_dict(self):
        return {'topics': self.topics, 'regions': self.regions}


def _clean_entries(entries):
    cleaned, seen = [], set()
    for entry in entries or []:
        if not isinstance(entry, dict):
            continue
        code = str(entry.get('code', '')).strip().lower()
        label = str(entry.get('label', '')).strip()
        if not CODE_RE.match(code) or not label or code in seen or code == NO_REGION:
            continue
        seen.add(code)
        cleaned.append({
            'code': code,
            'label': label[:80],
            'description': str(entry.get('description', '')).strip()[:300],
        })
    return cleaned


def validate_taxonomy(data):
    """Chuẩn hoá một bộ chủ đề; ``None`` nếu không dùng được."""
    if not isinstance(data, dict):
        return None
    topics = _clean_entries(data.get('topics'))
    if len(topics) < 2:
        return None
    if 'other' not in [t['code'] for t in topics]:
        topics.append(dict(_OTHER))
    return Taxonomy(topics=topics, regions=_clean_entries(data.get('regions')))


def taxonomy_for(company):
    """Bộ chủ đề của công ty: bản đã lưu, hoặc mặc định theo ngành."""
    metadata = getattr(company, 'metadata', None) or {}
    stored = validate_taxonomy(metadata.get(TAXONOMY_METADATA_KEY))
    if stored is not None:
        stored.source = 'company'
        return stored
    industry = (getattr(company, 'industry', '') or '').strip()
    base = DEFAULT_TAXONOMIES.get(industry, GENERIC_TAXONOMY)
    return Taxonomy(
        topics=[dict(t) for t in base['topics']],
        regions=[dict(r) for r in base['regions']],
        source='default',
    )


def save_taxonomy(company, taxonomy):
    metadata = dict(company.metadata or {})
    metadata[TAXONOMY_METADATA_KEY] = {
        **taxonomy.as_dict(),
        'updated_at': timezone.now().isoformat(),
    }
    company.metadata = metadata
    company.save(update_fields=['metadata'])


def text_hash(text, taxonomy):
    raw = f'{taxonomy.version}\n{(text or "").strip()}'
    return hashlib.sha1(raw.encode('utf-8')).hexdigest()[:16]


# --------------------------------------------------------------- mô hình

def classification_enabled():
    return bool(getattr(settings, 'NEED_TOPIC_CLASSIFICATION_ENABLED', True))


def _llm_available():
    from .profile_extraction import openai_api_key, resolve_backend

    # Chỉ đường OpenAI-compatible: đó là backend production đang chạy, và
    # schema enum dưới đây dựa vào structured output của nó.
    return resolve_backend() == 'openai' and bool(openai_api_key())


def _describe(entries, numbered=False):
    return '\n'.join(
        (f'{n}. ' if numbered else '- ') + f'{e["code"]}: {e["label"]}. {e["description"]}'.rstrip()
        for n, e in enumerate(entries, start=1)
    )


def _system_prompt(taxonomy, company_name, industry):
    parts = [
        f'Bạn xếp loại nhu cầu của khách nhắn tin tới {company_name or "doanh nghiệp"}'
        f'{f" (ngành {industry})" if industry else ""}.',
        'Mỗi dòng là nhu cầu đã được tóm tắt từ một hội thoại, có thể viết tắt, sai chính tả hoặc không dấu.',
        # Mô hình chỉ làm phần hiểu nghĩa: liệt kê MỌI chủ đề câu nhắc tới.
        # Chọn chủ đề chính theo thứ tự ưu tiên là việc của code
        # (_primary_topic). Đo trên 120 câu IRC thật: bảo mô hình nhỏ tự áp thứ
        # tự ưu tiên thì nó vẫn chọn ý "nổi" nhất ("thời gian phục hồi và giá"
        # ra recovery_time, "tập tại nhà và cách đặt lịch" ra remote), kể cả khi
        # đã đánh số và nêu ví dụ — cùng một kiểu câu nhảy qua lại giữa hai
        # thanh trên báo cáo.
        'Với mỗi dòng, liệt kê TẤT CẢ chủ đề mà câu nhắc tới, kể cả ý chỉ thoáng qua '
        '(vd "muốn biết thời gian phục hồi và giá" → cả hai). Ít nhất một chủ đề; '
        'chỉ dùng "other" khi câu không khớp chủ đề nào khác.',
        'Chủ đề:',
        _describe(taxonomy.topics),
    ]
    if taxonomy.regions:
        parts += [
            'Vùng cơ thể: chọn vùng khách nhắc tới (nhiều vùng thì chọn vùng chính). '
            f'Chọn "{NO_REGION}" nếu câu không nhắc vùng cơ thể cụ thể nào.',
            _describe(taxonomy.regions),
        ]
    parts.append('Trả về đúng một mục cho mỗi dòng, giữ nguyên số thứ tự i.')
    return '\n'.join(parts)


def _schema(taxonomy):
    item = {
        'type': 'object',
        'properties': {
            'i': {'type': 'integer'},
            'topics': {'type': 'array', 'items': {'type': 'string', 'enum': taxonomy.topic_codes}},
        },
        'required': ['i', 'topics'],
        'additionalProperties': False,
    }
    if taxonomy.regions:
        item['properties']['region'] = {'type': 'string', 'enum': taxonomy.region_codes + [NO_REGION]}
        item['required'].append('region')
    return {
        'type': 'object',
        'properties': {'items': {'type': 'array', 'items': item}},
        'required': ['items'],
        'additionalProperties': False,
    }


def _primary_topic(codes, taxonomy):
    """
    Chủ đề chính = chủ đề đứng trước nhất trong bộ chủ đề, trong số những chủ đề
    mô hình liệt kê. "other" chỉ thắng khi không còn gì khác. Mã lạ bị bỏ.
    """
    if not isinstance(codes, list):
        return None
    valid = [c for c in codes if c in taxonomy.topic_codes]
    real = [c for c in valid if c != 'other']
    if real:
        return min(real, key=taxonomy.topic_codes.index)
    return 'other' if valid else None


def _classify_batch_llm(texts, taxonomy, company_name, industry):
    """Một lượt gọi cho tối đa ``BATCH_SIZE`` câu. Trả {chỉ số: (topic, region)}."""
    from .profile_extraction import call_openai_json

    lines = '\n'.join(
        f'{i}. {" ".join(t.split())[:MAX_TEXT_CHARS]}' for i, t in enumerate(texts, start=1)
    )
    data = call_openai_json(
        _system_prompt(taxonomy, company_name, industry), lines,
        'need_topics', _schema(taxonomy), max_tokens=200 + TOKENS_PER_ITEM * len(texts),
    )
    if not data:
        return {}
    regions = set(taxonomy.region_codes)
    out = {}
    for item in data.get('items') or []:
        try:
            idx = int(item.get('i')) - 1
        except (TypeError, ValueError, AttributeError):
            continue
        topic = _primary_topic(item.get('topics'), taxonomy)
        if not (0 <= idx < len(texts)) or topic is None:
            continue
        region = item.get('region') if item.get('region') in regions else ''
        out[idx] = (topic, region)
    return out


def _classify_rules(text, taxonomy, industry):
    """
    Lưới an toàn khi gọi mô hình lỗi: bảng từ khoá cũ, chỉ cho những mã có
    trong bộ chủ đề hiện hành. Bộ chủ đề riêng của công ty thì bảng từ khoá
    không biết mã — trả rỗng để lượt sau mô hình phân loại.
    """
    from .customer_report import classify_need, classify_region, topics_for

    rule_topics, rule_regions = topics_for(industry)
    topic = classify_need(text, rule_topics)
    if topic not in taxonomy.topic_codes:
        return None
    region = classify_region(text, rule_regions) if rule_regions else None
    return topic, (region if region in taxonomy.region_codes else '')


def classify_texts(texts, taxonomy, company_name='', industry=''):
    """
    Phân loại các câu (đã khử trùng). Trả {câu: (topic, region, source)}.

    Câu nào mô hình không trả được thì rơi xuống bảng từ khoá (source='rules');
    câu nào cả hai đều không xếp được thì vắng mặt trong kết quả.
    """
    texts = list(dict.fromkeys(t for t in texts if (t or '').strip()))
    result = {}
    use_llm = _llm_available()
    for start in range(0, len(texts), BATCH_SIZE):
        batch = texts[start:start + BATCH_SIZE]
        answered = _classify_batch_llm(batch, taxonomy, company_name, industry) if use_llm else {}
        for idx, text in enumerate(batch):
            if idx in answered:
                topic, region = answered[idx]
                result[text] = (topic, region, 'llm')
                continue
            fallback = _classify_rules(text, taxonomy, industry)
            if fallback:
                result[text] = (*fallback, 'rules')
    return result


# --------------------------------------------------------------- áp vào hồ sơ

def _needs_work(row, taxonomy, force):
    if force:
        return True
    return row['need_topic_source'] != 'llm' or row['need_topic_hash'] != text_hash(row['needs_latest'], taxonomy)


def classify_customers(queryset, force=False, limit=None):
    """
    Phân loại những hồ sơ trong ``queryset`` còn thiếu hoặc đã cũ.

    Idempotent: hồ sơ đã được mô hình phân loại với đúng câu + đúng bộ chủ đề
    hiện hành thì bỏ qua, nên chạy lại bao nhiêu lần cũng chỉ tốn lượt gọi cho
    phần thực sự thay đổi.
    """
    from .admin_models import Company
    from .models import Customer

    stats = {'checked': 0, 'llm': 0, 'rules': 0, 'cleared': 0, 'skipped': 0, 'calls_texts': 0}
    if not classification_enabled():
        return stats

    rows = list(
        queryset.exclude(company__isnull=True)
        .values('id', 'company_id', 'needs_latest', 'need_topic', 'need_topic_source', 'need_topic_hash')
    )
    by_company = {}
    for row in rows:
        by_company.setdefault(row['company_id'], []).append(row)

    budget = limit
    for company_id, company_rows in by_company.items():
        company = Company.objects.filter(pk=company_id).first()
        if company is None:
            continue
        taxonomy = taxonomy_for(company)
        industry = (company.industry or '').strip()
        todo = []
        for row in company_rows:
            stats['checked'] += 1
            if not (row['needs_latest'] or '').strip():
                if row['need_topic'] or row['need_topic_source']:
                    Customer.objects.filter(pk=row['id']).update(
                        need_topic='', body_region='', need_topic_source='', need_topic_hash='',
                    )
                    stats['cleared'] += 1
                continue
            if _needs_work(row, taxonomy, force):
                todo.append(row)
            else:
                stats['skipped'] += 1
        if budget is not None:
            todo = todo[:max(budget, 0)]
            budget -= len(todo)
        if not todo:
            continue

        distinct = list(dict.fromkeys(r['needs_latest'].strip() for r in todo))
        stats['calls_texts'] += len(distinct)
        answers = classify_texts(distinct, taxonomy, company.name, industry)
        now = timezone.now()
        for row in todo:
            answer = answers.get(row['needs_latest'].strip())
            if not answer:
                continue
            topic, region, source = answer
            Customer.objects.filter(pk=row['id']).update(
                need_topic=topic,
                body_region=region,
                need_topic_source=source,
                # Kết quả từ bảng từ khoá không mang băm: lượt sau mô hình sẽ
                # phân loại lại thay vì coi là xong.
                need_topic_hash=text_hash(row['needs_latest'], taxonomy) if source == 'llm' else '',
                need_topic_at=now,
            )
            stats[source] += 1
    return stats


def classify_customer_safely(customer):
    """Gọi sau khi trích xuất hồ sơ; không bao giờ làm hỏng tác vụ trích xuất."""
    from .models import Customer

    try:
        return classify_customers(Customer.objects.filter(pk=customer.pk))
    except Exception:
        logger.warning('Không phân loại được chủ đề nhu cầu customer=%s', customer.pk, exc_info=True)
        return None


# --------------------------------------------------------------- đề xuất bộ chủ đề

DISCOVERY_SCHEMA = {
    'type': 'object',
    'properties': {
        'topics': {
            'type': 'array',
            'items': {
                'type': 'object',
                'properties': {
                    'code': {'type': 'string'},
                    'label': {'type': 'string'},
                    'description': {'type': 'string'},
                },
                'required': ['code', 'label', 'description'],
                'additionalProperties': False,
            },
        },
        'regions': {
            'type': 'array',
            'items': {
                'type': 'object',
                'properties': {
                    'code': {'type': 'string'},
                    'label': {'type': 'string'},
                    'description': {'type': 'string'},
                },
                'required': ['code', 'label', 'description'],
                'additionalProperties': False,
            },
        },
    },
    'required': ['topics', 'regions'],
    'additionalProperties': False,
}


def discover_taxonomy(company, texts_with_counts, with_regions=None):
    """
    Nhờ mô hình đề xuất bộ chủ đề từ những câu khách thực sự đã hỏi.

    ``texts_with_counts``: [(câu, số người hỏi)], câu phổ biến nhất trước. Trả
    ``Taxonomy`` đã chuẩn hoá, hoặc ``None`` nếu gọi lỗi. Không tự lưu — người
    gọi xem trước rồi mới ``save_taxonomy``.
    """
    from .profile_extraction import call_openai_json

    industry = (company.industry or '').strip()
    if with_regions is None:
        with_regions = industry == 'healthcare'
    current = taxonomy_for(company)
    sample = '\n'.join(f'[{n}] {" ".join(t.split())[:200]}' for t, n in texts_with_counts)
    system = '\n'.join([
        f'Bạn thiết kế bộ chủ đề để phân loại nhu cầu khách nhắn tin tới {company.name}'
        f'{f" (ngành {industry})" if industry else ""}.',
        'Dưới đây là các câu nhu cầu thật, số trong ngoặc vuông là số người hỏi câu đó.',
        'Đề xuất 6–10 chủ đề: mỗi chủ đề là một VIỆC khách muốn làm, đủ khác nhau để '
        'đội tư vấn xử lý khác nhau, và cùng nhau phủ phần lớn số người hỏi.',
        'Sắp theo thứ tự ưu tiên khi một câu có nhiều ý (hệ thống sẽ chọn chủ đề đứng trước): '
        'việc gần quyết định mua/đặt nhất đứng đầu.',
        'code: snake_case tiếng Anh không dấu, ngắn. label: tiếng Việt ngắn gọn. '
        'description: một câu tiếng Việt nói rõ khi nào xếp vào chủ đề này.',
        'Luôn có chủ đề cuối code "other" cho câu không rõ ý.',
        'Giữ nguyên code của bộ hiện tại khi ý nghĩa không đổi, để số liệu cũ còn so được:',
        _describe(current.topics),
        ('Kèm 5–8 vùng cơ thể khách hay nhắc (regions).' if with_regions
         else 'regions: trả mảng rỗng.'),
    ])
    data = call_openai_json(system, sample, 'need_taxonomy', DISCOVERY_SCHEMA, max_tokens=2000)
    if not data:
        return None
    if not with_regions:
        data['regions'] = []
    taxonomy = validate_taxonomy(data)
    if taxonomy is not None:
        taxonomy.source = 'proposed'
    return taxonomy


# --------------------------------------------------------------- đọc cho trang

def topic_counts(queryset, taxonomy):
    """[{code, label, count}] theo thứ tự đông nhất, "Khác" cuối; kèm số chưa phân loại."""
    from django.db.models import Count

    rows = dict(
        queryset.exclude(needs_latest='').values_list('need_topic')
        .annotate(n=Count('id')).values_list('need_topic', 'n')
    )
    labels = taxonomy.topic_labels
    tabs = [
        {'code': code, 'label': labels.get(code, code), 'count': n}
        for code, n in rows.items() if code
    ]
    tabs.sort(key=lambda t: (t['code'] == 'other', -t['count']))
    return tabs, rows.get('', 0)
