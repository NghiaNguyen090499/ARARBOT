"""
Utility functions for chatdash
"""
import re
import unicodedata
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
from django.conf import settings
from django.db.models import Q
from django.utils import timezone
import secrets


def now_utc():
    """Return current UTC datetime"""
    return timezone.now()


def parse_iso(iso_string):
    """
    Parse ISO 8601 datetime string to datetime object
    Handles both with/without timezone info
    """
    if not iso_string:
        return None

    raw = str(iso_string).strip()

    candidates = [raw]
    # Common bug: '+' in timezone offset is decoded as space in querystring.
    # Example: 2026-03-04T10:00:00+00:00 -> 2026-03-04T10:00:00 00:00
    if 'T' in raw and ' ' in raw:
        head, tail = raw.rsplit(' ', 1)
        if len(tail) == 5 and tail[2] == ':':
            candidates.append(f'{head}+{tail}')

    for candidate in candidates:
        try:
            dt = datetime.fromisoformat(candidate.replace('Z', '+00:00'))
            # Make timezone-aware if needed
            if timezone.is_naive(dt):
                dt = timezone.make_aware(dt)
            return dt
        except (ValueError, AttributeError):
            continue
    return None


def to_iso(dt):
    """
    Convert datetime object to ISO 8601 string
    """
    if dt is None:
        return None
    return dt.isoformat()


def localize_datetime(dt, tz_name=None):
    """
    Convert a datetime into the configured local timezone.
    Naive values are assumed to already belong to the target timezone.
    """
    if dt is None:
        return None

    target_tz = ZoneInfo(tz_name or getattr(settings, 'TIME_ZONE', 'Asia/Ho_Chi_Minh'))
    value = dt
    if timezone.is_naive(value):
        value = timezone.make_aware(value, target_tz)
    return timezone.localtime(value, target_tz)


def format_local_datetime(dt, fmt='%d/%m/%Y %H:%M', default='', tz_name=None):
    """
    Format datetime in the configured local timezone.
    """
    localized = localize_datetime(dt, tz_name=tz_name)
    if localized is None:
        return default
    return localized.strftime(fmt)


def generate_token(length=32):
    """
    Generate a secure random token
    """
    return secrets.token_urlsafe(length)


def parse_timestamp_ms(ts_ms):
    """
    Parse timestamp in milliseconds to datetime
    """
    try:
        dt = datetime.fromtimestamp(ts_ms / 1000.0)
        if timezone.is_naive(dt):
            dt = timezone.make_aware(dt)
        return dt
    except (ValueError, TypeError):
        return now_utc()


def normalize_message_text_for_dedupe(text):
    """
    Normalize message text so the same content can be compared reliably
    across Facebook echo payloads, Flowise replies, and dashboard rendering.
    """
    if text is None:
        return ''

    value = unicodedata.normalize('NFKC', str(text))
    value = re.sub(r'[\u200b\u200c\u200d\ufeff]', '', value)
    value = value.replace('\u00a0', ' ')
    value = value.replace('\u202f', ' ')
    value = value.replace('\u2007', ' ')
    value = re.sub(r'\s+', ' ', value).strip()
    return value.casefold()


def is_hidden_duplicate_message(message):
    raw = message.raw if isinstance(getattr(message, 'raw', None), dict) else {}
    return bool(raw.get('hidden_duplicate'))


def exclude_hidden_duplicate_messages(queryset):
    return queryset.filter(
        Q(raw__hidden_duplicate=False) | Q(raw__hidden_duplicate__isnull=True)
    )


def filter_redundant_facebook_outbound_messages(messages, window_seconds=60):
    """
    Hide imported Facebook outbound copies when the original outbound row
    already exists in the same session.

    Typical duplicate sources:
    - `facebook-echo`: Messenger echo webhook for a message we already stored
    - `facebook-graph`: historical sync imported from Graph API
    """
    if not messages:
        return messages

    messages = [msg for msg in messages if not is_hidden_duplicate_message(msg)]
    duplicate_sources = {'facebook-echo', 'facebook-graph'}
    reference_outbound = []
    for msg in messages:
        raw = msg.raw if isinstance(getattr(msg, 'raw', None), dict) else {}
        source = raw.get('source')
        if getattr(msg, 'direction', '') != 'out' or source in duplicate_sources or not msg.text or not msg.ts:
            continue

        normalized_text = normalize_message_text_for_dedupe(msg.text)
        if normalized_text:
            reference_outbound.append((msg, normalized_text))

    filtered_messages = []
    for msg in messages:
        raw = msg.raw if isinstance(getattr(msg, 'raw', None), dict) else {}
        source = raw.get('source')
        if (
            getattr(msg, 'direction', '') == 'out'
            and source in duplicate_sources
            and msg.text
            and msg.ts
        ):
            normalized_text = normalize_message_text_for_dedupe(msg.text)
            if normalized_text:
                duplicate = next(
                    (
                        ref_msg for ref_msg, ref_text in reference_outbound
                        if ref_msg.id != msg.id
                        and ref_text == normalized_text
                        and abs((ref_msg.ts - msg.ts).total_seconds()) <= window_seconds
                    ),
                    None,
                )
                if duplicate:
                    continue

        filtered_messages.append(msg)

    return filtered_messages


def extract_phone_number(text):
    """
    Trích xuất số điện thoại Việt Nam từ text
    
    Args:
        text: Text cần tìm số điện thoại
        
    Returns:
        str: Số điện thoại đã chuẩn hóa (0xxxxxxxxx) hoặc None nếu không tìm thấy
    """
    if not text:
        return None
    
    # Pattern để tìm số điện thoại Việt Nam
    # Hỗ trợ: 0xxxxxxxxx, +84xxxxxxxxx, 84xxxxxxxxx, 0xxx-xxx-xxx, 0xxx.xxx.xxx
    phone_patterns = [
        r'0\d{9}',  # 0xxxxxxxxx (10 số)
        r'\+84\d{9}',  # +84xxxxxxxxx
        r'84\d{9}',  # 84xxxxxxxxx (11 số)
        r'0\d{3}[-.\s]?\d{3}[-.\s]?\d{4}',  # 0xxx-xxx-xxx hoặc 0xxx.xxx.xxx
    ]
    
    for pattern in phone_patterns:
        matches = re.findall(pattern, text)
        if matches:
            # Lấy số đầu tiên tìm được
            phone = matches[0]
            # Loại bỏ ký tự đặc biệt
            phone = re.sub(r'[-.\s]', '', phone)
            
            # Chuẩn hóa: nếu bắt đầu bằng +84 hoặc 84, chuyển về 0
            if phone.startswith('+84'):
                phone = '0' + phone[3:]
            elif phone.startswith('84') and len(phone) == 11:
                phone = '0' + phone[2:]
            
            # Kiểm tra độ dài hợp lệ (10 số) và bắt đầu bằng 0
            if len(phone) == 10 and phone.startswith('0'):
                # Kiểm tra số đầu tiên sau 0 phải từ 3-9 (số đầu mạng hợp lệ)
                if phone[1] in '3456789':
                    return phone
    
    return None


def check_and_save_phone_number(conversation, text):
    """
    Kiểm tra và lưu số điện thoại từ text vào conversation metadata
    
    Args:
        conversation: Conversation object
        text: Text cần kiểm tra số điện thoại
        
    Returns:
        tuple: (phone_number: str or None, is_new: bool)
               - phone_number: Số điện thoại tìm được hoặc None
               - is_new: True nếu số điện thoại mới được tìm thấy và lưu
    """
    if not conversation or not text:
        return None, False
    
    # Extract số điện thoại từ text
    phone = extract_phone_number(text)
    
    if not phone:
        return None, False
    
    # Lấy metadata hiện tại
    metadata = conversation.metadata or {}
    existing_phone = metadata.get('phone') or metadata.get('customer_phone')
    
    # Nếu đã có số điện thoại và giống nhau, không cần update
    if existing_phone == phone:
        return phone, False
    
    # Lưu số điện thoại mới vào metadata
    metadata['phone'] = phone
    metadata['customer_phone'] = phone
    metadata['phone_extracted_at'] = timezone.now().isoformat()
    
    conversation.metadata = metadata
    conversation.save(update_fields=['metadata'])

    try:
        from core.kpi import mark_phone_collected

        customer = getattr(conversation, 'customer_profile', None)
        mark_phone_collected(
            conversation=conversation,
            customer=customer,
            phone=phone,
            source='message_phone_extractor',
            actor_type='system',
        )
    except Exception:
        pass
    
    return phone, True


def should_ask_for_phone(conversation):
    """
    Kiểm tra xem có nên hỏi số điện thoại không
    
    Args:
        conversation: Conversation object
        
    Returns:
        bool: True nếu nên hỏi số điện thoại
    """
    if not conversation:
        return False

    # Do not let bot-side collection logic modify conversations already handed
    # over to humans; the agent owns the next question at that point.
    if getattr(conversation, 'mode', '') != 'bot' or getattr(conversation, 'first_escalated_to_human_at', None):
        return False
	    
    metadata = conversation.metadata or {}
	    
    # Nếu đã có số điện thoại, không cần hỏi
    if metadata.get('phone') or metadata.get('customer_phone'):
        return False

    try:
        customer = conversation.customer_profile
        if getattr(customer, 'phone', ''):
            return False
    except Exception:
        pass
    
    # KPI prompt cadence is configurable so analytics does not force one fixed
    # sales policy across campaigns.
    cooldown_minutes = getattr(settings, 'KPI_PHONE_ASK_COOLDOWN_MINUTES', 5)
    min_inbound_messages = getattr(settings, 'KPI_PHONE_ASK_MIN_INBOUND_MESSAGES', 2)

    # Kiểm tra xem đã hỏi gần đây chưa
    last_asked = metadata.get('phone_asked_at')
    if last_asked:
        try:
            asked_time = datetime.fromisoformat(last_asked.replace('Z', '+00:00'))
            if timezone.is_naive(asked_time):
                asked_time = timezone.make_aware(asked_time)
            
            if timezone.now() - asked_time < timedelta(minutes=cooldown_minutes):
                return False
        except (ValueError, TypeError):
            pass
    
    # Kiểm tra số lượng tin nhắn - chỉ hỏi sau khi hội thoại đủ dài theo config.
    from core.models import Message
    message_count = Message.objects.filter(
        session_id=conversation.session_id,
        direction='in'
    ).count()
    
    if message_count < min_inbound_messages:
        return False
    
    return True


def mark_phone_asked(conversation):
    """
    Đánh dấu đã hỏi số điện thoại
    
    Args:
        conversation: Conversation object
    """
    if not conversation:
        return
    
    metadata = conversation.metadata or {}
    metadata['phone_asked_at'] = timezone.now().isoformat()
    conversation.metadata = metadata
    conversation.save(update_fields=['metadata'])

