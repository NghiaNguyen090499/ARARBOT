"""Intent Studio services. The external bot remains the execution engine.

Bộ intent mẫu nằm ở ``core/industry_packs/*.json``, mỗi file một lĩnh vực với
schema:

    slug              str   — khớp tên file, dùng làm FacebookPage.industry
    label             str   — tên hiển thị
    icon              str   — emoji cho thẻ chọn lĩnh vực
    keywords          list  — từ khoá để chấm điểm khi khách gõ mô tả tự do
    persona           str   — prompt mẫu cho bot, có placeholder {company_name}
    quick_replies     list  — nút gợi ý hiển thị cho khách
    knowledge_prompts list  — tài liệu nên nạp cho lĩnh vực này
    intents           list  — {key, name, description, action_type,
                              required_entities, priority, examples}

``action_type`` phải nằm trong ``CompanyIntent.ACTION_CHOICES``;
``save_generated_catalog()`` vẫn kiểm tra lại lần nữa nên dữ liệu sinh bởi LLM
cũng đi qua đúng đường này.
"""
from __future__ import annotations

import json
import re
from functools import lru_cache
from pathlib import Path

from django.db import transaction
from django.utils import timezone
from django.utils.text import slugify

from .models import BotConfig, CompanyIntent, IntentExample, IntentVersion

PACK_DIR = Path(__file__).resolve().parent / 'industry_packs'
FALLBACK_SLUG = 'general'
DEFAULT_CONFIDENCE_THRESHOLD = 0.72


class IntentScope:
    """
    Phạm vi sở hữu của một bộ intent: một tài khoản, tuỳ chọn gắn một Page.

    Trước đây tenant là ``Company``. Nhưng một chủ tài khoản có thể chạy song
    song nhiều Page ở nhiều lĩnh vực khác nhau, mỗi Page cần bộ intent riêng —
    thứ mà một slug lĩnh vực trên Company không diễn đạt được. Nên khoá bây giờ
    là cặp ``(owner, facebook_page)``:

    - ``facebook_page = None`` → bộ mặc định của tài khoản, áp cho kênh chưa có
      cấu hình riêng.
    - ``facebook_page`` cụ thể  → bộ riêng của Page đó, đè lên bộ mặc định.
    """

    __slots__ = ('owner', 'facebook_page')

    def __init__(self, owner, facebook_page=None):
        if owner is None:
            raise ValueError('IntentScope cần một tài khoản sở hữu.')
        self.owner = owner
        self.facebook_page = facebook_page

    def __repr__(self):
        page = getattr(self.facebook_page, 'page_name', None) or 'mặc định'
        return f'<IntentScope {self.label} · {page}>'

    def __eq__(self, other):
        if not isinstance(other, IntentScope):
            return NotImplemented
        return (self.owner_id, self.page_id) == (other.owner_id, other.page_id)

    def __hash__(self):
        return hash((self.owner_id, self.page_id))

    @property
    def owner_id(self):
        return getattr(self.owner, 'pk', None)

    @property
    def page_id(self):
        return getattr(self.facebook_page, 'pk', None)

    @property
    def filters(self):
        return {'owner': self.owner, 'facebook_page': self.facebook_page}

    @property
    def label(self):
        """Tên hiển thị của chủ sở hữu — email là danh tính, nên ưu tiên email."""
        return (
            getattr(self.owner, 'email', '')
            or getattr(self.owner, 'username', '')
            or 'tài khoản'
        )

    @property
    def display_name(self):
        """Tên dùng trong persona: tên Page nếu có, không thì tên tài khoản."""
        page_name = (getattr(self.facebook_page, 'page_name', '') or '').strip()
        if page_name:
            return page_name
        full_name = ''
        if hasattr(self.owner, 'get_full_name'):
            full_name = (self.owner.get_full_name() or '').strip()
        return full_name or self.label.split('@', 1)[0]

    def intents(self):
        return CompanyIntent.objects.filter(**self.filters)

    def versions(self):
        return IntentVersion.objects.filter(**self.filters)

    def bot_configs(self):
        return BotConfig.objects.filter(**self.filters)

    @property
    def industry(self):
        """
        Lĩnh vực đang áp cho phạm vi này.

        Page lưu lĩnh vực tường minh. Bộ mặc định của tài khoản thì không có chỗ
        lưu riêng, nên suy ngược từ ``domain`` của các intent do pack sinh ra —
        ``apply_industry_pack`` luôn ghi domain bằng đúng slug pack, nên giá trị
        này khôi phục lại được chính xác mà không cần thêm cột.
        """
        explicit = (getattr(self.facebook_page, 'industry', '') or '').strip()
        if explicit:
            return explicit
        domains = (
            self.intents()
            .filter(source=CompanyIntent.SOURCE_PACK)
            .exclude(domain='')
            .values_list('domain', flat=True)
        )
        counts = {}
        for domain in domains:
            counts[domain] = counts.get(domain, 0) + 1
        if not counts:
            return ''
        return max(counts.items(), key=lambda item: (item[1], item[0]))[0]

    def set_industry(self, slug):
        """Chỉ Page mới có chỗ lưu; bộ mặc định suy từ domain nên không cần ghi."""
        if self.facebook_page is not None:
            self.facebook_page.industry = slug
            self.facebook_page.save(update_fields=['industry', 'updated_at'])


def scope_for(owner, facebook_page=None):
    return IntentScope(owner, facebook_page)


@lru_cache(maxsize=1)
def load_packs():
    """Đọc toàn bộ pack từ đĩa (cache theo tiến trình)."""
    packs = {}
    for path in sorted(PACK_DIR.glob('*.json')):
        with path.open(encoding='utf-8') as fh:
            pack = json.load(fh)
        pack.setdefault('slug', path.stem)
        packs[pack['slug']] = pack
    return packs


def list_packs():
    """Danh sách lĩnh vực cho UI chọn thẻ — lĩnh vực tổng quát xếp cuối."""
    packs = load_packs()
    ordered = sorted(
        (p for p in packs.values() if p['slug'] != FALLBACK_SLUG),
        key=lambda p: p['label'],
    )
    if FALLBACK_SLUG in packs:
        ordered.append(packs[FALLBACK_SLUG])

    return [
        {
            'slug': pack['slug'],
            'label': pack['label'],
            'icon': pack.get('icon', ''),
            'intent_count': len(pack.get('intents') or []),
            'example_count': sum(len(i.get('examples') or []) for i in pack.get('intents') or []),
        }
        for pack in ordered
    ]


def get_pack(slug):
    return load_packs().get(str(slug or '').strip())


def _normalize(text):
    return re.sub(r'\s+', ' ', str(text or '').strip().lower())


def score_packs(description):
    """
    Chấm điểm mọi lĩnh vực theo mô tả doanh nghiệp, trả về danh sách đã xếp hạng.

    Điểm = số từ khoá của lĩnh vực xuất hiện trong mô tả, ưu tiên từ khoá dài
    (cụ thể hơn). Khác với cách cũ chỉ lấy lĩnh vực khớp *đầu tiên* theo thứ tự
    dict — vốn phụ thuộc thứ tự khai báo và bị từ khoá chung như "sản phẩm"
    chiếm mất.
    """
    text = _normalize(description)
    scored = []
    for pack in load_packs().values():
        if pack['slug'] == FALLBACK_SLUG:
            continue
        matched = [kw for kw in pack.get('keywords') or [] if kw and kw in text]
        if not matched:
            continue
        score = sum(len(kw.split()) + 1 for kw in matched)
        scored.append({'slug': pack['slug'], 'label': pack['label'], 'score': score,
                       'matched_keywords': matched})

    scored.sort(key=lambda item: (-item['score'], item['slug']))
    return scored


def suggest_intents(description='', industry='', include_general=True):
    """
    Trả về bộ intent đề xuất.

    Ưu tiên lĩnh vực người dùng chọn tường minh (``industry``); nếu không có thì
    suy từ mô tả tự do. Không khớp được lĩnh vực nào thì dùng pack tổng quát —
    vẫn có intent dùng được chứ không trả về danh sách trống.

    ``include_general`` gộp thêm bộ intent nền. Trước đây việc gộp là bắt buộc
    và âm thầm, nên catalog nào cũng dính cặp trùng nghĩa kiểu ``price_quote``
    (pack ngành) với ``pricing`` (pack nền). Giờ nó là lựa chọn tường minh trên
    giao diện, vẫn mặc định bật.
    """
    ranking = score_packs(description) if description else []
    slug = industry or (ranking[0]['slug'] if ranking else FALLBACK_SLUG)

    pack = get_pack(slug) or get_pack(FALLBACK_SLUG) or {}
    fallback = get_pack(FALLBACK_SLUG) or {}

    intents = list(pack.get('intents') or [])
    if include_general and pack.get('slug') != FALLBACK_SLUG:
        # Bổ sung các intent nền (gặp nhân viên, báo giá...) mà pack chuyên
        # ngành chưa có, để bot nào cũng xử lý được câu hỏi cơ bản.
        existing = {item['key'] for item in intents}
        intents += [item for item in fallback.get('intents') or [] if item['key'] not in existing]

    return {
        'domain': pack.get('slug', FALLBACK_SLUG),
        'domain_label': pack.get('label', 'Dịch vụ tổng quát'),
        'persona': pack.get('persona', ''),
        'quick_replies': pack.get('quick_replies') or [],
        'knowledge_prompts': pack.get('knowledge_prompts') or [],
        'ranking': ranking[:3],
        'intents': [_serialize(item, pack.get('slug', FALLBACK_SLUG)) for item in intents],
    }


def _serialize(item, domain):
    return {
        'key': item['key'],
        'name': item['name'],
        'description': item.get('description', ''),
        'domain': domain,
        'action_type': item.get('action_type', 'ask_clarification'),
        'required_entities': item.get('required_entities') or [],
        'confidence_threshold': item.get('confidence_threshold', DEFAULT_CONFIDENCE_THRESHOLD),
        'priority': item.get('priority', 100),
        'examples': list(item.get('examples') or []),
    }


def render_persona(pack_or_slug, scope):
    """
    Sinh prompt mẫu cho bot từ persona của lĩnh vực.

    Placeholder trong pack vẫn tên ``{company_name}`` để không phải sửa cả 10
    file JSON, nhưng giá trị điền vào là tên Page nếu có — persona của một Page
    phòng khám phải xưng đúng tên phòng khám, không phải tên tài khoản.
    """
    pack = pack_or_slug if isinstance(pack_or_slug, dict) else get_pack(pack_or_slug)
    if not pack:
        return ''
    return pack.get('persona', '').replace('{company_name}', scope.display_name)


def intent_snapshot(scope):
    return {
        'intents': [
            serialize_intent(item)
            for item in scope.intents().prefetch_related('examples')
        ]
    }


def serialize_intent(intent):
    return {'id': str(intent.id), 'key': intent.key, 'name': intent.name, 'description': intent.description, 'domain': intent.domain, 'action_type': intent.action_type, 'action_config': intent.action_config, 'required_entities': intent.required_entities, 'confidence_threshold': intent.confidence_threshold, 'priority': intent.priority, 'status': intent.status, 'enabled': intent.enabled, 'version': intent.version, 'examples': [e.text for e in intent.examples.all() if e.approved]}


@transaction.atomic
def save_generated_catalog(scope, user, payload, source=CompanyIntent.SOURCE_GENERATED):
    created = []
    for position, item in enumerate(payload.get('intents') or []):
        key = slugify(item.get('key') or item.get('name') or '')[:100]
        if not key:
            continue
        action_type = item.get('action_type')
        intent, _ = CompanyIntent.objects.update_or_create(
            key=key, **scope.filters,
            defaults={
                'name': str(item.get('name') or key)[:160],
                'description': str(item.get('description') or ''),
                'domain': str(item.get('domain') or payload.get('domain') or '')[:100],
                'action_type': action_type if action_type in dict(CompanyIntent.ACTION_CHOICES) else 'ask_clarification',
                'required_entities': item.get('required_entities') if isinstance(item.get('required_entities'), list) else [],
                'confidence_threshold': max(0.1, min(float(item.get('confidence_threshold') or DEFAULT_CONFIDENCE_THRESHOLD), .99)),
                'priority': item.get('priority') if isinstance(item.get('priority'), int) else position * 10 + 10,
                'status': CompanyIntent.STATUS_DRAFT,
                'source': source,
                'created_by': user,
            },
        )
        for example in item.get('examples') or []:
            text = str(example).strip()
            if text:
                IntentExample.objects.get_or_create(intent=intent, text=text[:1000], defaults={'source': 'generated'})
        created.append(intent)
    return created


@transaction.atomic
def apply_industry_pack(scope, user, slug, include_general=True, company=None):
    """
    Áp bộ intent mẫu của một lĩnh vực cho một phạm vi và ghi nhớ lựa chọn.

    Áp pack là **thay thế**, không cộng dồn. Trước đây hàm này chỉ
    ``update_or_create`` nên đổi lĩnh vực xong catalog giữ nguyên intent của
    pack cũ, lần nào cũng phình thêm — đó là cách một khách hàng y tế kết thúc
    với intent thời trang lẫn bán lẻ trong cùng danh sách. Giờ intent do pack cũ
    sinh ra mà pack mới không còn sẽ bị archive.

    Chỉ đụng vào intent ``source='pack'``. Bản người dùng tự viết hoặc do máy đề
    xuất rồi được giữ lại thì không bị dọn — mất công viết tay của người dùng là
    thiệt hại không đảo ngược được, còn thừa một intent thì chỉ là rác nhìn thấy.

    Intent luôn được lưu ở trạng thái nháp — người dùng xem lại rồi mới publish.

    ``company`` chỉ dùng để ghi tiến độ onboarding, thứ vẫn còn nằm trên
    ``Company``; bỏ trống thì bỏ qua phần ghi đó.
    """
    pack = get_pack(slug)
    if not pack:
        raise ValueError(f'Không có bộ intent cho lĩnh vực: {slug}')

    payload = suggest_intents(industry=pack['slug'], include_general=include_general)
    created = save_generated_catalog(scope, user, payload, source=CompanyIntent.SOURCE_PACK)

    fresh_keys = {intent.key for intent in created}
    retired = (
        scope.intents()
        .filter(source=CompanyIntent.SOURCE_PACK)
        .exclude(key__in=fresh_keys)
        .exclude(status=CompanyIntent.STATUS_ARCHIVED)
    )
    retired_names = list(retired.values_list('name', flat=True))
    retired.update(status=CompanyIntent.STATUS_ARCHIVED, enabled=False)

    scope.set_industry(pack['slug'])

    if company is not None:
        # Checklist onboarding vẫn đọc Company.industry, nên giữ nó đồng bộ.
        # Giá trị có thẩm quyền là của phạm vi; đây chỉ là bản sao cho tới khi
        # onboarding cũng chuyển sang khoá theo tài khoản.
        state = company.onboarding_state if isinstance(company.onboarding_state, dict) else {}
        steps = state.setdefault('steps', {})
        steps['industry'] = {
            'slug': pack['slug'],
            'done_at': timezone.now().isoformat(),
            'by': getattr(user, 'username', ''),
        }
        steps['intents'] = {'draft_count': len(created), 'done_at': timezone.now().isoformat()}
        company.industry = pack['slug']
        company.onboarding_state = state
        company.save(update_fields=['industry', 'onboarding_state'])

    return {'pack': pack, 'created': created, 'retired': retired_names, 'payload': payload}


@transaction.atomic
def apply_starter_pack(scope, user, slug, include_general=True, company=None):
    """
    Dựng bot đầu tiên từ bộ ngành mà không làm xáo trộn phạm vi đang chạy.

    - Chỉ điền persona khi bot chưa có prompt.
    - Chỉ tự publish khi phạm vi này chưa từng có intent nào, tránh publish nhầm
      các bản nháp người dùng đã chuẩn bị từ trước.
    - Gọi lại an toàn: không tạo thêm bot và không ghi đè prompt người dùng.
    """
    had_any_intents = scope.intents().exists()
    result = apply_industry_pack(
        scope, user, slug, include_general=include_general, company=company,
    )
    persona = render_persona(result['pack'], scope)

    # Bộ gắn Page thì bot mặc định của nó là bot Facebook; bộ mặc định của tài
    # khoản vẫn dùng kênh web làm cấu hình dùng chung như trước.
    channel = 'facebook' if scope.facebook_page is not None else 'web'
    bot = (
        scope.bot_configs().filter(channel=channel)
        .order_by('-is_active', '-updated_at')
        .first()
    )
    bot_created = bot is None
    if bot is None:
        bot = BotConfig.objects.create(
            name='Default Bot',
            channel=channel,
            prompt=persona,
            is_active=True,
            **scope.filters,
        )
    elif not (bot.prompt or '').strip() and persona:
        bot.prompt = persona
        bot.save(update_fields=['prompt', 'updated_at'])

    published_version = None
    if not had_any_intents:
        published_version = publish_catalog(
            scope,
            user,
            note=f'Khởi tạo tự động từ bộ ngành {result["pack"]["label"]}',
        )

    if company is not None:
        state = company.onboarding_state if isinstance(company.onboarding_state, dict) else {}
        steps = state.setdefault('steps', {})
        steps['starter_bot'] = {
            'bot_id': str(bot.id),
            'done_at': timezone.now().isoformat(),
            'by': getattr(user, 'username', ''),
            'published_version': getattr(published_version, 'version', None),
        }
        company.onboarding_state = state
        company.save(update_fields=['onboarding_state'])

    result.update({
        'bot': bot,
        'bot_created': bot_created,
        'published_version': published_version,
    })
    return result


@transaction.atomic
def publish_catalog(scope, user, note=''):
    # Khoá hàng tài khoản để hai request publish đồng thời không cùng tính ra
    # một số version rồi va vào unique(owner, facebook_page, version). Khoá ở
    # mức tài khoản chứ không mức Page: thô hơn một chút nhưng chặn được cả
    # trường hợp hai Page của cùng người publish cùng lúc.
    scope.owner.__class__.objects.select_for_update().get(pk=scope.owner.pk)
    intents = scope.intents().filter(enabled=True)
    next_version = (
        scope.versions().order_by('-version').values_list('version', flat=True).first() or 0
    ) + 1
    now = timezone.now()
    intents.update(status=CompanyIntent.STATUS_PUBLISHED, version=next_version, published_by=user, published_at=now)
    return IntentVersion.objects.create(
        version=next_version,
        snapshot=intent_snapshot(scope),
        note=note[:255],
        created_by=user,
        **scope.filters,
    )


def pending_changes(scope):
    """
    Những gì sẽ thay đổi nếu publish bây giờ, so với bản đã publish gần nhất.

    Publish là hành động ảnh hưởng tới bot đang chạy thật, nên người dùng cần
    thấy trước danh sách thêm/sửa/tắt chứ không bấm nút một cách mù mờ.
    """
    latest = scope.versions().order_by('-version').first()
    previous = {}
    if latest:
        for item in (latest.snapshot or {}).get('intents') or []:
            previous[item.get('key')] = item

    current = {item['key']: item for item in intent_snapshot(scope)['intents']}

    added, changed, disabled = [], [], []
    for key, item in current.items():
        if not item['enabled']:
            if key in previous:
                disabled.append(item['name'])
            continue
        before = previous.get(key)
        if before is None:
            added.append(item['name'])
        elif _comparable(before) != _comparable(item):
            changed.append(item['name'])

    removed = [
        item.get('name', key) for key, item in previous.items() if key not in current
    ]
    return {
        'base_version': latest.version if latest else 0,
        'next_version': (latest.version if latest else 0) + 1,
        'added': added,
        'changed': changed,
        'disabled': disabled,
        'removed': removed,
        'total': len(added) + len(changed) + len(disabled) + len(removed),
    }


def _comparable(item):
    """Bỏ các trường không ảnh hưởng tới hành vi bot (id, version, status)."""
    return {
        key: (sorted(value) if isinstance(value, list) else value)
        for key, value in item.items()
        if key in {'name', 'description', 'action_type', 'action_config', 'required_entities',
                   'confidence_threshold', 'priority', 'examples', 'domain'}
    }


@transaction.atomic
def rollback_to_version(scope, user, version_number):
    """
    Khôi phục catalog về một bản đã publish.

    Ghi đè intent hiện có theo snapshot và **tắt** (không xoá) những intent không
    còn trong bản đó — xoá sẽ mất luôn các ví dụ người dùng đã sửa tay, còn tắt
    thì bật lại được.
    """
    version = scope.versions().filter(version=version_number).first()
    if version is None:
        raise ValueError(f'Không tìm thấy phiên bản {version_number}.')

    items = (version.snapshot or {}).get('intents') or []
    keys = set()
    for item in items:
        key = str(item.get('key') or '').strip()
        if not key:
            continue
        keys.add(key)
        intent, _ = CompanyIntent.objects.update_or_create(
            key=key, **scope.filters,
            defaults={
                'name': str(item.get('name') or key)[:160],
                'description': str(item.get('description') or ''),
                'domain': str(item.get('domain') or '')[:100],
                'action_type': item.get('action_type') if item.get('action_type') in dict(CompanyIntent.ACTION_CHOICES) else 'ask_clarification',
                'action_config': item.get('action_config') if isinstance(item.get('action_config'), dict) else {},
                'required_entities': item.get('required_entities') if isinstance(item.get('required_entities'), list) else [],
                'confidence_threshold': max(0.1, min(float(item.get('confidence_threshold') or DEFAULT_CONFIDENCE_THRESHOLD), 0.99)),
                'priority': item.get('priority') if isinstance(item.get('priority'), int) else 100,
                'enabled': bool(item.get('enabled', True)),
                'status': CompanyIntent.STATUS_DRAFT,
            },
        )
        wanted = {str(text).strip() for text in item.get('examples') or [] if str(text).strip()}
        intent.examples.exclude(text__in=wanted).delete()
        existing = set(intent.examples.values_list('text', flat=True))
        IntentExample.objects.bulk_create(
            [IntentExample(intent=intent, text=text[:1000], source='rollback')
             for text in wanted - existing],
            ignore_conflicts=True,
        )

    scope.intents().exclude(key__in=keys).update(
        enabled=False, status=CompanyIntent.STATUS_ARCHIVED,
    )
    return version


def test_text(scope, text):
    """
    Chấm câu khách với toàn bộ catalog và trả về **bảng xếp hạng**, không chỉ
    kết quả tốt nhất.

    Thấy được ứng viên số 2, số 3 mới biết vì sao matcher chọn sai và cần thêm
    ví dụ vào đâu — đó là công việc chính khi tinh chỉnh intent.
    """
    normalized = _normalize(text)
    query_tokens = set(re.findall(r'\w+', normalized, flags=re.UNICODE))

    ranked = []
    for intent in scope.intents().filter(enabled=True).prefetch_related('examples'):
        score, closest = 0.0, ''
        for example in intent.examples.all():
            words = {w for w in re.findall(r'\w+', example.text.lower(), flags=re.UNICODE) if len(w) > 2}
            if not words:
                continue
            overlap = len(words.intersection(query_tokens)) / len(words)
            if overlap > score:
                score, closest = overlap, example.text
        confidence = round(min(.97, .55 + score * .42), 2) if score else 0.0
        ranked.append({
            'intent': serialize_intent(intent),
            'score': round(score, 3),
            'confidence': confidence,
            'closest_example': closest,
            'above_threshold': confidence >= intent.confidence_threshold,
        })

    ranked.sort(key=lambda item: -item['score'])
    top = ranked[0] if ranked and ranked[0]['score'] > 0 else None

    return {
        'matched': bool(top),
        'confidence': top['confidence'] if top else 0,
        'above_threshold': bool(top and top['above_threshold']),
        'intent': top['intent'] if top else None,
        'closest_example': top['closest_example'] if top else '',
        'ranking': ranked[:5],
    }
