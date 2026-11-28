"""
Đường gửi tin duy nhất từ phía nhân viên tới khách.

``api_send`` (nhân viên gõ tay) và ``draft_utils.approve_draft`` (duyệt câu AI)
phải đi qua đúng một hàm. Nếu tách thành hai nhánh, chỉ vài tháng là chúng lệch
nhau ở những chỗ khó thấy: cửa sổ 24 giờ của Facebook, chống gửi trùng, ghi KPI
lần đầu người thật trả lời, và phát WebSocket cho dashboard.

Module này cố ý không import ``core.views`` — views đã bị facebook_views và
zalo_views import nên chiều ngược lại sẽ tạo vòng import.
"""
import logging
from datetime import timedelta

from django.db import connection, transaction
from django.db.models import Q
from django.utils import timezone

from .integrations import send_message_by_channel
from .kpi import find_latest_open_lead_for_conversation, mark_first_human_followup
from .models import Message
from .realtime import sync_broadcast_message_to_websocket
from .utils import now_utc

logger = logging.getLogger(__name__)

# Facebook chỉ cho gửi tin nhắn thường trong 24 giờ kể từ tin cuối của khách.
FACEBOOK_MESSAGING_WINDOW_HOURS = 24


def conversation_scope_metadata(conversation):
    metadata = conversation.metadata if isinstance(conversation.metadata, dict) else {}
    if conversation.channel == 'facebook':
        page_id = str(metadata.get('page_id') or '').strip()
        if page_id:
            return {'channel': 'facebook', 'field': 'page_id', 'value': page_id}
    if conversation.channel == 'zalo':
        oa_id = str(metadata.get('oa_id') or '').strip()
        if oa_id:
            return {'channel': 'zalo', 'field': 'oa_id', 'value': oa_id}
    return {'channel': conversation.channel, 'field': '', 'value': ''}


def message_scope_filter_for_conversation(conversation):
    scope = conversation_scope_metadata(conversation)
    if scope['channel'] == 'facebook' and scope['value']:
        page_id = scope['value']
        scope_filter = (
            Q(raw__page_id=page_id)
            | Q(raw__recipient__id=page_id)
            | Q(raw__sender__id=page_id)
        )
        # ``raw.to.data`` chỉ có ở tin đồng bộ từ Graph API, và lookup
        # ``contains`` trên JSON chỉ chạy được với Postgres. Trên sqlite (dev,
        # CI) bỏ mệnh đề này thay vì để cả truy vấn nổ.
        if connection.features.supports_json_field_contains:
            scope_filter |= Q(raw__to__data__contains=[{'id': page_id}])
        return scope_filter
    if scope['channel'] == 'zalo' and scope['value']:
        oa_id = scope['value']
        return Q(raw__oa_id=oa_id) | Q(raw__recipient__id=oa_id) | Q(raw__sender__id=oa_id)
    return Q()


def message_missing_scope_marker_filter_for_conversation(conversation):
    scope = conversation_scope_metadata(conversation)
    if scope['channel'] == 'facebook' and scope['value']:
        return (
            Q(raw__page_id__isnull=True)
            & Q(raw__recipient__id__isnull=True)
            & Q(raw__sender__id__isnull=True)
            & Q(raw__to__data__isnull=True)
        )
    if scope['channel'] == 'zalo' and scope['value']:
        return (
            Q(raw__oa_id__isnull=True)
            & Q(raw__recipient__id__isnull=True)
            & Q(raw__sender__id__isnull=True)
        )
    return Q()


def facebook_messaging_window_error(conversation, safety_minutes=0):
    """
    Trả về mô tả lỗi nếu hội thoại Facebook đã ra ngoài cửa sổ 24 giờ.

    ``None`` nghĩa là gửi được.
    """
    if not conversation or getattr(conversation, 'channel', '') != 'facebook':
        return None

    latest_inbound = (
        Message.objects.filter(session_id=conversation.session_id, direction='in')
        .order_by('-ts')
        .first()
    )
    if not latest_inbound or not latest_inbound.ts:
        return None

    age = timezone.now() - latest_inbound.ts
    if age <= timedelta(hours=FACEBOOK_MESSAGING_WINDOW_HOURS) - timedelta(minutes=safety_minutes):
        return None

    last_customer_message_at = timezone.localtime(latest_inbound.ts).strftime('%d/%m/%Y %H:%M')
    hours_since = round(age.total_seconds() / 3600, 1)
    return {
        'error': (
            'Khách đã quá 24 giờ chưa nhắn lại, Facebook không cho gửi tin nhắn thường nữa. '
            f'Tin cuối của khách: {last_customer_message_at} ({hours_since} giờ trước).'
        ),
        'last_customer_message_at': latest_inbound.ts.isoformat(),
        'hours_since_last_customer_message': hours_since,
    }


def _recent_duplicate(conversation, text, window_seconds):
    """Tin cùng nội dung vừa gửi đi trong ``window_seconds`` giây, nếu có."""
    if window_seconds <= 0:
        return None
    queryset = Message.objects.filter(
        session_id=conversation.session_id,
        direction='out',
        text=text,
        ts__gte=timezone.now() - timedelta(seconds=window_seconds),
    )
    scope_filter = message_scope_filter_for_conversation(conversation)
    if scope_filter:
        queryset = queryset.filter(scope_filter)
    return queryset.first()


def deliver_agent_message(
    conversation,
    text,
    *,
    user=None,
    source='agent',
    extra_raw=None,
    duplicate_window_seconds=5,
    require_human_mode=True,
    messaging_type=None,
    safety_minutes=0,
):
    """
    Gửi một tin do người quyết định nội dung tới khách, rồi lưu và phát realtime.

    ``source`` đi vào ``Message.raw['source']`` để về sau phân biệt tin nhân
    viên gõ tay (``agent``) với tin AI đã được duyệt (``draft-approved``) —
    đây chính là dữ liệu để đo bot tự trả lời tốt tới đâu.

    Trả về ``(ok, payload)``. Khi lỗi, ``payload['error_code']`` là một trong
    ``invalid_mode``, ``messaging_window``, ``duplicate``, ``send_failed``.
    """
    text = (text or '').strip()
    if not text:
        return False, {'error': 'Nội dung tin nhắn trống.', 'error_code': 'empty_text'}

    if require_human_mode and conversation.mode != 'human':
        return False, {
            'error': 'Conversation is in bot mode. Please click takeover before sending.',
            'error_code': 'invalid_mode',
        }

    window_error = facebook_messaging_window_error(conversation, safety_minutes=safety_minutes)
    if window_error:
        return False, {
            'error': window_error['error'],
            'error_code': 'messaging_window',
            'details': window_error,
        }

    duplicate = _recent_duplicate(conversation, text, duplicate_window_seconds)
    if duplicate:
        return False, {
            'error': 'Duplicate message detected',
            'error_code': 'duplicate',
            'message_id': str(duplicate.id),
        }

    ts = now_utc()
    send_kwargs = {'conversation': conversation, 'user': user}
    if messaging_type:
        send_kwargs['messaging_type'] = messaging_type
    success, response_data = send_message_by_channel(
        conversation.channel,
        conversation.user_id,
        text,
        **send_kwargs,
    )

    if not success:
        return False, {
            'error': (response_data or {}).get('error', 'Failed to send message to channel'),
            'error_code': 'send_failed',
            'details': response_data,
        }

    raw = dict(response_data) if response_data else {}
    raw['source'] = source
    raw['agent_id'] = getattr(user, 'username', None) or 'current_agent'
    raw['sent_at'] = ts.isoformat()

    metadata = conversation.metadata if isinstance(conversation.metadata, dict) else {}
    if conversation.channel == 'facebook' and metadata.get('page_id'):
        raw['page_id'] = metadata.get('page_id')
        raw['page_name'] = metadata.get('page_name', '')
    elif conversation.channel == 'zalo' and metadata.get('oa_id'):
        raw['oa_id'] = metadata.get('oa_id')
        raw['oa_name'] = metadata.get('oa_name', '')

    # Giữ message_id của kênh để webhook echo sau đó nhận ra là tin của mình.
    if response_data and 'message_id' in response_data:
        raw['fb_message_id'] = response_data.get('message_id')
    elif response_data and isinstance(response_data.get('facebook_response'), dict):
        fb_response = response_data.get('facebook_response', {})
        if 'message_id' in fb_response:
            raw['fb_message_id'] = fb_response.get('message_id')

    if extra_raw:
        raw.update(extra_raw)

    with transaction.atomic():
        agent_msg = Message.objects.create(
            session_id=conversation.session_id,
            # Dùng 'out' chứ không phải 'agent' để khớp cách dashboard đang
            # hiển thị tin gửi đi, giống hệt luồng api_send trước đây.
            direction='out',
            type='text',
            text=text,
            raw=raw,
            ts=ts,
        )

        # Tin nhắc lại tự động KHÔNG phải nhân viên trả lời: không được đẩy
        # last_agent_reply_at hay mốc "nhân viên chạm lead lần đầu", nếu không KPI
        # phản hồi của nhân viên sẽ đẹp giả.
        is_followup = source == 'followup'
        conversation.last_message_at = ts
        update_fields = ['last_message_at']
        if not is_followup:
            conversation.last_agent_reply_at = ts
            update_fields.append('last_agent_reply_at')
        conversation.save(update_fields=update_fields)

        lead = None if is_followup else find_latest_open_lead_for_conversation(conversation)
        if lead:
            mark_first_human_followup(
                lead,
                source=source,
                actor_type='human',
                metadata={'message_id': str(agent_msg.id)},
            )

        message_data = {
            'id': str(agent_msg.id),
            'session_id': conversation.session_id,
            'direction': 'out',
            'type': 'text',
            'text': text,
            'raw': raw,
            'ts': ts.isoformat(),
            'created_at': agent_msg.created_at.isoformat(),
        }
        sync_broadcast_message_to_websocket(conversation.session_id, message_data)

    return True, {
        'message': agent_msg,
        'message_id': str(agent_msg.id),
        'timestamp': ts.isoformat(),
    }
