"""
Nhắc lại khách Facebook im lặng (follow-up).

ChatDash lo THỜI GIAN và GỬI: hẹn giờ ~23h sau tin cuối của khách, chỉ gửi trong khung
08:30–22:00 (ngoài khung thì dời SỚM về 21:45, không bao giờ dời muộn qua mốc 24h của
Meta), huỷ khi khách/nhân viên nhắn, kiểm tra cửa sổ 24h, rồi gửi.
Bot crm-chatai lo ĐỌC HỘI THOẠI: ``POST {bot}/api/v1/followup/evaluate`` trả nhắc hay
không, nhóm nào, biến điền mẫu.

Nguyên tắc: KHÔNG CHẮC THÌ KHÔNG NHẮC — mọi lỗi/thiếu dữ liệu đều dẫn tới không gửi.
Thiết kế đầy đủ: crm-chatai docs/thiet-ke-follow-up-nhac-lai-20261125.md.
"""
from __future__ import annotations

import json
import logging
import re
import string
from copy import deepcopy
from datetime import datetime, time, timedelta
from urllib.parse import urlparse
from zoneinfo import ZoneInfo

import requests
from django.db import IntegrityError, transaction
from django.utils import timezone

logger = logging.getLogger(__name__)

METADATA_KEY = 'followup'
OPT_OUT_KEY = 'followup_opt_out'
FACEBOOK_WINDOW = timedelta(hours=24)
# IRC: nhân viên là người trả lời chính (~mọi hội thoại Facebook ở chế độ human, ~80% có tin
# nhân viên — đo 28/11). Vì vậy "có nhân viên" KHÔNG chặn nhắc; chỉ chặn khi nhân viên VỪA
# nhắn trong `staff_quiet_hours` (đang trực tiếp xử lý). Nội dung (đã có số, hẹn gọi, chuyển
# Zalo...) do bot + lớp kiểm duyệt AI đọc.
STAFF_SOURCES = frozenset({'agent', 'facebook-echo', 'draft-approved'})
MAX_TEXT_CHARS = 400
MAX_ATTEMPTS = 6

GROUPS = ('G1_AD_CLICK', 'G2_ASKED', 'G3_NO_CONTACT', 'G4_HESITATE')
GROUP_LABELS = {
    'G1_AD_CLICK': 'Câu hỏi quảng cáo',
    'G2_ASKED': 'Hỏi giá/dịch vụ',
    'G3_NO_CONTACT': 'Chưa cho liên hệ',
    'G4_HESITATE': 'Phân vân',
}
ALLOWED_VARS = ('xung_ho', 'ten', 'chu_de', 'hotline')

# Mẫu NHÁP chờ khách duyệt (docs §6). Mỗi nhóm: bản đầy đủ trước, bản "trơn" (ít biến) sau.
# Render chọn bản đầu tiên điền đủ biến.
DEFAULT_TEMPLATES = {
    'G1_AD_CLICK': [
        'Dạ IRC chào {xung_ho} ạ. Hôm qua {xung_ho} có quan tâm tới chương trình phục hồi bên em, '
        'không biết {xung_ho} còn băn khoăn gì để em hỗ trợ thêm không ạ?',
    ],
    'G2_ASKED': [
        'Dạ {xung_ho} ơi, em nhắn lại để xem {xung_ho} đã xem kỹ thông tin về {chu_de} chưa ạ. '
        'Nếu cần chuyên viên tư vấn chi tiết cho tình trạng của mình, {xung_ho} cứ nhắn em nhé.',
        'Dạ {xung_ho} ơi, em nhắn lại để xem {xung_ho} đã xem kỹ thông tin bên em gửi chưa ạ. '
        'Nếu cần chuyên viên tư vấn chi tiết cho tình trạng của mình, {xung_ho} cứ nhắn em nhé.',
    ],
    'G3_NO_CONTACT': [
        'Dạ {xung_ho} ơi, nếu tiện {xung_ho} để lại số điện thoại, chuyên viên bên em sẽ gọi '
        'tư vấn kỹ hơn cho tình trạng của {xung_ho} ạ.',
    ],
    'G4_HESITATE': [
        'Dạ em chào {xung_ho}, không biết {xung_ho} đã cân nhắc thêm được chưa ạ? '
        'Nếu còn điều gì băn khoăn, {xung_ho} cứ hỏi em nhé.',
    ],
}

DEFAULT_SETTINGS = {
    'enabled': False,
    'mode': 'preview',                 # preview | live
    'delay_minutes': 23 * 60,
    'window_start': '08:30',
    'window_end': '22:00',
    'end_buffer_minutes': 15,
    'safety_minutes': 30,
    'min_gap_minutes': 12 * 60,
    'cooldown_days': 7,
    'staff_quiet_hours': 3,
    # Chế độ Xem trước: đưa vào hàng chờ sớm hơn giờ gửi chừng này phút để nhân viên kịp
    # duyệt. Ca thật 28/11: hẹn đúng 23h thì từ lúc vào hàng chờ tới hạn 24h chỉ còn 30 phút.
    'review_lead_minutes': 240,
    'skip_human_mode': False,
    'timezone': 'Asia/Ho_Chi_Minh',
    'groups': {g: True for g in GROUPS},
    'templates': deepcopy(DEFAULT_TEMPLATES),
}
# Trần cứng: không cấu hình nào được hẹn quá 23h30 sau tin khách (chính sách 24h).
MAX_DELAY_MINUTES = 23 * 60 + 30


# ----------------------------------------------------------------- settings

def _clock(value, fallback):
    try:
        hh, mm = str(value).split(':', 1)
        return time(int(hh), int(mm))
    except (TypeError, ValueError):
        return fallback


def normalize_settings(raw):
    cfg = deepcopy(DEFAULT_SETTINGS)
    if not isinstance(raw, dict):
        return cfg
    cfg['enabled'] = bool(raw.get('enabled', cfg['enabled']))
    if raw.get('mode') in ('preview', 'live'):
        cfg['mode'] = raw['mode']
    if 'skip_human_mode' in raw:
        cfg['skip_human_mode'] = bool(raw['skip_human_mode'])
    for key in ('delay_minutes', 'end_buffer_minutes', 'safety_minutes', 'min_gap_minutes', 'cooldown_days',
                'staff_quiet_hours', 'review_lead_minutes'):
        try:
            cfg[key] = max(0, int(raw.get(key, cfg[key])))
        except (TypeError, ValueError):
            pass
    cfg['delay_minutes'] = min(cfg['delay_minutes'], MAX_DELAY_MINUTES)
    cfg['safety_minutes'] = max(cfg['safety_minutes'], 15)
    for key in ('window_start', 'window_end'):
        if _clock(raw.get(key), None):
            cfg[key] = raw[key]
    if isinstance(raw.get('groups'), dict):
        for g in GROUPS:
            if g in raw['groups']:
                cfg['groups'][g] = bool(raw['groups'][g])
    if isinstance(raw.get('templates'), dict):
        for g in GROUPS:
            items = raw['templates'].get(g)
            if isinstance(items, str):
                items = [items]
            if isinstance(items, list):
                cleaned = [str(t).strip()[:MAX_TEXT_CHARS] for t in items if str(t).strip()]
                if cleaned:
                    cfg['templates'][g] = cleaned
    return cfg


def page_settings(page):
    metadata = getattr(page, 'metadata', None)
    return normalize_settings((metadata or {}).get(METADATA_KEY) if isinstance(metadata, dict) else None)


def save_page_settings(page, raw):
    cfg = normalize_settings(raw)
    metadata = dict(page.metadata or {})
    metadata[METADATA_KEY] = cfg
    page.metadata = metadata
    page.save(update_fields=['metadata'])
    return cfg


def page_for_conversation(conversation):
    from core.facebook_models import FacebookPage

    metadata = conversation.metadata if isinstance(conversation.metadata, dict) else {}
    page_id = metadata.get('page_id')
    if not page_id:
        return None
    return FacebookPage.objects.filter(page_id=page_id, is_active=True).first()


# ----------------------------------------------------------------- timing

def compute_due_at(last_in, cfg):
    """``(due_at, hard_deadline)`` hoặc ``None`` khi không có slot hợp lệ. Xem docs §4."""
    tz = ZoneInfo(cfg.get('timezone') or 'Asia/Ho_Chi_Minh')
    start = _clock(cfg['window_start'], time(8, 30))
    end = _clock(cfg['window_end'], time(22, 0))
    hard_deadline = last_in + FACEBOOK_WINDOW - timedelta(minutes=cfg['safety_minutes'])
    target = last_in + timedelta(minutes=cfg['delay_minutes'])
    local = target.astimezone(tz)

    if start <= local.time() <= end:
        due = target
    else:
        # Mốc hợp lệ MUỘN NHẤT không vượt target: window_end − buffer của hôm nay (nếu
        # target sau window_end) hoặc của hôm trước (nếu target trước window_start).
        day = local.date() if local.time() > end else local.date() - timedelta(days=1)
        latest = datetime.combine(day, end, tzinfo=tz) - timedelta(minutes=cfg['end_buffer_minutes'])
        due = latest.astimezone(target.tzinfo or tz)

    if due - last_in < timedelta(minutes=cfg['min_gap_minutes']) or due > hard_deadline:
        return None
    return due, hard_deadline


def review_open_at(due, last_in, cfg):
    """Chế độ Xem trước: lúc đưa vào hàng chờ duyệt = giờ gửi − review_lead, nhưng không sớm
    hơn ``min_gap`` sau tin khách. Mở hàng chờ lúc đêm cũng được — sáng nhân viên vào là thấy,
    hạn chót (24h − biên an toàn) không đổi."""
    lead = timedelta(minutes=cfg['review_lead_minutes'])
    return max(due - lead, last_in + timedelta(minutes=cfg['min_gap_minutes']))


def in_send_window(moment, cfg):
    tz = ZoneInfo(cfg.get('timezone') or 'Asia/Ho_Chi_Minh')
    local = moment.astimezone(tz).time()
    return _clock(cfg['window_start'], time(8, 30)) <= local <= _clock(cfg['window_end'], time(22, 0))


# ----------------------------------------------------------------- closing acks

# Câu chào kết thúc: khách đã nhận câu trả lời và chỉ đáp lễ ("Ok", "Dạ vâng em cảm ơn ạ").
# Đo 28/11: phần lớn hội thoại "khách nhắn cuối, chưa ai rep" là loại này — thực chất là
# khách được trả lời xong rồi im, đúng nhóm cần nhắc. Câu hỏi/thông tin thật ("Hà Nội",
# ảnh) vẫn là CHƯA được trả lời và đi sang danh sách "Chờ trả lời" cho nhân viên.
# Nhận theo TỪ: mọi từ phải thuộc bảng dưới, và có ít nhất một từ "lõi" (ok/vâng/cảm ơn...).
_ACK_CORE = {
    'ok', 'oke', 'okie', 'okay', 'oki', 'okela', 'ukie', 'uk', 'ừ', 'ừm', 'um', 'vâng', 'vg', 'vang',
    'được', 'đc', 'dc', 'cảm', 'cám', 'cam', 'thanks', 'thank', 'tks', 'thx', 'cảmơn', 'camon',
    'rồi', 'roi', 'r', 'hiểu', 'biết', 'oh', 'à', 'a', 'ồ', 'oki',
}
_ACK_FILLER = {
    'dạ', 'da', 'ạ', 'nhé', 'nhe', 'nha', 'nhá', 'bạn', 'ban', 'ad', 'admin', 'em', 'e', 'chị', 'chi',
    'anh', 'mình', 'minh', 'bác', 'bac', 'sĩ', 'sỹ', 'sy', 'bs', 'ơn', 'on', 'you', 'nhiều', 'nhieu', 'lắm',
    'lam', 'xin', 'shop', 'trung', 'tâm', 'tam', 'irc', 'ok', 'vậy', 'vay', 'thế', 'the', 'thôi',
    'thoi', 'đã', 'da', 'rõ', 'ro', 'ra', 'nè', 'ne', 'hen', 'nhá', 'luôn', 'luon', 'đó', 'do',
}
_ACK_STRIP_RE = re.compile(r"[^\w\s]", re.UNICODE)


def is_closing_ack(text):
    words = _ACK_STRIP_RE.sub(' ', (text or '').casefold()).split()
    if not words or len(words) > 10:
        return False
    if not all(w in _ACK_CORE or w in _ACK_FILLER for w in words):
        return False
    return any(w in _ACK_CORE for w in words)


def trailing_inbound(session_id):
    """Các tin khách SAU tin trang cuối cùng (cũ → mới)."""
    from core.models import Message

    last_out = (
        Message.objects.filter(session_id=session_id, direction__in=('out', 'agent'))
        .order_by('-ts').values_list('ts', flat=True).first()
    )
    qs = Message.objects.filter(session_id=session_id, direction='in')
    if last_out:
        qs = qs.filter(ts__gt=last_out)
    return list(qs.order_by('ts')), last_out


def awaiting_reply(session_id):
    """True khi khách còn câu chưa ai trả lời (không tính câu chào kết thúc)."""
    trailing, _ = trailing_inbound(session_id)
    return any(not is_closing_ack(m.text) for m in trailing)


# ----------------------------------------------------------------- signals

def _raw(message):
    return message.raw if isinstance(getattr(message, 'raw', None), dict) else {}


def ad_click_payload(message):
    """Dữ liệu quảng cáo Facebook gắn khi khách bấm câu hỏi gợi ý, hoặc ``{}``."""
    quick_reply = (_raw(message).get('message') or {}).get('quick_reply') or {}
    payload = quick_reply.get('payload')
    if isinstance(payload, str):
        try:
            payload = json.loads(payload)
        except ValueError:
            return {}
    return payload if isinstance(payload, dict) and payload.get('ad_id') else {}


def ad_click_signal(session_id, last_in_message):
    from core.models import Message

    last = ad_click_payload(last_in_message)
    ever = bool(last) or Message.objects.filter(
        session_id=session_id, direction='in', raw__icontains='ad_id',
    ).filter(raw__icontains='quick_reply').exists()
    return {'lastIsAdClick': bool(last), 'everAdClick': ever, 'adId': last.get('ad_id')}


def is_staff_message(message):
    raw = _raw(message)
    if raw.get('hidden_duplicate') or raw.get('test_only'):
        return False
    if message.direction == 'agent':
        return True
    source = raw.get('source')
    if source == 'draft-approved':
        return bool(raw.get('draft_was_edited'))
    return source in STAFF_SOURCES


def latest_inbound(session_id):
    from core.models import Message

    return Message.objects.filter(session_id=session_id, direction='in').order_by('-ts').first()


# ----------------------------------------------------------------- scheduling

def schedule_candidates(now=None):
    """Bước A: tạo FollowUp ``scheduled`` cho các đợt im lặng mới. Trả số bản ghi tạo."""
    from core.models import Conversation, FollowUp

    now = now or timezone.now()
    created = 0
    pages = {}
    conversations = Conversation.objects.filter(
        channel='facebook', closed_at__isnull=True, last_message_at__gte=now - FACEBOOK_WINDOW,
    )
    for conversation in conversations.iterator():
        page_id = (conversation.metadata or {}).get('page_id') if isinstance(conversation.metadata, dict) else None
        if page_id not in pages:
            pages[page_id] = page_for_conversation(conversation)
        page = pages[page_id]
        if page is None:
            continue
        cfg = page_settings(page)
        if not cfg['enabled']:
            continue
        last_in = latest_inbound(conversation.session_id)
        if last_in is None or not last_in.ts or now - last_in.ts >= FACEBOOK_WINDOW:
            continue
        if FollowUp.objects.filter(session_id=conversation.session_id, last_customer_message=last_in).exists():
            continue
        slot = compute_due_at(last_in.ts, cfg)
        if slot is None:
            continue
        due_at, hard_deadline = slot
        if cfg['mode'] == 'preview':
            due_at = review_open_at(due_at, last_in.ts, cfg)
        try:
            with transaction.atomic():
                FollowUp.objects.create(
                    company=conversation.company,
                    conversation=conversation,
                    session_id=conversation.session_id,
                    page_id=page.page_id,
                    last_customer_message=last_in,
                    last_customer_message_at=last_in.ts,
                    due_at=due_at,
                    hard_deadline=hard_deadline,
                    mode=cfg['mode'],
                )
            created += 1
        except IntegrityError:
            continue
    return created


def precheck(follow_up, cfg, now=None):
    """Chốt chặn phía ChatDash (rẻ, không gọi bot). Trả ``reason_code`` hoặc ``None``."""
    from core.models import FollowUp, Message
    from core.messaging import facebook_messaging_window_error

    now = now or timezone.now()
    conversation = follow_up.conversation
    if not cfg['enabled']:
        return 'disabled'
    if conversation.channel != 'facebook':
        return 'not_facebook'
    if conversation.closed_at:
        return 'closed'
    if cfg['skip_human_mode'] and conversation.mode == 'human':
        return 'human_mode'
    if (conversation.metadata or {}).get(OPT_OUT_KEY):
        return 'opted_out'
    last_in = latest_inbound(conversation.session_id)
    if last_in is None or last_in.pk != follow_up.last_customer_message_id:
        return 'customer_replied'
    recent_outbound = Message.objects.filter(
        session_id=conversation.session_id, direction__in=('out', 'agent'),
        ts__gte=now - timedelta(hours=cfg['staff_quiet_hours']),
    )
    if any(is_staff_message(m) for m in recent_outbound):
        return 'staff_involved'
    # Tin cuối là của khách: nếu chỉ là câu chào kết thúc thì coi như đã được trả lời và
    # xét nhắc bình thường; còn câu thật chưa ai trả lời thì không nhắc tự động — nó nằm
    # ở danh sách "Chờ trả lời" cho nhân viên.
    if awaiting_reply(conversation.session_id):
        return 'last_is_customer'
    if FollowUp.objects.filter(
        session_id=conversation.session_id, status=FollowUp.STATUS_SENT,
        sent_at__gte=now - timedelta(days=cfg['cooldown_days']),
    ).exclude(pk=follow_up.pk).exists():
        return 'cooldown'
    if now > follow_up.hard_deadline or facebook_messaging_window_error(
        conversation, safety_minutes=cfg['safety_minutes'],
    ):
        return 'window_closed'
    return None


PRECHECK_TEXTS = {
    'disabled': 'Nhắc lại đang tắt cho Page này',
    'not_facebook': 'Không phải hội thoại Facebook',
    'closed': 'Hội thoại đã đóng',
    'human_mode': 'Nhân viên đang tiếp quản hội thoại',
    'opted_out': 'Khách đã được đánh dấu không nhắc',
    'customer_replied': 'Khách đã nhắn thêm',
    'staff_involved': 'Nhân viên vừa nhắn khách (đang trực tiếp xử lý)',
    'last_is_customer': 'Khách còn câu chưa ai trả lời — xem tab Chờ trả lời',
    'cooldown': 'Khách đã được nhắc trong 7 ngày qua',
    'window_closed': 'Quá hạn 24 giờ của Facebook',
    'group_disabled': 'Nhóm nhắc này đang tắt',
    'bot_unknown_session': 'Bot chưa có hội thoại của khách này',
    'render_failed': 'Không soạn được câu nhắc từ mẫu',
}


# ----------------------------------------------------------------- bot API

def bot_followup_url(api_base, path='evaluate'):
    """``.../api/v1/prediction[/<flow>]`` → ``.../api/v1/followup/<path>``."""
    parsed = urlparse(str(api_base or '').strip())
    base = parsed.path.rstrip('/')
    marker = base.find('/prediction')
    if marker >= 0:
        base = base[:marker]
    return parsed._replace(path=f'{base}/followup/{path}', params='', query='', fragment='').geturl()


class BotUnavailable(Exception):
    pass


def _bot_post(page, path, payload):
    from core.facebook_views import _facebook_agent_connection_config
    from core.network_security import validate_outbound_url
    from django.conf import settings as dj_settings

    config = _facebook_agent_connection_config(page)
    if not config['api_base'] or not config['api_token']:
        raise BotUnavailable('not_configured')
    url = bot_followup_url(config['api_base'], path)
    scheme = url.split(':', 1)[0].lower()
    allowed = ('https', 'http') if dj_settings.DEBUG or scheme == 'http' else ('https',)
    ok, reason = validate_outbound_url(
        url, allowed_schemes=allowed, allowed_hosts=config['allowed_hosts'],
        allow_private_hosts=config['allow_private_hosts'],
    )
    if not ok:
        raise BotUnavailable(f'blocked_url:{reason}')
    try:
        response = requests.post(
            url, json=payload, timeout=20,
            headers={'Authorization': f"Bearer {config['api_token']}", 'Accept': 'application/json'},
        )
    except requests.RequestException as exc:
        raise BotUnavailable(type(exc).__name__) from exc
    if response.status_code == 404:
        return None
    if response.status_code != 200:
        raise BotUnavailable(f'http_{response.status_code}')
    return response.json()


def evaluate_with_bot(follow_up, page, ad_signal, dry_run=False, staff_quiet_hours=3):
    inbound = _raw(follow_up.last_customer_message).get('message')
    payload = {
        'followUpId': str(follow_up.pk),
        'sessionId': follow_up.session_id,
        'lastCustomerMessageId': inbound.get('mid') if isinstance(inbound, dict) else None,
        'lastCustomerMessageAt': follow_up.last_customer_message_at.isoformat(),
        'adClick': ad_signal,
        'staffInvolved': False,
        'staffQuietHours': staff_quiet_hours,
        'dryRun': dry_run,
    }
    return _bot_post(page, 'evaluate', payload)


def notify_bot_opt_out(conversation, opt_out):
    page = page_for_conversation(conversation)
    if page is None:
        return False
    try:
        _bot_post(page, 'opt-out', {'sessionId': conversation.session_id, 'optOut': bool(opt_out)})
        return True
    except BotUnavailable as exc:
        logger.warning('Không báo được opt-out sang bot: %s %s', conversation.session_id, exc)
        return False


# ----------------------------------------------------------------- render

class _SafeVars(dict):
    def __missing__(self, key):
        raise KeyError(key)


def _template_fields(template):
    return {name for _, name, _, _ in string.Formatter().parse(template) if name}


def render_text(group, variables, cfg):
    """Câu nhắc từ mẫu đầu tiên điền đủ biến; ``None`` nếu không mẫu nào dùng được."""
    variables = {k: (str(v).strip() if v else '') for k, v in (variables or {}).items() if k in ALLOWED_VARS}
    variables.setdefault('xung_ho', 'anh/chị')
    if not variables['xung_ho']:
        variables['xung_ho'] = 'anh/chị'
    for template in cfg['templates'].get(group) or DEFAULT_TEMPLATES.get(group, []):
        fields = _template_fields(template)
        if not fields.issubset(ALLOWED_VARS) or any(not variables.get(f) for f in fields):
            continue
        try:
            text = template.format_map(_SafeVars(variables))
        except (KeyError, ValueError, IndexError):
            continue
        text = re.sub(r'\s+', ' ', text).strip()
        if text and '{' not in text and '}' not in text and len(text) <= MAX_TEXT_CHARS:
            # "anh/chị" đầu câu → viết hoa chữ đầu
            return text[0].upper() + text[1:]
    return None


# ----------------------------------------------------------------- processing

def _finish(follow_up, status, reason_code='', reason_text='', **fields):
    follow_up.status = status
    if reason_code:
        follow_up.reason_code = reason_code
    if reason_text or reason_code:
        follow_up.reason_text = reason_text or PRECHECK_TEXTS.get(reason_code, reason_code)
    for key, value in fields.items():
        setattr(follow_up, key, value)
    follow_up.save()
    return follow_up


def process_follow_up(follow_up, now=None):
    """Bước B cho một bản ghi đến hạn. Gọi trong transaction đã khoá dòng."""
    from core.models import FollowUp

    now = now or timezone.now()
    page = page_for_conversation(follow_up.conversation)
    if page is None:
        return _finish(follow_up, FollowUp.STATUS_SKIPPED, 'disabled')
    cfg = page_settings(page)

    reason = precheck(follow_up, cfg, now)
    if reason == 'window_closed':
        return _finish(follow_up, FollowUp.STATUS_EXPIRED, reason)
    if reason:
        return _finish(follow_up, FollowUp.STATUS_SKIPPED if reason != 'customer_replied'
                       else FollowUp.STATUS_CANCELLED, reason)

    ad_signal = ad_click_signal(follow_up.session_id, follow_up.last_customer_message)
    follow_up.ad_signal = ad_signal
    follow_up.attempts += 1
    try:
        result = evaluate_with_bot(follow_up, page, ad_signal, staff_quiet_hours=cfg['staff_quiet_hours'])
    except BotUnavailable as exc:
        follow_up.error = f'bot: {exc}'
        if follow_up.attempts >= MAX_ATTEMPTS:
            return _finish(follow_up, FollowUp.STATUS_FAILED, 'bot_unavailable', 'Không gọi được bot')
        follow_up.save(update_fields=['attempts', 'error', 'ad_signal', 'updated_at'])
        return follow_up
    if result is None:
        return _finish(follow_up, FollowUp.STATUS_SKIPPED, 'bot_unknown_session')

    follow_up.bot_decision = result
    if result.get('decision') != 'send':
        return _finish(follow_up, FollowUp.STATUS_SKIPPED, result.get('reasonCode') or 'bot_skip',
                       result.get('reasonText') or '')
    group = result.get('group') or ''
    follow_up.group = group
    if not cfg['groups'].get(group, False):
        return _finish(follow_up, FollowUp.STATUS_SKIPPED, 'group_disabled')
    text = render_text(group, result.get('vars') or {}, cfg)
    if not text:
        return _finish(follow_up, FollowUp.STATUS_SKIPPED, 'render_failed')
    follow_up.original_text = text
    follow_up.message_text = text
    follow_up.reason_code = result.get('reasonCode') or group.lower()
    follow_up.reason_text = result.get('reasonText') or GROUP_LABELS.get(group, group)

    if follow_up.mode == FollowUp.MODE_LIVE and cfg['mode'] == 'live':
        return send_follow_up(follow_up, text, cfg=cfg)
    return _finish(follow_up, FollowUp.STATUS_PENDING_REVIEW)


def send_follow_up(follow_up, text, user=None, cfg=None):
    """Gửi tin nhắc. Dùng cho cả tự gửi và nhân viên bấm Gửi ở chế độ xem trước."""
    from core.messaging import deliver_agent_message
    from core.models import FollowUp

    now = timezone.now()
    text = re.sub(r'\s+', ' ', (text or '')).strip()[:MAX_TEXT_CHARS * 2]
    if not text:
        follow_up.error = 'empty_text'
        follow_up.save(update_fields=['error', 'updated_at'])
        return follow_up
    if cfg is None:
        page = page_for_conversation(follow_up.conversation)
        cfg = page_settings(page) if page else normalize_settings(None)
    if now > follow_up.hard_deadline:
        return _finish(follow_up, FollowUp.STATUS_EXPIRED, 'window_closed')
    last_in = latest_inbound(follow_up.session_id)
    if last_in is None or last_in.pk != follow_up.last_customer_message_id:
        return _finish(follow_up, FollowUp.STATUS_CANCELLED, 'customer_replied')

    ok, payload = deliver_agent_message(
        follow_up.conversation, text, user=user, source='followup',
        require_human_mode=False, duplicate_window_seconds=3600,
        messaging_type='UPDATE', safety_minutes=cfg['safety_minutes'],
        extra_raw={'followup_id': str(follow_up.pk), 'followup_group': follow_up.group},
    )
    was_edited = bool(follow_up.original_text) and text != follow_up.original_text
    if ok:
        return _finish(
            follow_up, FollowUp.STATUS_SENT, sent_message=payload['message'], sent_at=now,
            message_text=text, was_edited=was_edited, decided_by=user, error='',
        )
    code = payload.get('error_code')
    if code == 'messaging_window':
        return _finish(follow_up, FollowUp.STATUS_EXPIRED, 'window_closed', error=payload.get('error', ''))
    return _finish(follow_up, FollowUp.STATUS_FAILED, 'send_failed', 'Gửi lỗi',
                   error=str(payload.get('error') or code)[:500], message_text=text, decided_by=user)


def process_due(now=None, limit=50):
    """Bước B: xử lý các FollowUp đến hạn, khoá dòng để hai lượt cron không gửi trùng."""
    from core.models import FollowUp

    now = now or timezone.now()
    done = 0
    ids = list(
        FollowUp.objects.filter(status=FollowUp.STATUS_SCHEDULED, due_at__lte=now)
        .order_by('due_at').values_list('pk', flat=True)[:limit]
    )
    for pk in ids:
        with transaction.atomic():
            follow_up = (
                FollowUp.objects.select_for_update(skip_locked=True)
                .select_related('conversation', 'last_customer_message')
                .filter(pk=pk, status=FollowUp.STATUS_SCHEDULED).first()
            )
            if follow_up is None:
                continue
            try:
                process_follow_up(follow_up, now)
            except Exception as exc:  # một bản ghi lỗi không được chặn cả lượt
                logger.exception('Follow-up %s lỗi', pk)
                follow_up.attempts += 1
                follow_up.error = f'{type(exc).__name__}: {exc}'[:500]
                if follow_up.attempts >= MAX_ATTEMPTS:
                    follow_up.status = FollowUp.STATUS_FAILED
                follow_up.save()
            done += 1
    return done


def expire_pending_reviews(now=None):
    """Bản chờ duyệt quá hạn 24h → ``expired`` (nút Gửi không còn hợp lệ)."""
    from core.models import FollowUp

    now = now or timezone.now()
    return FollowUp.objects.filter(
        status=FollowUp.STATUS_PENDING_REVIEW, hard_deadline__lt=now,
    ).update(status=FollowUp.STATUS_EXPIRED, reason_code='window_closed',
             reason_text=PRECHECK_TEXTS['window_closed'], updated_at=now)


# ----------------------------------------------------------------- hooks

def cancel_for_session(session_id, reason):
    """Khách/nhân viên vừa nhắn → huỷ các lần nhắc đang chờ của phiên này."""
    from core.models import FollowUp

    return FollowUp.objects.filter(session_id=session_id, status__in=FollowUp.OPEN_STATUSES).update(
        status=FollowUp.STATUS_CANCELLED, reason_code=reason,
        reason_text=PRECHECK_TEXTS.get(reason, reason), updated_at=timezone.now(),
    )


def on_customer_message(session_id, ts=None):
    """Gọi sau khi lưu tin ``in``: huỷ nhắc đang chờ + ghi nhận khách trả lời tin nhắc."""
    from core.models import FollowUp

    try:
        cancel_for_session(session_id, 'customer_replied')
        ts = ts or timezone.now()
        last_sent = FollowUp.objects.filter(
            session_id=session_id, status=FollowUp.STATUS_SENT, customer_replied_at__isnull=True,
            sent_at__lte=ts,
        ).order_by('-sent_at').first()
        if last_sent:
            last_sent.customer_replied_at = ts
            last_sent.save(update_fields=['customer_replied_at', 'updated_at'])
    except Exception:
        logger.warning('Không cập nhật được follow-up cho %s', session_id, exc_info=True)


def set_opt_out(conversation, opt_out):
    metadata = dict(conversation.metadata or {})
    metadata[OPT_OUT_KEY] = bool(opt_out)
    conversation.metadata = metadata
    conversation.save(update_fields=['metadata'])
    if opt_out:
        cancel_for_session(conversation.session_id, 'opted_out')
    notify_bot_opt_out(conversation, opt_out)


def conversation_followup_state(conversation):
    """Tóm tắt cho khối "Nhắc lại" ở trang chi tiết hội thoại."""
    from core.models import FollowUp

    latest = FollowUp.objects.filter(session_id=conversation.session_id).order_by('-created_at').first()
    page = page_for_conversation(conversation) if conversation.channel == 'facebook' else None
    cfg = page_settings(page) if page else None
    return {
        'enabled': bool(cfg and cfg['enabled']),
        'opt_out': bool((conversation.metadata or {}).get(OPT_OUT_KEY)),
        'latest': latest,
    }
