"""Ai đã xin được SĐT: nhân viên, bot, hay khách tự đưa.

VÌ SAO: thẻ "Lấy được SĐT" chỉ đếm có số hay không. Thẻ "Bot bỏ sót xin SĐT" thì dựa trên
``phone_asked``, sự kiện ghi từ câu bot SINH RA, kể cả khi câu đó không được gửi (chế độ xem
trước hoặc nháp hết hạn). Đo 15/10 trên IRC: 65% số SĐT là do nhân viên xin, chỉ khoảng 14% do
bot, và các thẻ cũ không cho thấy điều đó.

Cách tính, với mỗi phiên có tin khách chứa SĐT (lấy tin ĐẦU TIÊN có số trong kỳ):
1. Lấy câu xin SĐT gần nhất mà TRANG THỰC SỰ ĐÃ GỬI (bảng Message, direction out) trước tin
   đó, trong vòng ``LOOKBACK``.
2. Gán theo ``raw.source`` của câu đó:
   - Nhân viên: ``facebook-echo``, ``agent``, nháp bot đã bị sửa.
   - Bot: ``flowise-bot``, nháp duyệt nguyên văn.
   - Không rõ: ``facebook-graph`` (tin đồng bộ về, không rõ ai gửi).
3. Không có câu xin nào thì tính là khách tự đưa.

Nhận diện "câu xin SĐT" dùng chung ``bot_reply_asks_for_phone`` (theo ngành) với KPI 11.
"""

import re
from datetime import timedelta

from core.kpi import bot_reply_asks_for_phone
from core.models import Conversation, Message

LOOKBACK = timedelta(days=7)
_PHONE_RE = re.compile(r'(?:\+?84|0)[35789]\d{8}')
_SEPARATORS_RE = re.compile(r'[\s.\-]')

ATTRIBUTION_ORDER = ('staff', 'bot', 'self', 'unknown')
ATTRIBUTION_LABELS = {
    'staff': 'Nhân viên xin',
    'bot': 'Bot xin',
    'self': 'Khách tự đưa',
    'unknown': 'Không rõ người gửi',
}
STAFF_SOURCES = frozenset({'facebook-echo', 'agent'})


def contains_phone(text):
    return bool(_PHONE_RE.search(_SEPARATORS_RE.sub('', text or '')))


def classify_asker(raw):
    raw = raw if isinstance(raw, dict) else {}
    source = raw.get('source')
    if source in STAFF_SOURCES:
        return 'staff'
    if source == 'flowise-bot':
        return 'bot'
    if source == 'draft-approved':
        return 'staff' if raw.get('draft_was_edited') else 'bot'
    return 'unknown'


def attribute_phone_captures(session_ids, *, window_start=None):
    """``{bucket: số phiên}`` cho các phiên khách đưa SĐT trong kỳ."""
    inbound = Message.objects.filter(
        session_id__in=session_ids,
        direction='in',
        text__regex=r'[0-9]{3}',
    )
    if window_start is not None:
        inbound = inbound.filter(ts__gte=window_start)

    first_phone_at = {}
    for session_id, text, ts in inbound.order_by('ts').values_list('session_id', 'text', 'ts'):
        if session_id not in first_phone_at and contains_phone(text):
            first_phone_at[session_id] = ts

    counts = {bucket: 0 for bucket in ATTRIBUTION_ORDER}
    if not first_phone_at:
        return counts

    earliest = min(first_phone_at.values()) - LOOKBACK
    # Bộ từ "câu xin SĐT" theo ngành của từng phiên (superuser xem lẫn nhiều công ty).
    industry_by_session = dict(
        Conversation.objects.filter(session_id__in=list(first_phone_at))
        .values_list('session_id', 'company__industry')
    )
    last_ask = {}
    outbound = (
        Message.objects.filter(
            session_id__in=list(first_phone_at),
            direction__in=('out', 'agent'),
            ts__gte=earliest,
        )
        .order_by('ts')
        .values_list('session_id', 'text', 'raw', 'ts')
    )
    for session_id, text, raw, ts in outbound:
        phone_at = first_phone_at[session_id]
        if ts >= phone_at or ts < phone_at - LOOKBACK:
            continue
        if bot_reply_asks_for_phone(text or '', industry_by_session.get(session_id) or ''):
            last_ask[session_id] = classify_asker(raw)

    for session_id in first_phone_at:
        counts[last_ask.get(session_id, 'self')] += 1
    return counts
