"""
KPI event and timestamp helpers.

This module centralizes analytics side effects so feature views can record KPI
state without knowing the event table details.
"""
import os
import re
import unicodedata
from datetime import datetime, timedelta
from decimal import Decimal, InvalidOperation

from django.conf import settings
from django.db import transaction
from django.utils import timezone


QUALIFIED_LEAD_STATUSES = {'qualified', 'proposal', 'negotiation', 'deposit', 'won'}
HUMAN_TOUCH_ACTIVITY_TYPES = {
    'call_outbound',
    'call_inbound',
    'message_sent',
    'quote_sent',
    'follow_up',
    'meeting',
    'status_change',
}

PHONE_ASK_PHRASES = [
    'số điện thoại',
    'sdt',
    'sđt',
    'số đt',
    'số dt',
    'số liên hệ',
    'phone',
    'liên hệ lại',
    'để lại số',
    'cho em xin số',
]

NEED_ASK_PHRASES = [
    'nhu cầu',
    'anh/chị cần',
    'mình cần',
    'quan tâm sản phẩm',
    'sản phẩm nào',
    'mua hay sửa',
    'đang cần tìm',
    'máy nào',
]


# Bộ từ theo ngành. Hai danh sách trên viết cho shop điện thoại ("máy nào", "mua hay sửa").
# Đo 15/10 trên IRC (ngành healthcare): 90/134 lần "bot bỏ sót xin nhu cầu" thật ra là bot
# CÓ hỏi ("mình đang gặp chấn thương gì"), còn 205/260 lần "đã hỏi nhu cầu" chỉ vì câu bot
# có "anh/chị cần" (kiểu "anh/chị cần khám lượng giá"). Ngành nào chưa có bộ riêng thì
# dùng bộ cũ, giữ nguyên hành vi.
#
# Bộ theo ngành khớp theo RANH GIỚI TỪ trên chữ đã bỏ dấu: không có ranh giới thì "bị gì"
# ăn vào "bị giãn", "sdt" ăn vào chữ dài hơn.
INDUSTRY_ASK_PHRASES = {
    'healthcare': {
        # Bot ngành này chỉ xin SĐT SAU khi đã khai thác xong tình trạng (IRC: cổng đủ câu hỏi
        # tiếp nhận rồi mới xin số). Vì thế lượt bot đang xin SĐT, hoặc hội thoại đã có SĐT,
        # không còn là cơ hội "nên hỏi nhu cầu". Đo 15/10: phần lớn 59 lần "bỏ sót" còn lại
        # sau khi sửa bộ từ rơi đúng vào các lượt này.
        'need_before_phone': True,
        'need': [
            'nhu cầu',
            'chấn thương gì', 'chấn thương nào', 'chấn thương như thế nào',
            'chấn thương của mình', 'chấn thương cụ thể',
            'tình trạng gì', 'tình trạng như thế nào', 'tình trạng ra sao',
            'tình trạng hiện tại', 'tình trạng của mình', 'tình trạng cụ thể',
            'tình trạng hoặc chấn thương', 'tình trạng chấn thương',
            'bị gì', 'gặp vấn đề gì', 'vấn đề gì',
            'đau ở đâu', 'đau chỗ nào', 'đau vùng nào', 'vị trí nào', 'vị trí đau',
            'triệu chứng',
            'bao lâu rồi', 'được bao lâu', 'mổ bao lâu', 'phẫu thuật bao lâu',
            'mổ chưa', 'phẫu thuật chưa', 'điều trị bảo tồn',
            'mục tiêu',
            # Tiền sử điều trị cũng là câu khai thác nhu cầu.
            'điều trị bài bản', 'đã được điều trị', 'tự tập ở nhà',
            # Bot IRC trả lời tiếng Anh khi khách nhắn tiếng Anh.
            'what condition', 'injury', 'where does it hurt', 'how long ago',
        ],
        # Bỏ "phone" (khớp cả "iphone") và "liên hệ lại" (câu hứa gọi lại sau khi ĐÃ có số).
        'phone': [
            'số điện thoại', 'sđt', 'sdt', 'số đt', 'số dt', 'số liên hệ',
            'để lại số', 'xin số', 'số zalo',
        ],
    },
}

_BOUNDED_PATTERNS = {}
_VN_PHONE_RE = re.compile(r'(?:\+?84|0)[35789]\d{8}')


def _bounded_pattern(phrases):
    key = tuple(phrases)
    pattern = _BOUNDED_PATTERNS.get(key)
    if pattern is None:
        alternatives = '|'.join(
            r'\s+'.join(re.escape(word) for word in _normalize_text_for_match(phrase).split())
            for phrase in phrases
        )
        pattern = re.compile(rf'(?<!\w)(?:{alternatives})(?!\w)')
        _BOUNDED_PATTERNS[key] = pattern
    return pattern


def need_ask_not_due(*, industry, response_text, phone_known):
    """Ngành "khai thác trước, xin số sau": lượt xin SĐT/đã có SĐT thì thôi tính nên hỏi nhu cầu."""
    config = INDUSTRY_ASK_PHRASES.get((industry or '').strip(), {})
    if not config.get('need_before_phone'):
        return False
    return (
        bool(phone_known)
        or bot_reply_asks_for_phone(response_text, industry)
        or _reply_confirms_customer_phone(response_text)
    )


def _reply_confirms_customer_phone(response_text):
    """Câu bot xác nhận đã nhận số của khách ("Em đã ghi nhận thông tin của anh/chị - 09…").

    Dữ liệu cũ chưa có sự kiện phone_collected nên phải đọc từ chính câu bot. Đòi có "ghi nhận"
    và bỏ link Zalo: câu bot đưa Zalo/hotline của TRUNG TÂM cũng chứa một số điện thoại.
    """
    normalized = _normalize_text_for_match(response_text)
    if 'ghi nhan' not in normalized:
        return False
    without_links = re.sub(r'zalo\.me/\S+', '', normalized)
    return bool(_VN_PHONE_RE.search(re.sub(r'[\s.\-]', '', without_links)))


def conversation_phone_known(conversation):
    metadata = conversation.metadata if isinstance(getattr(conversation, 'metadata', None), dict) else {}
    if metadata.get('phone') or metadata.get('customer_phone'):
        return True
    try:
        return bool(getattr(conversation.customer_profile, 'phone', ''))
    except Exception:
        return False


def industry_for_conversation(conversation):
    company = getattr(conversation, 'company', None) if conversation else None
    return (getattr(company, 'industry', '') or '').strip()


def _reply_asks(response_text, field, default_phrases, industry):
    industry_phrases = INDUSTRY_ASK_PHRASES.get((industry or '').strip(), {}).get(field)
    if industry_phrases:
        return bool(_bounded_pattern(industry_phrases).search(
            _normalize_text_for_match(response_text)
        ))
    return _contains_any(response_text, default_phrases)

def _now(value=None):
    return value or timezone.now()


def _clean(value):
    if value is None:
        return ''
    text = str(value).strip()
    return '' if text.lower() in {'none', 'null', 'undefined', 'n/a', 'na'} else text


def _json_dict(value):
    return value if isinstance(value, dict) else {}


def _save_fields(obj, fields):
    if obj and fields:
        obj.save(update_fields=list(dict.fromkeys(fields)))


def record_kpi_event(
    event_type,
    *,
    conversation=None,
    customer=None,
    sales_customer=None,
    lead=None,
    session_id='',
    actor_type='system',
    source='',
    metadata=None,
    created_at=None,
):
    """Append one KPI event. Failures are swallowed to keep product flows alive."""
    if not event_type:
        return None

    try:
        from core.models import ConversationKPIEvent

        resolved_session_id = (
            _clean(session_id)
            or _clean(getattr(conversation, 'session_id', ''))
            or _clean(getattr(lead, 'conversation', None) and lead.conversation.session_id)
        )
        return ConversationKPIEvent.objects.create(
            conversation=conversation,
            customer=customer,
            sales_customer=sales_customer,
            lead=lead,
            session_id=resolved_session_id,
            event_type=event_type,
            actor_type=actor_type if actor_type in {'bot', 'human', 'system', 'flowise'} else 'system',
            source=_clean(source),
            metadata=_json_dict(metadata),
            created_at=_now(created_at),
        )
    except Exception:
        return None


def mark_conversation_escalated(conversation, *, reason='', source='', actor_type='human', metadata=None):
    if not conversation:
        return False

    ts = timezone.now()
    changed = False
    fields = []

    if not conversation.first_escalated_to_human_at:
        conversation.first_escalated_to_human_at = ts
        fields.append('first_escalated_to_human_at')
        changed = True
    if reason and not conversation.escalation_reason:
        conversation.escalation_reason = _clean(reason)[:255]
        fields.append('escalation_reason')
    if source and not conversation.escalation_source:
        conversation.escalation_source = _clean(source)[:100]
        fields.append('escalation_source')

    _save_fields(conversation, fields)
    if changed:
        record_kpi_event(
            'conversation_escalated',
            conversation=conversation,
            actor_type=actor_type,
            source=source,
            metadata={'reason': reason, **_json_dict(metadata)},
            created_at=ts,
        )
    return changed


def _set_customer_timestamp(customer, field_name, ts):
    if not customer or not hasattr(customer, field_name) or getattr(customer, field_name):
        return False
    setattr(customer, field_name, ts)
    customer.save(update_fields=[field_name, 'updated_at'])
    return True


def _set_sales_customer_timestamp(sales_customer, field_name, ts):
    if not sales_customer or not hasattr(sales_customer, field_name) or getattr(sales_customer, field_name):
        return False
    setattr(sales_customer, field_name, ts)
    sales_customer.save(update_fields=[field_name, 'updated_at'])
    return True


def mark_phone_collected(*, conversation=None, customer=None, sales_customer=None, phone='', source='', actor_type='system'):
    ts = timezone.now()
    changed = (
        _set_customer_timestamp(customer, 'phone_collected_at', ts)
        or _set_sales_customer_timestamp(sales_customer, 'phone_collected_at', ts)
    )
    if changed or conversation:
        record_kpi_event(
            'phone_collected',
            conversation=conversation,
            customer=customer,
            sales_customer=sales_customer,
            actor_type=actor_type,
            source=source,
            metadata={'phone': _clean(phone)},
            created_at=ts,
        )
    return changed


def mark_need_collected(*, conversation=None, customer=None, sales_customer=None, lead=None, need='', source='', actor_type='flowise'):
    ts = timezone.now()
    changed = (
        _set_customer_timestamp(customer, 'need_collected_at', ts)
        or _set_sales_customer_timestamp(sales_customer, 'need_collected_at', ts)
    )
    if changed or conversation or lead:
        record_kpi_event(
            'need_collected',
            conversation=conversation,
            customer=customer,
            sales_customer=sales_customer,
            lead=lead,
            actor_type=actor_type,
            source=source,
            metadata={'need': _clean(need)},
            created_at=ts,
        )
    return changed


def mark_address_collected(*, conversation=None, customer=None, sales_customer=None, lead=None, address='', source='', actor_type='flowise'):
    ts = timezone.now()
    changed = (
        _set_customer_timestamp(customer, 'address_collected_at', ts)
        or _set_sales_customer_timestamp(sales_customer, 'address_collected_at', ts)
    )
    if changed or conversation or lead:
        record_kpi_event(
            'address_collected',
            conversation=conversation,
            customer=customer,
            sales_customer=sales_customer,
            lead=lead,
            actor_type=actor_type,
            source=source,
            metadata={'has_address': bool(_clean(address))},
            created_at=ts,
        )
    return changed


def _customer_has_need(customer):
    if not customer:
        return False
    needs = getattr(customer, 'needs_list', None)
    return bool(_clean(getattr(customer, 'needs_latest', '')) or (isinstance(needs, list) and any(_clean(n) for n in needs)))


def _sales_customer_has_need(sales_customer):
    if not sales_customer:
        return False
    latest = _clean(getattr(sales_customer, 'need_type_latest', ''))
    if latest and latest not in {'khong_ro', 'unknown', 'other'}:
        return True
    needs = getattr(sales_customer, 'need_type_list', None)
    return isinstance(needs, list) and any(_clean(n) and _clean(n) not in {'khong_ro', 'unknown', 'other'} for n in needs)


def _lead_has_need(lead):
    if not lead:
        return False
    return bool(
        _clean(getattr(lead, 'customer_need_detail', ''))
        or (_clean(getattr(lead, 'need_type', '')) not in {'', 'other'})
    )


def mark_full_db_if_ready(*, conversation=None, customer=None, sales_customer=None, lead=None, source='system'):
    ts = timezone.now()
    event_written = False

    if customer and not customer.full_db_at:
        if _clean(customer.phone) and _clean(getattr(customer, 'address', '')) and _customer_has_need(customer):
            customer.full_db_at = ts
            customer.save(update_fields=['full_db_at', 'updated_at'])
            event_written = True

    if sales_customer and not sales_customer.full_db_at:
        if _clean(sales_customer.phone) and _clean(sales_customer.address) and _sales_customer_has_need(sales_customer):
            sales_customer.full_db_at = ts
            sales_customer.save(update_fields=['full_db_at', 'updated_at'])
            event_written = True

    if lead and not lead.full_db_at:
        lead_customer = getattr(lead, 'customer', None)
        if lead_customer and _clean(lead_customer.phone) and _clean(lead_customer.address) and _lead_has_need(lead):
            lead.full_db_at = ts
            lead.save(update_fields=['full_db_at', 'updated_at'])
            event_written = True

    if event_written:
        record_kpi_event(
            'full_db_lead_created',
            conversation=conversation or getattr(lead, 'conversation', None),
            customer=customer,
            sales_customer=sales_customer or getattr(lead, 'customer', None),
            lead=lead,
            actor_type='system',
            source=source,
            created_at=ts,
        )
    return event_written


def mark_lead_created(lead, *, source='flowise_webhook', metadata=None):
    if not lead:
        return None
    return record_kpi_event(
        'lead_created',
        conversation=getattr(lead, 'conversation', None),
        sales_customer=getattr(lead, 'customer', None),
        lead=lead,
        actor_type='system',
        source=source,
        metadata=metadata,
    )


def mark_lead_qualified(lead, *, source='dashboard', actor_type='human', metadata=None):
    if not lead:
        return False
    ts = timezone.now()
    changed = False
    if not getattr(lead, 'qualified_at', None):
        lead.qualified_at = ts
        lead.save(update_fields=['qualified_at', 'updated_at'])
        changed = True

    conversation = getattr(lead, 'conversation', None)
    customer_profile = None
    if conversation:
        try:
            customer_profile = conversation.customer_profile
        except Exception:
            customer_profile = None
    if customer_profile and not customer_profile.sales_qualified_at:
        customer_profile.sales_qualified_at = ts
        customer_profile.save(update_fields=['sales_qualified_at', 'updated_at'])

    should_record_event = changed
    if not should_record_event:
        try:
            from core.models import ConversationKPIEvent

            should_record_event = not ConversationKPIEvent.objects.filter(
                lead=lead,
                event_type='lead_qualified',
            ).exists()
        except Exception:
            should_record_event = False

    if should_record_event:
        record_kpi_event(
            'lead_qualified',
            conversation=conversation,
            customer=customer_profile,
            sales_customer=getattr(lead, 'customer', None),
            lead=lead,
            actor_type=actor_type,
            source=source,
            metadata=metadata,
            created_at=ts,
        )
    return changed


def mark_first_human_followup(lead, *, source='dashboard', actor_type='human', metadata=None):
    if not lead or getattr(lead, 'first_human_touch_at', None):
        return False
    ts = timezone.now()
    lead.first_human_touch_at = ts
    lead.save(update_fields=['first_human_touch_at', 'updated_at'])
    record_kpi_event(
        'human_followup_first',
        conversation=getattr(lead, 'conversation', None),
        sales_customer=getattr(lead, 'customer', None),
        lead=lead,
        actor_type=actor_type,
        source=source,
        metadata=metadata,
        created_at=ts,
    )
    return True


def find_latest_open_lead_for_conversation(conversation):
    if not conversation:
        return None
    try:
        from core.sales_models import SalesLead

        return (
            SalesLead.objects
            .filter(conversation=conversation)
            .exclude(status__in=('won', 'lost', 'dormant'))
            .order_by('-created_at')
            .first()
        )
    except Exception:
        return None


def record_bot_ask_decision(conversation, *, field, should_ask=False, asked=False, source='bot_policy'):
    if field not in {'phone', 'need'}:
        return
    if should_ask:
        record_kpi_event(f'{field}_should_ask', conversation=conversation, actor_type='system', source=source)
    if asked:
        record_kpi_event(f'{field}_asked', conversation=conversation, actor_type='bot', source=source)
    if should_ask and not asked:
        record_kpi_event(f'{field}_ask_missed', conversation=conversation, actor_type='system', source=source)


def _normalize_text_for_match(text):
    lowered = (text or '').lower().replace('đ', 'd')
    return ''.join(
        char
        for char in unicodedata.normalize('NFD', lowered)
        if unicodedata.category(char) != 'Mn'
    )


def _contains_any(text, needles):
    lowered = _normalize_text_for_match(text)
    return any(_normalize_text_for_match(needle) in lowered for needle in needles)


def bot_reply_asks_for_phone(response_text, industry=''):
    return _reply_asks(response_text, 'phone', PHONE_ASK_PHRASES, industry)


def bot_reply_asks_for_need(response_text, industry=''):
    return _reply_asks(response_text, 'need', NEED_ASK_PHRASES, industry)


def _metadata_has_need(metadata):
    if not isinstance(metadata, dict):
        return False

    for key in ('nhu_cau_khach_hang', 'customer_need_detail', 'need_type_latest'):
        value = _clean(metadata.get(key))
        if value and value.lower() not in {'khong_ro', 'unknown', 'other'}:
            return True

    for key in ('nhu_cau_khach_hang_list', 'need_type_list'):
        values = metadata.get(key)
        if isinstance(values, list) and any(
            _clean(value) and _clean(value).lower() not in {'khong_ro', 'unknown', 'other'}
            for value in values
        ):
            return True
    return False


def _mark_need_asked(conversation):
    if not conversation:
        return
    metadata = conversation.metadata if isinstance(conversation.metadata, dict) else {}
    metadata['need_asked_at'] = timezone.now().isoformat()
    conversation.metadata = metadata
    conversation.save(update_fields=['metadata'])


def _recently_asked(metadata, key, cooldown_minutes):
    last_asked = metadata.get(key) if isinstance(metadata, dict) else None
    if not last_asked:
        return False
    try:
        asked_time = datetime.fromisoformat(str(last_asked).replace('Z', '+00:00'))
        if timezone.is_naive(asked_time):
            asked_time = timezone.make_aware(asked_time)
        return timezone.now() - asked_time < timedelta(minutes=cooldown_minutes)
    except (ValueError, TypeError):
        return False


def should_ask_for_need(conversation):
    if not conversation:
        return False
    if getattr(conversation, 'mode', '') != 'bot' or getattr(conversation, 'first_escalated_to_human_at', None):
        return False

    metadata = conversation.metadata if isinstance(conversation.metadata, dict) else {}
    if _metadata_has_need(metadata):
        return False
    if _recently_asked(metadata, 'need_asked_at', getattr(settings, 'KPI_NEED_ASK_COOLDOWN_MINUTES', 5)):
        return False

    try:
        customer = conversation.customer_profile
        if _customer_has_need(customer):
            return False
    except Exception:
        pass

    try:
        if conversation.sales_leads.filter(customer_need_detail__gt='').exists():
            return False
        if conversation.sales_leads.exclude(need_type__in=('', 'other')).exists():
            return False
    except Exception:
        pass

    from core.models import Message

    inbound_count = Message.objects.filter(session_id=conversation.session_id, direction='in').count()
    return inbound_count >= getattr(settings, 'KPI_NEED_ASK_MIN_INBOUND_MESSAGES', 2)


def analyze_bot_collection_asks(*, session_id, response_text, source='flowise_log'):
    """
    Lightweight instrumentation for missed collection asks.
    This does not replace business rules; it records observable should/asked/missed
    events so KPI 11/12 have a reliable event source.
    """
    try:
        from core.models import Conversation
        from core.utils import mark_phone_asked, should_ask_for_phone

        conversation = Conversation.objects.filter(session_id=session_id).first()
        if not conversation:
            return

        industry = industry_for_conversation(conversation)
        phone_should = should_ask_for_phone(conversation)
        phone_asked = bot_reply_asks_for_phone(response_text, industry)
        record_bot_ask_decision(
            conversation,
            field='phone',
            should_ask=phone_should,
            asked=phone_asked,
            source=source,
        )
        if phone_asked:
            mark_phone_asked(conversation)

        need_should = should_ask_for_need(conversation) and not need_ask_not_due(
            industry=industry,
            response_text=response_text,
            phone_known=conversation_phone_known(conversation),
        )
        need_asked = bot_reply_asks_for_need(response_text, industry)
        record_bot_ask_decision(
            conversation,
            field='need',
            should_ask=need_should,
            asked=need_asked,
            source=source,
        )
        if need_asked:
            _mark_need_asked(conversation)
    except Exception:
        return


def _decimal_setting(name, default='0'):
    raw = getattr(settings, name, None)
    if raw is None:
        raw = os.getenv(name, default)
    try:
        return Decimal(str(raw or default))
    except (InvalidOperation, TypeError, ValueError):
        return Decimal(default)


def _int_from_usage(usage, *keys):
    if not isinstance(usage, dict):
        return 0
    for key in keys:
        value = usage.get(key)
        if value is None:
            continue
        try:
            return int(value)
        except (TypeError, ValueError):
            continue
    return 0


def _usage_token_counts(usage):
    input_tokens = _int_from_usage(
        usage,
        'input_tokens',
        'promptTokens',
        'prompt_tokens',
        'inputTokens',
        'promptTokenCount',
    )
    output_tokens = _int_from_usage(
        usage,
        'output_tokens',
        'completionTokens',
        'completion_tokens',
        'outputTokens',
        'candidatesTokenCount',
    )
    total_tokens = _int_from_usage(
        usage,
        'total_tokens',
        'totalTokens',
        'total_tokens_used',
        'totalTokenCount',
    )
    if not total_tokens:
        total_tokens = input_tokens + output_tokens
    return input_tokens, output_tokens, total_tokens


def _usage_has_tokens(usage):
    return any(_usage_token_counts(usage))


def _collect_usage_dicts(payload, keys):
    collected = []

    def walk(node):
        if isinstance(node, dict):
            for key, value in node.items():
                if key in keys and isinstance(value, dict) and _usage_has_tokens(value):
                    collected.append(value)
            for value in node.values():
                walk(value)
        elif isinstance(node, list):
            for value in node:
                walk(value)

    walk(payload)
    return collected


def _merge_usage_dicts(usages):
    totals = {
        'input_tokens': 0,
        'output_tokens': 0,
        'total_tokens': 0,
    }
    for usage in usages:
        input_tokens, output_tokens, total_tokens = _usage_token_counts(usage)
        totals['input_tokens'] += input_tokens
        totals['output_tokens'] += output_tokens
        totals['total_tokens'] += total_tokens or input_tokens + output_tokens
    if not totals['total_tokens']:
        totals['total_tokens'] = totals['input_tokens'] + totals['output_tokens']
    totals['usage_source_count'] = len(usages)
    return totals


def extract_ai_usage(response_data, token_usage=None):
    usage = token_usage if isinstance(token_usage, dict) else {}
    if _usage_has_tokens(usage):
        return usage

    payload = response_data if isinstance(response_data, dict) else {}
    # Flowise stores provider usage on LLM node outputs, commonly at
    # agentFlowExecutedData[].data.output.usageMetadata. Prefer that shape to
    # avoid double-counting mirrored responseMetadata.usage/x_groq.usage blocks.
    usage_dicts = _collect_usage_dicts(payload, {'usageMetadata', 'tokenUsage'})
    if not usage_dicts:
        usage_dicts = _collect_usage_dicts(payload, {'usage'})
    return _merge_usage_dicts(usage_dicts) if usage_dicts else {}


def _find_first_key(payload, keys):
    if not isinstance(payload, (dict, list)):
        return ''
    stack = [payload]
    seen = 0
    while stack and seen < 2000:
        seen += 1
        current = stack.pop()
        if isinstance(current, dict):
            for key in keys:
                value = current.get(key)
                if _clean(value):
                    return _clean(value)
            stack.extend(current.values())
        elif isinstance(current, list):
            stack.extend(current)
    return ''


def extract_ai_metadata(response_data, token_usage=None):
    payload = response_data if isinstance(response_data, dict) else {}
    usage = token_usage if isinstance(token_usage, dict) else {}
    chatflow_id = _find_first_key(payload, {'chatflowid', 'chatflowId', 'chatflow_id'})
    provider = _clean(usage.get('provider')) or _find_first_key(payload, {'provider', 'llmProvider', 'modelProvider', 'llmModel'})
    model_name = (
        _clean(usage.get('model'))
        or _clean(usage.get('model_name'))
        or _find_first_key(payload, {'model', 'modelName', 'model_name', 'chatModel'})
    )
    if not provider and '/' in model_name:
        provider = model_name.split('/', 1)[0]
    return {
        'chatflow_id': chatflow_id[:255],
        'provider': provider[:100],
        'model_name': model_name[:255],
    }


def record_ai_usage_cost(*, flowise_log, response_data=None, token_usage=None, session_id=''):
    if not flowise_log:
        return None

    try:
        from core.models import AIUsageCost, Conversation

        usage = extract_ai_usage(
            response_data or getattr(flowise_log, 'full_response', {}) or {},
            token_usage if isinstance(token_usage, dict) else getattr(flowise_log, 'token_usage', {}) or {},
        )
        metadata = extract_ai_metadata(response_data or getattr(flowise_log, 'full_response', {}) or {}, usage)

        input_tokens, output_tokens, total_tokens = _usage_token_counts(usage)

        input_rate = _decimal_setting('AI_COST_VND_PER_1K_INPUT_TOKENS')
        output_rate = _decimal_setting('AI_COST_VND_PER_1K_OUTPUT_TOKENS')
        total_rate = _decimal_setting('AI_COST_VND_PER_1K_TOTAL_TOKENS')
        infra_per_request = _decimal_setting('AI_INFRA_COST_VND_PER_REQUEST')

        if input_rate or output_rate:
            api_cost = (Decimal(input_tokens) / Decimal(1000) * input_rate) + (
                Decimal(output_tokens) / Decimal(1000) * output_rate
            )
        else:
            api_cost = Decimal(total_tokens) / Decimal(1000) * total_rate
        total_cost = api_cost + infra_per_request

        conversation = None
        resolved_session_id = _clean(session_id) or _clean(getattr(flowise_log, 'session_id', ''))
        if resolved_session_id:
            conversation = Conversation.objects.filter(session_id=resolved_session_id).first()

        if metadata['chatflow_id'] or metadata['provider'] or metadata['model_name'] or api_cost or usage:
            update_fields = []
            for field in ['chatflow_id', 'provider', 'model_name']:
                if getattr(flowise_log, field, '') != metadata[field]:
                    setattr(flowise_log, field, metadata[field])
                    update_fields.append(field)
            if usage and getattr(flowise_log, 'token_usage', {}) != usage:
                flowise_log.token_usage = usage
                update_fields.append('token_usage')
            if getattr(flowise_log, 'estimated_cost_vnd', Decimal('0')) != api_cost:
                flowise_log.estimated_cost_vnd = api_cost
                update_fields.append('estimated_cost_vnd')
            _save_fields(flowise_log, update_fields)

        cost = AIUsageCost.objects.create(
            flowise_log=flowise_log,
            conversation=conversation,
            session_id=resolved_session_id,
            provider=metadata['provider'],
            model_name=metadata['model_name'],
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            total_tokens=total_tokens,
            api_cost_vnd=api_cost,
            infra_cost_vnd=infra_per_request,
            total_cost_vnd=total_cost,
            pricing_snapshot={
                'input_rate_vnd_per_1k': str(input_rate),
                'output_rate_vnd_per_1k': str(output_rate),
                'total_rate_vnd_per_1k': str(total_rate),
                'infra_cost_vnd_per_request': str(infra_per_request),
            },
        )
        record_kpi_event(
            'ai_usage_recorded',
            conversation=conversation,
            session_id=resolved_session_id,
            actor_type='system',
            source='flowise_log',
            metadata={
                'flowise_log_id': str(flowise_log.id),
                'total_tokens': total_tokens,
                'total_cost_vnd': str(total_cost),
                **metadata,
            },
            created_at=cost.created_at,
        )
        return cost
    except Exception:
        return None
