"""
Engine tự động hoá hội thoại: *khi* (trigger) → *nếu* (conditions) → *làm* (actions).

Thiết kế xoay quanh ba nguyên tắc:

1. **Không bao giờ làm hỏng luồng tin nhắn.** ``run_automations()`` nuốt mọi lỗi
   và ghi lại vào ``AutomationRun``; một luật cấu hình sai chỉ làm luật đó thất
   bại chứ không chặn việc lưu tin nhắn hay trả lời khách.
2. **Điều kiện đọc từ một context phẳng.** ``build_context()`` dựng sẵn tất cả
   trường có thể so sánh, nên thêm điều kiện mới = thêm một khoá vào dict, UI tự
   hiển thị theo ``CONDITION_FIELDS`` mà không phải sửa engine.
3. **Mọi hành động đều tenant-safe.** Luật chỉ chạy trên hội thoại thuộc đúng
   công ty sở hữu luật (kiểm tra trong ``run_automations``).
"""
from __future__ import annotations

import logging
import re

from django.conf import settings
from django.db.models import F
from django.utils import timezone

from core.network_security import validate_outbound_url

logger = logging.getLogger(__name__)

# --- Mô tả cho UI: form builder đọc trực tiếp các bảng này -------------------

CONDITION_FIELDS = [
    {'key': 'message_text', 'label': 'Nội dung tin nhắn', 'type': 'text'},
    {'key': 'channel', 'label': 'Kênh', 'type': 'choice',
     'choices': [['facebook', 'Facebook'], ['zalo', 'Zalo'], ['web', 'Website']]},
    {'key': 'intent', 'label': 'Ý định nhận diện được', 'type': 'text'},
    {'key': 'confidence', 'label': 'Độ tự tin', 'type': 'number'},
    {'key': 'conversation_mode', 'label': 'Chế độ hội thoại', 'type': 'choice',
     'choices': [['bot', 'Bot'], ['human', 'Người thật']]},
    {'key': 'inbound_count', 'label': 'Số tin khách đã gửi', 'type': 'number'},
    {'key': 'customer_phone', 'label': 'Số điện thoại khách', 'type': 'text'},
    {'key': 'customer_name', 'label': 'Tên khách', 'type': 'text'},
    {'key': 'tags', 'label': 'Nhãn đang gắn', 'type': 'list'},
    {'key': 'assignee', 'label': 'Người phụ trách', 'type': 'text'},
]

OPERATORS = [
    {'key': 'contains', 'label': 'chứa', 'needs_value': True},
    {'key': 'not_contains', 'label': 'không chứa', 'needs_value': True},
    {'key': 'equals', 'label': 'bằng', 'needs_value': True},
    {'key': 'not_equals', 'label': 'khác', 'needs_value': True},
    {'key': 'any_of', 'label': 'thuộc danh sách', 'needs_value': True,
     'hint': 'Ngăn cách bằng dấu phẩy'},
    {'key': 'regex', 'label': 'khớp biểu thức', 'needs_value': True},
    {'key': 'gt', 'label': 'lớn hơn', 'needs_value': True},
    {'key': 'lt', 'label': 'nhỏ hơn', 'needs_value': True},
    {'key': 'is_empty', 'label': 'đang trống', 'needs_value': False},
    {'key': 'not_empty', 'label': 'có giá trị', 'needs_value': False},
]

ACTION_SPECS = [
    {'key': 'add_label', 'label': 'Gắn nhãn',
     'fields': [{'key': 'label', 'label': 'Tên nhãn', 'type': 'label'}]},
    {'key': 'handoff_human', 'label': 'Chuyển nhân viên',
     'fields': [{'key': 'reason', 'label': 'Lý do ghi nhận', 'type': 'text'}]},
    {'key': 'set_mode', 'label': 'Đổi chế độ trả lời',
     'fields': [{'key': 'mode', 'label': 'Chế độ', 'type': 'choice',
                 'choices': [['bot', 'Bot'], ['human', 'Người thật']]}]},
    {'key': 'assign_agent', 'label': 'Phân công phụ trách',
     'fields': [{'key': 'assignee', 'label': 'Tên/tài khoản nhân viên', 'type': 'text'}]},
    {'key': 'send_reply', 'label': 'Gửi câu trả lời mẫu',
     'fields': [{'key': 'text', 'label': 'Nội dung', 'type': 'textarea'}]},
    {'key': 'notify_webhook', 'label': 'Gọi webhook',
     'fields': [{'key': 'url', 'label': 'URL nhận thông báo', 'type': 'url'}]},
]

ACTION_KEYS = {spec['key'] for spec in ACTION_SPECS}
CONDITION_KEYS = {field['key'] for field in CONDITION_FIELDS}
OPERATOR_KEYS = {op['key'] for op in OPERATORS}


def ui_schema():
    """Toàn bộ mô tả để template/JS dựng form mà không hardcode lại."""
    return {'fields': CONDITION_FIELDS, 'operators': OPERATORS, 'actions': ACTION_SPECS}


# --- Chuẩn hoá dữ liệu người dùng nhập --------------------------------------

def normalize_conditions(raw):
    """Bỏ điều kiện không hợp lệ thay vì để engine vấp lúc chạy thật."""
    cleaned = []
    for item in raw if isinstance(raw, list) else []:
        if not isinstance(item, dict):
            continue
        field = str(item.get('field') or '').strip()
        op = str(item.get('op') or '').strip()
        if field not in CONDITION_KEYS or op not in OPERATOR_KEYS:
            continue
        cleaned.append({'field': field, 'op': op, 'value': str(item.get('value') or '').strip()[:500]})
    return cleaned


def normalize_actions(raw):
    cleaned = []
    for item in raw if isinstance(raw, list) else []:
        if not isinstance(item, dict):
            continue
        action_type = str(item.get('type') or '').strip()
        if action_type not in ACTION_KEYS:
            continue
        spec = next(s for s in ACTION_SPECS if s['key'] == action_type)
        action = {'type': action_type}
        for field in spec['fields']:
            action[field['key']] = str(item.get(field['key']) or '').strip()[:2000]
        cleaned.append(action)
    return cleaned


def describe_rule(rule):
    """Câu mô tả tiếng Việt cho danh sách luật — dễ đọc hơn JSON thô."""
    labels = {field['key']: field['label'] for field in CONDITION_FIELDS}
    ops = {op['key']: op['label'] for op in OPERATORS}
    actions = {spec['key']: spec['label'] for spec in ACTION_SPECS}

    if rule.conditions:
        conds = ' và '.join(
            f"{labels.get(c['field'], c['field'])} {ops.get(c['op'], c['op'])}"
            + (f" “{c['value']}”" if c.get('value') else '')
            for c in rule.conditions
        )
    else:
        conds = 'mọi trường hợp'
    acts = ', '.join(actions.get(a.get('type'), a.get('type', '')) for a in rule.actions) or 'chưa có hành động'
    return f'Nếu {conds} → {acts}'


# --- Context và so khớp -----------------------------------------------------

def build_context(conversation, message=None, extra=None):
    """Gom mọi thứ điều kiện có thể hỏi tới thành một dict phẳng."""
    from core.models import Message

    metadata = conversation.metadata if isinstance(conversation.metadata, dict) else {}
    extra = extra if isinstance(extra, dict) else {}

    text = ''
    if message is not None:
        text = message.text or ''
    elif extra.get('message_text'):
        text = str(extra['message_text'])

    context = {
        'message_text': text,
        'channel': conversation.channel or '',
        'conversation_mode': conversation.mode or '',
        'tags': list(conversation.tags or []),
        'assignee': conversation.assignee or '',
        'customer_phone': str(metadata.get('so_dien_thoai') or metadata.get('phone') or ''),
        'customer_name': str(metadata.get('ten_khach_hang') or metadata.get('name') or ''),
        'intent': str(extra.get('intent') or ''),
        'confidence': extra.get('confidence'),
        'inbound_count': Message.objects.filter(
            session_id=conversation.session_id, direction='in'
        ).count(),
    }
    return context


def _as_number(value):
    try:
        return float(str(value).strip())
    except (TypeError, ValueError):
        return None


def _haystack(value):
    if isinstance(value, (list, tuple, set)):
        return ' '.join(str(item) for item in value).lower()
    return str(value if value is not None else '').lower()


def evaluate_condition(condition, context):
    field = condition.get('field')
    op = condition.get('op')
    expected = str(condition.get('value') or '').strip()
    actual = context.get(field)

    if op == 'is_empty':
        return not actual and actual != 0
    if op == 'not_empty':
        return bool(actual) or actual == 0

    if op in {'gt', 'lt'}:
        left, right = _as_number(actual), _as_number(expected)
        if left is None or right is None:
            return False
        return left > right if op == 'gt' else left < right

    haystack = _haystack(actual)
    needle = expected.lower()

    if op == 'contains':
        return needle in haystack
    if op == 'not_contains':
        return needle not in haystack
    if op == 'equals':
        return haystack.strip() == needle
    if op == 'not_equals':
        return haystack.strip() != needle
    if op == 'any_of':
        options = [part.strip().lower() for part in expected.split(',') if part.strip()]
        # "thuộc danh sách" phải đúng cho cả trường một giá trị (kênh) lẫn
        # trường danh sách (nhãn) — nên so cả bằng-nhau lẫn có-chứa.
        if isinstance(actual, (list, tuple, set)):
            values = {str(item).strip().lower() for item in actual}
            return any(option in values for option in options)
        return haystack.strip() in options
    if op == 'regex':
        try:
            return bool(re.search(expected, str(actual or ''), flags=re.IGNORECASE))
        except re.error:
            return False
    return False


def rule_matches(rule, context):
    return all(evaluate_condition(condition, context) for condition in rule.conditions or [])


# --- Hành động --------------------------------------------------------------

def _action_add_label(action, conversation, context):
    label = (action.get('label') or '').strip()
    if not label:
        return False, 'Thiếu tên nhãn'
    tags = list(conversation.tags or [])
    if label in tags:
        return True, f'Đã có nhãn “{label}”'
    tags.append(label)
    conversation.tags = tags
    conversation.save(update_fields=['tags'])
    return True, f'Đã gắn nhãn “{label}”'


def _action_set_mode(action, conversation, context):
    mode = (action.get('mode') or '').strip()
    if mode not in {'bot', 'human'}:
        return False, 'Chế độ không hợp lệ'
    if conversation.mode == mode:
        return True, f'Đang ở chế độ {mode}'
    conversation.mode = mode
    conversation.save(update_fields=['mode'])
    return True, f'Đã chuyển sang chế độ {mode}'


def _action_handoff_human(action, conversation, context):
    from core.kpi import mark_conversation_escalated

    reason = (action.get('reason') or 'Automation chuyển tiếp').strip()
    if conversation.mode != 'human':
        conversation.mode = 'human'
        conversation.save(update_fields=['mode'])
    mark_conversation_escalated(
        conversation, reason=reason, source='automation', actor_type='system',
    )
    return True, f'Đã chuyển người thật ({reason})'


def _action_assign_agent(action, conversation, context):
    assignee = (action.get('assignee') or '').strip()
    if not assignee:
        return False, 'Thiếu tên người phụ trách'
    if conversation.assignee == assignee:
        return True, f'{assignee} đã phụ trách'
    conversation.assignee = assignee
    conversation.save(update_fields=['assignee'])
    return True, f'Đã phân công cho {assignee}'


def _action_send_reply(action, conversation, context):
    from core.integrations import send_message_by_channel
    from core.models import Message

    text = (action.get('text') or '').strip()
    if not text:
        return False, 'Nội dung trả lời trống'

    ok, response = send_message_by_channel(
        conversation.channel, conversation.user_id, text, conversation=conversation,
    )
    Message.objects.create(
        session_id=conversation.session_id,
        direction='out',
        type='text',
        text=text,
        raw={'source': 'automation', 'delivered': bool(ok), 'response': str(response)[:500]},
        ts=timezone.now(),
    )
    return bool(ok), 'Đã gửi trả lời mẫu' if ok else f'Gửi thất bại: {response}'


def _action_notify_webhook(action, conversation, context):
    import requests

    url = (action.get('url') or '').strip()
    ok_url, reason = validate_outbound_url(
        url,
        allowed_schemes=getattr(
            settings,
            'AUTOMATION_WEBHOOK_ALLOWED_SCHEMES',
            ('https',),
        ),
        allowed_hosts=getattr(settings, 'AUTOMATION_WEBHOOK_ALLOWED_HOSTS', []),
        allow_private_hosts=bool(
            getattr(settings, 'AUTOMATION_WEBHOOK_ALLOW_PRIVATE_HOSTS', False)
        ),
    )
    if not ok_url:
        logger.warning(
            'Blocked automation webhook rule_target=%s reason=%s',
            url,
            reason,
        )
        return False, f'Webhook bị chặn: {reason}'
    payload = {
        'session_id': conversation.session_id,
        'channel': conversation.channel,
        'mode': conversation.mode,
        'tags': list(conversation.tags or []),
        'context': {k: v for k, v in context.items() if k != 'message_text'},
        'message_text': context.get('message_text', ''),
    }
    response = requests.post(  # nosec B113 - timeout passed below
        url,
        json=payload,
        timeout=float(getattr(settings, 'AUTOMATION_WEBHOOK_TIMEOUT', 5)),
        allow_redirects=False,
    )
    return response.ok, f'Webhook trả về {response.status_code}'


ACTION_HANDLERS = {
    'add_label': _action_add_label,
    'set_mode': _action_set_mode,
    'handoff_human': _action_handoff_human,
    'assign_agent': _action_assign_agent,
    'send_reply': _action_send_reply,
    'notify_webhook': _action_notify_webhook,
}


def apply_actions(rule, conversation, context, dry_run=False):
    """Chạy tuần tự; một hành động lỗi không chặn hành động còn lại."""
    results = []
    for action in rule.actions or []:
        handler = ACTION_HANDLERS.get(action.get('type'))
        if handler is None:
            results.append({'type': action.get('type'), 'ok': False, 'detail': 'Hành động không được hỗ trợ'})
            continue
        if dry_run:
            results.append({'type': action['type'], 'ok': True, 'detail': 'Chỉ mô phỏng, chưa thực thi'})
            continue
        try:
            ok, detail = handler(action, conversation, context)
        except Exception as exc:  # noqa: BLE001 - lỗi một hành động không được làm hỏng hội thoại
            logger.warning('Automation action failed rule=%s type=%s: %s', rule.id, action.get('type'), exc)
            ok, detail = False, str(exc)[:300]
        results.append({'type': action['type'], 'ok': bool(ok), 'detail': detail})
    return results


# --- Điểm vào ---------------------------------------------------------------

def run_automations(trigger, conversation, message=None, extra=None):
    """
    Chạy mọi luật đang bật của trigger cho một hội thoại.

    Trả về danh sách ``AutomationRun`` đã ghi. Không ném lỗi ra ngoài: caller là
    đường đi của tin nhắn thật, không được phép chết vì cấu hình automation.
    """
    from core.models import AutomationRule, AutomationRun

    if conversation is None or conversation.company_id is None:
        return []

    try:
        rules = list(
            AutomationRule.objects.filter(
                company_id=conversation.company_id, trigger=trigger, is_active=True,
            ).order_by('priority', 'name')
        )
    except Exception:  # noqa: BLE001
        logger.exception('Không đọc được danh sách automation')
        return []

    if not rules:
        return []

    try:
        context = build_context(conversation, message=message, extra=extra)
    except Exception:  # noqa: BLE001
        logger.exception('Không dựng được context automation session=%s', conversation.session_id)
        return []

    runs = []
    for rule in rules:
        try:
            if not rule_matches(rule, context):
                continue
            results = apply_actions(rule, conversation, context)
            run = AutomationRun.objects.create(
                company_id=conversation.company_id,
                rule=rule,
                conversation=conversation,
                session_id=conversation.session_id,
                trigger=trigger,
                results=results,
            )
            AutomationRule.objects.filter(pk=rule.pk).update(
                run_count=F('run_count') + 1, last_run_at=timezone.now(),
            )
            runs.append(run)
            if rule.stop_after_match:
                break
        except Exception as exc:  # noqa: BLE001
            logger.warning('Automation rule %s lỗi: %s', rule.id, exc)
            try:
                AutomationRun.objects.create(
                    company_id=conversation.company_id, rule=rule, conversation=conversation,
                    session_id=conversation.session_id, trigger=trigger, matched=False,
                    error=str(exc)[:1000],
                )
            except Exception:  # noqa: BLE001
                pass
    return runs


def simulate(company, trigger, sample):
    """
    Thử luật trên một tình huống giả lập — người dùng xem luật nào khớp trước
    khi bật. Không đụng vào dữ liệu thật (``dry_run``).
    """
    from core.models import AutomationRule

    context = {
        'message_text': str(sample.get('message_text') or ''),
        'channel': str(sample.get('channel') or 'web'),
        'conversation_mode': str(sample.get('conversation_mode') or 'bot'),
        'tags': [t.strip() for t in str(sample.get('tags') or '').split(',') if t.strip()],
        'assignee': str(sample.get('assignee') or ''),
        'customer_phone': str(sample.get('customer_phone') or ''),
        'customer_name': str(sample.get('customer_name') or ''),
        'intent': str(sample.get('intent') or ''),
        'confidence': sample.get('confidence'),
        'inbound_count': sample.get('inbound_count') or 0,
    }

    outcome = []
    for rule in AutomationRule.objects.filter(company=company).order_by('priority', 'name'):
        matched = rule_matches(rule, context)
        outcome.append({
            'id': str(rule.id),
            'name': rule.name,
            'trigger': rule.trigger,
            'is_active': rule.is_active,
            'applies': matched and rule.is_active and rule.trigger == trigger,
            'matched': matched,
            'actions': apply_actions(rule, None, context, dry_run=True) if matched else [],
        })
        if matched and rule.is_active and rule.trigger == trigger and rule.stop_after_match:
            break
    return {'context': context, 'rules': outcome}
