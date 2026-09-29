"""
Một điểm vào duy nhất để mở và ghép hồ sơ khách từ hội thoại.

Trước module này, việc tạo ``Customer``/``SalesCustomer`` chỉ tồn tại ở đúng
một chỗ - view ``flowise_webhook`` - và mang ba khiếm khuyết:

* Hồ sơ Sales được tạo mà **không có company**, nên ``scope_queryset`` (fail
  closed) lọc sạch và ``/sales/`` hiện "Tổng khách hàng 0" dù lead vẫn hiện.
* Định danh khách là ``get_or_create(phone=...)`` không kèm công ty, nên hai
  tenant cùng chăm một số điện thoại sẽ dùng chung đúng một hồ sơ.
* Khách chưa cho số thì **không được tạo hồ sơ nào cả**. Với những ngành mà
  khách hiếm khi đưa số ở vài tin đầu (tư vấn y tế, dịch vụ), gần như toàn bộ
  hội thoại rơi mất.

Cách giải quyết ở đây là tách riêng phần *định danh* - vốn là nơi chứa cả ba
lỗi trên - thành hàm dùng chung, để webhook Flowise và tác vụ trích xuất nền
cùng đi qua một đường. Mô hình định danh mượn của Intercom: hồ sơ được mở ngay
từ khi khách còn ẩn danh (khoá yếu là id kênh), rồi gộp vào hồ sơ thật khi số
điện thoại xuất hiện.
"""
import logging

from django.db import transaction
from django.utils import timezone

from .lead_capture import normalize_phone
from .sales_models import SalesCustomer

logger = logging.getLogger(__name__)

class IngestCompanyUnknown(RuntimeError):
    """Không xác định được công ty sở hữu dữ liệu đang ghi vào."""


# Khoá định danh yếu theo kênh, lưu trong ``SalesCustomer.social_ids``.
SOCIAL_ID_KEYS = {
    'facebook': 'facebook_psid',
    'zalo': 'zalo_user_id',
}

# Các trường mô tả mà hồ sơ ẩn danh có thể đã thu được trước khi gộp.
MERGEABLE_TEXT_FIELDS = (
    'name',
    'email',
    'address',
    'preferred_store',
    'preferred_config',
    'product_interest_latest',
    'need_type_latest',
    'intent_latest',
    'intent_detail_latest',
)


def _identity_phone(raw):
    """
    SĐT dùng làm khoá định danh.

    Chuẩn hoá về ``0xxxxxxxxx`` khi là số Việt Nam hợp lệ, để "+84 912 345 678"
    và "0912345678" không tạo ra hai hồ sơ. Số không khớp khuôn VN (khách nước
    ngoài, số bàn nước ngoài) được giữ nguyên thay vì bị vứt - mất số liên hệ
    tệ hơn là lưu một khoá kém chuẩn.
    """
    normalized = normalize_phone(raw)
    if normalized:
        return normalized
    return str(raw or '').strip()[:20]


def social_identity(conversation):
    """``(khoá, giá trị)`` định danh khách trên kênh, hoặc ``('', '')``."""
    key = SOCIAL_ID_KEYS.get(getattr(conversation, 'channel', '') or '', '')
    value = str(getattr(conversation, 'user_id', '') or '').strip()
    if not key or not value:
        return '', ''
    return key, value


def _company_scoped(company):
    """Queryset hồ sơ Sales của đúng một công ty (hoặc nhóm chưa gán công ty)."""
    if company is None:
        return SalesCustomer.objects.filter(company__isnull=True)
    return SalesCustomer.objects.filter(company=company)


def find_sales_customer(company, *, phone='', conversation=None):
    """
    Tìm hồ sơ Sales của khách **trong đúng công ty**.

    Thứ tự: SĐT (khoá mạnh) rồi tới id kênh trong ``social_ids`` (khoá yếu,
    dùng cho hội thoại chưa xin được số). Không bao giờ tra ngoài phạm vi công
    ty - đó chính là lỗ hổng chéo tenant của ``get_or_create(phone=...)`` cũ.
    """
    base = _company_scoped(company)

    if phone:
        found = base.filter(phone=phone).first()
        if found is not None:
            return found

    if conversation is not None:
        key, value = social_identity(conversation)
        if key:
            return base.filter(**{f'social_ids__{key}': value}).first()

    return None


@transaction.atomic
def merge_sales_customers(source, target):
    """
    Gộp hồ sơ ``source`` vào hồ sơ ``target`` rồi xoá ``source``.

    Dùng khi khách nhắn vài buổi ẩn danh rồi mới cho số: hồ sơ mở theo id kênh
    gặp hồ sơ đã có theo SĐT. Giữ cả hai sẽ chia đôi lịch sử của cùng một
    người, và sales sẽ gọi lại từ đầu một khách đang chăm dở.

    Chỉ gộp trong cùng một công ty - gộp chéo tenant là trộn dữ liệu của hai
    khách hàng khác nhau, không phải sửa trùng lặp.
    """
    if source.pk == target.pk:
        return target
    if source.company_id != target.company_id:
        raise ValueError('Không gộp hồ sơ khách giữa hai công ty khác nhau.')

    source.leads.update(customer=target)
    source.product_interests.update(customer=target)

    # Nhật ký theo ngày là duy nhất theo (khách, ngày): chỉ chuyển những ngày
    # hồ sơ chính chưa có, phần trùng thì bỏ chứ không làm vỡ ràng buộc.
    taken_days = set(
        target.daily_activities.values_list('activity_date', flat=True)
    )
    for activity in source.daily_activities.all():
        if activity.activity_date in taken_days:
            activity.delete()
        else:
            activity.customer = target
            activity.save(update_fields=['customer'])

    filled = []
    for field in MERGEABLE_TEXT_FIELDS:
        if not getattr(target, field, '') and getattr(source, field, ''):
            setattr(target, field, getattr(source, field))
            filled.append(field)

    merged_social = dict(target.social_ids or {})
    for key, value in (source.social_ids or {}).items():
        merged_social.setdefault(key, value)
    if merged_social != (target.social_ids or {}):
        target.social_ids = merged_social
        filled.append('social_ids')

    if source.last_contact_at and (
        target.last_contact_at is None or source.last_contact_at > target.last_contact_at
    ):
        target.last_contact_at = source.last_contact_at
        filled.append('last_contact_at')

    if filled:
        target.save(update_fields=list(set(filled)) + ['updated_at'])

    logger.info(
        'Gộp hồ sơ Sales %s vào %s (company=%s)',
        source.pk, target.pk, target.company_id,
    )
    source.delete()
    return target


def resolve_sales_customer(conversation, *, phone='', company=None, defaults=None):
    """
    Lấy hoặc mở hồ sơ Sales cho khách của hội thoại này.

    Trả ``(sales_customer, created)``; ``(None, False)`` khi không xác định
    được công ty - thà không ghi còn hơn ghi vào một tenant đoán bừa, vì hồ sơ
    không có công ty sẽ vô hình với mọi user thường.

    ``defaults`` chỉ áp dụng khi tạo mới. Việc cập nhật trường cho hồ sơ đã có
    thuộc về nơi gọi, vì mỗi nguồn dữ liệu có quy tắc ghi đè riêng.
    """
    company = company or getattr(conversation, 'company', None)
    if company is None:
        logger.warning(
            'Bỏ qua hồ sơ Sales vì không xác định được công ty: conversation=%s',
            getattr(conversation, 'pk', None),
        )
        return None, False

    phone = _identity_phone(phone)
    by_phone = _company_scoped(company).filter(phone=phone).first() if phone else None

    key, value = social_identity(conversation)
    by_social = None
    if key:
        by_social = _company_scoped(company).filter(**{f'social_ids__{key}': value}).first()

    # Khách ẩn danh vừa cho số, mà số đó đã có hồ sơ: gộp về hồ sơ theo SĐT.
    if by_phone is not None and by_social is not None and by_phone.pk != by_social.pk:
        return merge_sales_customers(by_social, by_phone), False

    existing = by_phone or by_social
    if existing is not None:
        updates = []
        # Hồ sơ mở lúc chưa có số, giờ đã biết số.
        if phone and existing.phone != phone:
            existing.phone = phone
            updates.append('phone')
        if key and value and (existing.social_ids or {}).get(key) != value:
            social = dict(existing.social_ids or {})
            social[key] = value
            existing.social_ids = social
            updates.append('social_ids')
        if updates:
            existing.save(update_fields=updates + ['updated_at'])
        return existing, False

    payload = dict(defaults or {})
    payload['company'] = company
    payload['phone'] = phone
    social = dict(payload.get('social_ids') or {})
    if key:
        social.setdefault(key, value)
    payload['social_ids'] = social
    payload.setdefault('last_contact_at', timezone.now())

    created_customer = SalesCustomer.objects.create(**payload)
    logger.info(
        'Mở hồ sơ Sales mới company=%s phone=%s social=%s',
        company.pk, phone or '(chưa có)', social or '{}',
    )
    return created_customer, True


# Ý định đọc ra từ transcript -> mã nhu cầu của SalesCustomer / SalesLead.
# Hai model dùng hai bộ mã khác nhau nên phải ánh xạ riêng, đừng gán thẳng.
INTENT_TO_CUSTOMER_NEED = {
    'mua_hang': 'mua_hang',
    'hoi_gia': 'hoi_gia',
    'sua_chua': 'sua_chua',
    'bao_hanh': 'bao_hanh',
    'tu_van': 'tu_van',
    'dat_lich': 'tu_van',
    'khieu_nai': 'tu_van',
    'khac': 'khong_ro',
}

INTENT_TO_LEAD_NEED = {
    'mua_hang': 'buy_new',
    'hoi_gia': 'inquiry',
    'sua_chua': 'repair',
    'bao_hanh': 'repair',
    'tu_van': 'inquiry',
    'dat_lich': 'inquiry',
    'khieu_nai': 'other',
    'khac': 'other',
}

URGENCY_TO_PRIORITY = {
    'thap': 'low',
    'trung_binh': 'medium',
    'cao': 'high',
}

# Kênh của hội thoại -> nguồn khách. Kênh lạ rơi về 'other' thay vì làm vỡ
# choices của model.
CHANNEL_TO_SOURCE = {'facebook': 'facebook', 'zalo': 'zalo', 'web': 'web'}

# Lead mở trong khung giờ này thì coi là cùng một nhu cầu, không mở lead mới.
LEAD_DEDUPE_HOURS = 24


def _fill_blank(obj, field, value, changed):
    """
    Điền một trường **chỉ khi nó đang trống**.

    Trích xuất nền là nguồn yếu nhất trong ba nguồn (người trực > webhook >
    nền). Nó được phép lấp chỗ trống, không được phép ghi đè thứ người khác đã
    ghi - một lần đọc nhầm sẽ xoá mất số điện thoại sales vừa gõ tay.
    """
    if not value:
        return
    if getattr(obj, field, ''):
        return
    setattr(obj, field, value)
    changed.append(field)


# Nguồn do máy ghi. Chỉ hồ sơ mang một trong các nguồn này mới được phép làm
# mới, vì chỉ khi đó mới chắc chắn không đè lên chữ của người trực.
#
# ``SalesCustomer`` cố ý **không** có cơ chế tương đương và không bao giờ được
# làm mới: trên asa.arar.vn toàn bộ 432 hồ sơ Sales đến từ Google Sheet
# (``SalesCustomerDailyActivity.row_snapshot`` có dữ liệu thật, và chỉ
# ``gsheet_sync`` tạo ra chúng), tức là người nhập. Ghi đè lên đó là xoá công
# việc của sales, không phải sửa dữ liệu máy đọc sai.
MACHINE_WRITTEN_SOURCES = frozenset({'transcript_extraction'})


def profile_is_model_backed(profile):
    """
    Hồ sơ này có thật sự do mô hình đọc ra không.

    ``extract_profile`` rơi về bảng từ khoá khi gọi mô hình lỗi, và hồ sơ trả
    về trông y hệt - chỉ khác mỗi ``backend``. Không kiểm chỗ này thì một lần
    chạy lại lúc nhà cung cấp trả 402/429 sẽ **ghi đè bản tóm tắt tốt của mô
    hình bằng câu nguyên văn của bảng từ khoá**, tức là đi lùi mà không ai biết.
    """
    return any(
        name in str(profile.get('backend') or '')
        for name in ('openai', 'claude')
    )


def _refresh_field(obj, field, value, changed):
    """
    Ghi đè một trường **kể cả khi nó đang có dữ liệu**.

    Chỉ dùng trong chế độ làm mới, và chỉ cho những trường máy tự đọc ra được
    từ transcript. Tên, SĐT và địa chỉ không bao giờ đi qua đây: một lần đọc
    nhầm sẽ xoá mất số điện thoại đúng, mà số thì không đọc lại được từ đâu.
    """
    if not value:
        return
    if getattr(obj, field, '') == value:
        return
    setattr(obj, field, value)
    if field not in changed:
        changed.append(field)


def _append_unique(obj, field, values, changed):
    """Thêm giá trị mới vào một trường JSON dạng list, giữ nguyên thứ tự cũ."""
    if not values:
        return
    current = getattr(obj, field, None)
    if not isinstance(current, list):
        current = []
    merged = list(current)
    for value in values:
        if value and value not in merged:
            merged.append(value)
    if merged != current:
        setattr(obj, field, merged)
        changed.append(field)


def apply_profile(conversation, profile, source='transcript_extraction', create_contacts=None, refresh=False):
    """
    Ghi hồ sơ đọc được từ hội thoại vào ``Customer`` và ``SalesCustomer``.

    Chỉ lấp chỗ trống, không ghi đè - xem ``_fill_blank``. Trả về
    ``(customer, sales_customer, lead)``; các phần tử là ``None`` khi không tạo
    được (thường vì hội thoại chưa gắn công ty).

    ``create_contacts`` quyết định có mở hồ sơ Sales cho khách **chưa cho số**
    hay không; mặc định lấy từ ``PROFILE_EXTRACTION_CREATE_CONTACTS``. Tắt thì
    hồ sơ hội thoại (``Customer``) vẫn được ghi, chỉ không đẩy một dòng không
    gọi được vào bảng Sales. Hồ sơ Sales đã tồn tại thì luôn được cập nhật.

    ``refresh`` cho phép ghi đè **nhu cầu và sản phẩm** của một hồ sơ
    ``Customer`` do máy ghi (xem ``MACHINE_WRITTEN_SOURCES``). Cần nó vì quy
    tắc chỉ-lấp-ô-trống bảo vệ luôn cả những giá trị dở mà bảng từ khoá cũ để
    lại: một hồ sơ có ``needs_latest`` là "1. Địa chỉ của trung tâm ở đâu?" sẽ
    giữ nguyên câu đó mãi mãi dù mô hình đã đọc ra đúng nhu cầu. Chỉ dùng cho
    lệnh backfill chạy tay, không bật trong tác vụ nền.
    """
    from django.conf import settings

    from .models import Customer
    from .sales_models import SalesLead

    if create_contacts is None:
        create_contacts = bool(
            getattr(settings, 'PROFILE_EXTRACTION_CREATE_CONTACTS', False)
        )

    company = getattr(conversation, 'company', None)
    if company is None:
        logger.warning(
            'Bỏ qua hồ sơ trích xuất vì hội thoại chưa gắn công ty: %s',
            conversation.session_id,
        )
        return None, None, None

    phone = profile.get('phone') or ''
    name = profile.get('name') or ''
    address = profile.get('address') or ''
    interests = profile.get('interests') or []
    need_code = INTENT_TO_CUSTOMER_NEED.get(profile.get('intent') or '', '')

    # --- Customer (hồ sơ gắn với hội thoại) ---
    need_text = profile.get('need_text') or ''
    # Customer.needs_latest là TextField: lưu nguyên câu khách nói thì người
    # đọc hiểu ngay, còn mã ('hoi_gia') để dành cho SalesCustomer vốn có
    # choices và được dùng để lọc.
    customer, _ = Customer.objects.get_or_create(
        conversation=conversation,
        defaults={
            'company': company,
            'name': name,
            'phone': phone,
            'address': address,
            'needs_latest': need_text or need_code,
            'products_latest': interests[-1] if interests else '',
            'products_list': list(interests),
            'chat_id': conversation.session_id,
            'source': source,
        },
    )
    customer_changed = []
    _fill_blank(customer, 'name', name, customer_changed)
    _fill_blank(customer, 'phone', phone, customer_changed)
    _fill_blank(customer, 'address', address, customer_changed)
    _fill_blank(customer, 'needs_latest', need_text or need_code, customer_changed)
    _fill_blank(customer, 'products_latest', interests[-1] if interests else '', customer_changed)
    _append_unique(customer, 'products_list', interests, customer_changed)

    # Làm mới: chỉ nhu cầu và sản phẩm, chỉ trên hồ sơ do máy ghi, và chỉ khi
    # hồ sơ này thật sự do mô hình đọc ra (xem profile_is_model_backed).
    # ``need_text`` chứ không phải ``need_text or need_code``: thay một câu đọc
    # được bằng một mã ('hoi_gia') là đi lùi.
    if refresh and customer.source in MACHINE_WRITTEN_SOURCES and profile_is_model_backed(profile):
        _refresh_field(customer, 'needs_latest', need_text, customer_changed)
        _refresh_field(
            customer, 'products_latest', interests[-1] if interests else '', customer_changed
        )

    if customer_changed:
        customer.save(update_fields=list(set(customer_changed)) + ['updated_at'])

    # --- SalesCustomer (hồ sơ bán hàng, định danh theo SĐT hoặc id kênh) ---
    if not create_contacts and not phone:
        if find_sales_customer(company, conversation=conversation) is None:
            return customer, None, None

    sales_customer, _ = resolve_sales_customer(
        conversation,
        phone=phone,
        company=company,
        defaults={
            'name': name,
            'address': address,
            'source': CHANNEL_TO_SOURCE.get(conversation.channel, 'other'),
            'need_type_latest': need_code,
            'need_type_list': [need_code] if need_code else [],
            'product_interest_latest': interests[-1] if interests else '',
            'product_interest_list': list(interests),
        },
    )
    if sales_customer is None:
        return customer, None, None

    # Khối dưới đây cố ý **không** nhận ``refresh``: xem MACHINE_WRITTEN_SOURCES.
    sales_changed = []
    _fill_blank(sales_customer, 'name', name, sales_changed)
    _fill_blank(sales_customer, 'address', address, sales_changed)
    _fill_blank(sales_customer, 'need_type_latest', need_code, sales_changed)
    _fill_blank(
        sales_customer,
        'product_interest_latest',
        interests[-1] if interests else '',
        sales_changed,
    )
    _append_unique(sales_customer, 'need_type_list', [need_code] if need_code else [], sales_changed)
    _append_unique(sales_customer, 'product_interest_list', interests, sales_changed)
    sales_customer.last_contact_at = timezone.now()
    sales_changed.append('last_contact_at')
    sales_customer.save(update_fields=list(set(sales_changed)) + ['updated_at'])

    # --- SalesLead (cơ hội bán hàng) ---
    lead = _ensure_lead(conversation, sales_customer, profile, company)
    return customer, sales_customer, lead


def _ensure_lead(conversation, sales_customer, profile, company):
    """
    Mở lead cho nhu cầu vừa đọc được, nếu chưa có lead nào đang mở gần đây.

    Không mở lead khi chỉ biết mỗi tên hoặc số: một cái tên chưa phải cơ hội
    bán hàng, và pipeline đầy lead rỗng thì sales sẽ bỏ qua cả pipeline.
    """
    from datetime import timedelta

    from .sales_models import SalesLead

    intent = profile.get('intent') or ''
    interests = profile.get('interests') or []
    need_text = profile.get('need_text') or ''
    if not intent and not interests:
        return None

    recent_cutoff = timezone.now() - timedelta(hours=LEAD_DEDUPE_HOURS)
    existing = (
        SalesLead.objects.filter(customer=sales_customer, created_at__gte=recent_cutoff)
        .exclude(status__in=SalesLead.CLOSED_STATUS_VALUES)
        .order_by('-created_at')
        .first()
    )
    if existing is not None:
        changed = []
        _fill_blank(existing, 'product_interest_text', interests[-1] if interests else '', changed)
        _fill_blank(existing, 'customer_need_detail', need_text, changed)
        if changed:
            existing.save(update_fields=changed + ['updated_at'])
        return existing

    return SalesLead.objects.create(
        company=company,
        customer=sales_customer,
        conversation=conversation,
        need_type=INTENT_TO_LEAD_NEED.get(intent, 'inquiry'),
        product_interest_text=interests[-1] if interests else '',
        customer_need_detail=need_text,
        source_channel=CHANNEL_TO_SOURCE.get(conversation.channel, 'other'),
        source_intent=intent,
        status='new',
        priority=URGENCY_TO_PRIORITY.get(profile.get('urgency') or '', 'medium'),
    )
