"""Báo cho IRC agent (crm-chatai) những tin trang ĐÃ GỬI tới khách.

VÌ SAO: trước đây ChatDash chỉ đẩy tin KHÁCH sang IRC (``_sync_facebook_incoming_to_agent``).
Tin nhân viên gõ, dù trên Facebook hay trong ChatDash, dừng lại ở đây. Bot vì thế mù với nửa
cuộc hội thoại mà khách thực sự thấy. Đo 15/10: 65% số SĐT khách để lại là do nhân viên xin, chỉ
khoảng 14% là do bot, và bot không biết những câu nhân viên đã hỏi.

Mỗi tin gửi đi được phân làm hai loại:
- ``staff``: nhân viên gõ (``facebook-echo``, ``agent``) hoặc sửa nháp bot trước khi gửi.
- ``bot``: câu bot được gửi nguyên văn (``flowise-bot``, nháp duyệt không sửa). Kèm mid tin
  khách mà câu đó trả lời, để IRC đánh dấu đúng lượt bot là ĐÃ tới khách.

Không báo ``facebook-graph``: đó là tin cũ kéo về từ Graph API khi đồng bộ, không rõ ai gửi, và
tới không theo thứ tự thời gian.
"""

import logging

import requests
from django.conf import settings

logger = logging.getLogger(__name__)

STAFF_SOURCES = frozenset({'agent', 'facebook-echo'})
OUTBOUND_DIRECTIONS = frozenset({'out', 'agent'})


class IrcOutboundRetryable(Exception):
    """IRC tạm thời không nhận (5xx/429): để celery thử lại."""


def build_facebook_outbound_ingest_url(api_base):
    from core.facebook_views import _build_facebook_ingest_url

    return f"{_build_facebook_ingest_url(api_base)}/outbound"


def _raw(message):
    return message.raw if isinstance(message.raw, dict) else {}


def _outbound_mid(message):
    raw = _raw(message)
    nested = raw.get('message') if isinstance(raw.get('message'), dict) else {}
    for value in (
        nested.get('mid'),
        raw.get('mid'),
        raw.get('fb_message_id'),
        raw.get('message_id'),
    ):
        if value:
            return str(value)
    # Gửi qua API mà Facebook không trả mid: id tin ChatDash vẫn đủ để IRC chống trùng.
    return f"chatdash-out:{message.id}"


def _draft_original_mid(draft_id):
    from core.models import MessageDraft

    if not draft_id:
        return None
    ai_meta = (
        MessageDraft.objects.filter(id=draft_id).values_list('ai_meta', flat=True).first()
    )
    if isinstance(ai_meta, dict) and ai_meta.get('original_mid'):
        return str(ai_meta['original_mid'])
    return None


def classify_outbound(message):
    """``(sender_kind, reply_to_mid)``, hoặc ``None`` nếu tin này không cần báo."""
    if message is None or message.direction not in OUTBOUND_DIRECTIONS:
        return None
    if not str(message.session_id or '').startswith('facebook:'):
        return None
    if not (message.text or '').strip():
        return None
    raw = _raw(message)
    if raw.get('hidden_duplicate') or raw.get('test_only'):
        return None
    source = raw.get('source')
    if source in STAFF_SOURCES:
        return 'staff', None
    if source == 'followup':
        # Tin nhắc lại tự động (core/followup.py): bot lưu như một lượt trang để
        # lượt sau biết khách đang trả lời tin nhắc.
        return 'followup', None
    if source == 'flowise-bot':
        return 'bot', (str(raw.get('original_mid') or '') or None)
    if source == 'draft-approved':
        # Nháp đã sửa thì câu khách đọc là lời nhân viên, không còn là câu bot đã lưu.
        if raw.get('draft_was_edited'):
            return 'staff', None
        return 'bot', _draft_original_mid(raw.get('draft_id'))
    return None


def _page_for(message):
    from core.facebook_views import get_active_facebook_page
    from core.models import Conversation

    page_id = _raw(message).get('page_id')
    if not page_id:
        conversation = Conversation.objects.filter(session_id=message.session_id).first()
        metadata = conversation.metadata if conversation and isinstance(conversation.metadata, dict) else {}
        page_id = metadata.get('page_id')
    if not page_id:
        return None
    return get_active_facebook_page(page_id=page_id)


def sync_outbound_message(message_id):
    """Báo một tin gửi đi sang IRC. Trả về nhãn kết quả để log/test.

    Ném ``IrcOutboundRetryable`` hoặc lỗi ``requests`` khi đáng thử lại.
    """
    from core.facebook_views import _facebook_agent_connection_config
    from core.models import Message
    from core.network_security import validate_outbound_url

    message = Message.objects.filter(id=message_id).first()
    classified = classify_outbound(message)
    if classified is None:
        return 'skipped'
    sender_kind, reply_to_mid = classified

    page = _page_for(message)
    if page is None:
        return 'no_page'
    config = _facebook_agent_connection_config(page)
    if not config['api_base'] or not config['api_token']:
        return 'not_configured'

    url = build_facebook_outbound_ingest_url(config['api_base'])
    scheme = url.split(':', 1)[0].lower()
    allowed_schemes = ('https', 'http') if settings.DEBUG or scheme == 'http' else ('https',)
    ok_url, reason = validate_outbound_url(
        url,
        allowed_schemes=allowed_schemes,
        allowed_hosts=config['allowed_hosts'],
        allow_private_hosts=config['allow_private_hosts'],
    )
    if not ok_url:
        logger.error("Blocked IRC outbound ingest URL %s: %s", url, reason)
        return 'blocked_url'

    timeout = config['request_timeout']
    try:
        timeout = min(float(timeout), 10.0) if timeout is not None else 5.0
    except (TypeError, ValueError):
        timeout = 5.0

    payload = {
        'sessionId': message.session_id,
        'messageId': _outbound_mid(message),
        'text': message.text,
        'timestamp': message.ts.isoformat() if message.ts else None,
        'senderKind': sender_kind,
        'replyToMid': reply_to_mid,
        'source': _raw(message).get('source'),
    }
    if sender_kind == 'followup':
        payload['followUpId'] = _raw(message).get('followup_id')
        payload['followUpGroup'] = _raw(message).get('followup_group')
    response = requests.post(
        url=url,
        json=payload,
        headers={
            'Content-Type': 'application/json',
            'Accept': 'application/json',
            'Authorization': f"Bearer {config['api_token']}",
        },
        timeout=timeout,
    )
    if response.status_code == 200:
        result = response.json() if response.content else {}
        status = result.get('status', 'ok') if isinstance(result, dict) else 'ok'
        logger.info(
            "IRC outbound ingest: session=%s kind=%s status=%s",
            message.session_id, sender_kind, status,
        )
        return status
    if response.status_code == 429 or response.status_code >= 500:
        raise IrcOutboundRetryable(f"IRC outbound ingest HTTP {response.status_code}")
    logger.error(
        "IRC outbound ingest rejected: status=%s session=%s kind=%s",
        response.status_code, message.session_id, sender_kind,
    )
    return f'rejected_{response.status_code}'
