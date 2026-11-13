"""
Vòng đời bản nháp AI chờ duyệt.

Chế độ duyệt tin: AI vẫn sinh câu trả lời như thường, nhưng không gửi thẳng cho
khách — nó dừng lại ở đây thành ``MessageDraft`` để người đọc, sửa nếu cần, rồi
mới bấm gửi. Mục đích là tự đánh giá AI trả lời tốt tới đâu trước khi thả cho
chạy tự động.
"""
import logging
from datetime import timedelta

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from .bot_schedule import review_feature_enabled, schedule_forces_review
from .messaging import deliver_agent_message, facebook_messaging_window_error
from .models import Conversation, Message, MessageDraft
from .realtime import sync_broadcast_draft_event

logger = logging.getLogger(__name__)

# Nháp để quá lâu thì câu trả lời đã lạc ngữ cảnh; chặn gửi mù còn hơn gửi sai.
DEFAULT_DRAFT_EXPIRY_MINUTES = 30

STALE_CUSTOMER_REPLIED = 'Khách đã nhắn thêm sau khi AI soạn câu này.'
STALE_SUPERSEDED = 'Đã có bản nháp mới hơn cho hội thoại này.'
STALE_EXPIRED = 'Nháp quá hạn, ngữ cảnh có thể đã đổi.'


def draft_expiry_minutes():
    value = getattr(settings, 'DRAFT_REVIEW_EXPIRY_MINUTES', DEFAULT_DRAFT_EXPIRY_MINUTES)
    try:
        return max(1, int(value))
    except (TypeError, ValueError):
        return DEFAULT_DRAFT_EXPIRY_MINUTES


def _metadata_flag(metadata, keys):
    """Đọc cờ bật/tắt từ JSON metadata; ``None`` nghĩa là chưa cấu hình ở tầng này."""
    if not isinstance(metadata, dict):
        return None
    for key in keys:
        if key not in metadata:
            continue
        value = metadata.get(key)
        if isinstance(value, bool):
            return value
        if isinstance(value, (int, float)):
            return bool(value)
        if isinstance(value, str):
            normalized = value.strip().lower()
            if normalized in {'1', 'true', 'yes', 'on'}:
                return True
            if normalized in {'0', 'false', 'no', 'off'}:
                return False
    return None


def review_mode_configured(page=None, conversation=None, company=None):
    """
    Cờ duyệt tin do người dùng đặt, chưa tính lịch chạy bot theo giờ.

    Phân tầng đúng như công tắc bot: Page/OA đè lên workspace, workspace đè lên
    mặc định hệ thống. Mặc định tắt — bật chế độ duyệt phải là quyết định có ý
    thức vì nó đưa tốc độ trả lời khách phụ thuộc vào người trực.

    Giao diện cần hàm này để nút "Bật/Tắt duyệt tin" phản ánh đúng công tắc
    người dùng đã gạt, thay vì nhảy theo giờ trong ngày.

    Tính năng duyệt tin tắt (``DRAFT_REVIEW_ENABLED``) thì cờ cũ còn sót trong
    metadata cũng không có tác dụng.
    """
    if not review_feature_enabled():
        return False
    page_flag = _metadata_flag(
        getattr(page, 'metadata', None),
        ('facebook_review_mode', 'review_mode'),
    )
    if page_flag is not None:
        return page_flag

    resolved_company = (
        company
        or getattr(page, 'company', None)
        or getattr(conversation, 'company', None)
    )
    company_flag = _metadata_flag(
        getattr(resolved_company, 'metadata', None),
        ('facebook_review_mode', 'review_mode'),
    )
    if company_flag is not None:
        return company_flag

    return bool(getattr(settings, 'DRAFT_REVIEW_MODE_DEFAULT', False))


def review_mode_enabled(page=None, conversation=None, company=None, now=None):
    """
    Câu trả lời cho hội thoại này có phải qua bước duyệt trước khi gửi không.

    Ngoài khung giờ đã đặt thì luôn phải duyệt, bất kể cờ ở tầng nào: lịch chạy
    bot không tắt AI mà chỉ chặn đường gửi thẳng, nên tin ngoài giờ rơi vào hàng
    chờ duyệt thay vì biến mất.
    """
    if schedule_forces_review(page=page, conversation=conversation, company=company, now=now):
        return True
    return review_mode_configured(page=page, conversation=conversation, company=company)


def mark_open_drafts_stale(session_id, reason=STALE_CUSTOMER_REPLIED, exclude_id=None):
    """
    Đánh dấu các nháp đang chờ của một hội thoại là đã lạc ngữ cảnh.

    Gọi khi khách nhắn thêm: câu AI soạn cho tin trước đó có thể đã sai, nhưng
    vẫn giữ lại cho người đọc và tự quyết định thay vì xoá.
    """
    queryset = MessageDraft.objects.filter(
        session_id=session_id,
        status=MessageDraft.STATUS_PENDING,
    )
    if exclude_id:
        queryset = queryset.exclude(id=exclude_id)
    updated = queryset.update(
        status=MessageDraft.STATUS_STALE,
        stale_reason=reason,
        updated_at=timezone.now(),
    )
    if updated:
        logger.info('Marked %s draft(s) stale for session=%s', updated, session_id)
    return updated


def expire_overdue_drafts(company=None):
    """Chuyển nháp quá hạn sang ``expired``. Rẻ, gọi được ngay đầu mỗi lần liệt kê."""
    cutoff = timezone.now() - timedelta(minutes=draft_expiry_minutes())
    queryset = MessageDraft.objects.filter(
        status__in=MessageDraft.OPEN_STATUSES,
        created_at__lt=cutoff,
    )
    if company is not None:
        queryset = queryset.filter(company=company)
    return queryset.update(
        status=MessageDraft.STATUS_EXPIRED,
        stale_reason=STALE_EXPIRED,
        updated_at=timezone.now(),
    )


def create_draft(conversation, original_text, source_message=None, ai_meta=None):
    """
    Lưu câu AI vừa sinh thành nháp chờ duyệt và báo cho trang duyệt tin.

    Trả về ``MessageDraft`` hoặc ``None`` nếu nội dung rỗng.
    """
    original_text = (original_text or '').strip()
    if not original_text:
        return None

    source_text = ''
    if source_message is not None:
        source_text = (source_message.text or '')[:2000]

    draft = MessageDraft.objects.create(
        session_id=conversation.session_id,
        company_id=conversation.company_id,
        channel=conversation.channel,
        source_message=source_message,
        source_text=source_text,
        original_text=original_text,
        ai_meta=ai_meta or {},
    )

    # Chỉ giữ một nháp đang chờ cho mỗi hội thoại: nhân viên không phải đoán
    # câu nào mới nhất, và không thể lỡ tay gửi hai câu liền nhau.
    mark_open_drafts_stale(
        conversation.session_id,
        reason=STALE_SUPERSEDED,
        exclude_id=draft.id,
    )

    try:
        sync_broadcast_draft_event('draft_created', serialize_draft(draft, conversation=conversation))
    except Exception:
        logger.warning('Broadcast draft_created failed for session=%s', conversation.session_id)

    logger.info(
        'Draft created for review: session=%s draft=%s chars=%s',
        conversation.session_id,
        draft.id,
        len(original_text),
    )
    return draft


@transaction.atomic
def approve_draft(draft_id, user, text=None):
    """
    Duyệt một nháp rồi gửi cho khách.

    Khoá dòng nháp trong suốt giao dịch: hai nhân viên cùng mở trang mà bấm gửi
    một lúc thì người sau phải thấy nháp đã xử lý, chứ không gửi khách hai tin.

    Trả về ``(ok, payload)``; khi lỗi ``payload['error_code']`` cho biết vì sao.
    """
    try:
        draft = MessageDraft.objects.select_for_update().get(id=draft_id)
    except MessageDraft.DoesNotExist:
        return False, {'error': 'Không tìm thấy bản nháp.', 'error_code': 'not_found'}

    if draft.status not in MessageDraft.OPEN_STATUSES:
        return False, {
            'error': f'Bản nháp đã ở trạng thái "{draft.get_status_display()}", không gửi lại được.',
            'error_code': 'already_resolved',
            'draft': serialize_draft(draft),
        }

    conversation = Conversation.objects.filter(session_id=draft.session_id).first()
    if conversation is None:
        return False, {'error': 'Không tìm thấy hội thoại.', 'error_code': 'no_conversation'}

    final_text = (text if text is not None else draft.final_text) or ''
    final_text = final_text.strip()
    if not final_text:
        return False, {'error': 'Nội dung gửi đi đang trống.', 'error_code': 'empty_text'}
    if len(final_text) > 4000:
        return False, {'error': 'Nội dung quá dài (tối đa 4000 ký tự).', 'error_code': 'too_long'}

    ok, result = deliver_agent_message(
        conversation,
        final_text,
        user=user,
        source='draft-approved',
        extra_raw={
            'draft_id': str(draft.id),
            'draft_was_edited': final_text != (draft.original_text or '').strip(),
        },
        # Chế độ duyệt chạy khi hội thoại không ở mode bot; nhưng nếu workspace
        # để hội thoại ở 'bot' mà vẫn bật duyệt tin thì việc người bấm gửi đã là
        # hành động tiếp quản rõ ràng, không bắt bấm takeover thêm một lần nữa.
        require_human_mode=False,
    )

    if not ok:
        draft.status = MessageDraft.STATUS_FAILED
        draft.error = result.get('error', '')
        draft.edited_text = final_text if final_text != draft.original_text else draft.edited_text
        draft.reviewed_by = user if getattr(user, 'is_authenticated', False) else None
        draft.reviewed_at = timezone.now()
        draft.save(update_fields=['status', 'error', 'edited_text', 'reviewed_by', 'reviewed_at', 'updated_at'])
        result['draft'] = serialize_draft(draft, conversation=conversation)
        return False, result

    was_edited = final_text != (draft.original_text or '').strip()
    draft.edited_text = final_text if was_edited else ''
    draft.status = MessageDraft.STATUS_EDITED if was_edited else MessageDraft.STATUS_APPROVED
    draft.reviewed_by = user if getattr(user, 'is_authenticated', False) else None
    draft.reviewed_at = timezone.now()
    draft.sent_message = result['message']
    draft.error = ''
    draft.save(update_fields=[
        'edited_text', 'status', 'reviewed_by', 'reviewed_at', 'sent_message', 'error', 'updated_at',
    ])

    payload = serialize_draft(draft, conversation=conversation)
    transaction.on_commit(lambda: sync_broadcast_draft_event('draft_resolved', payload))

    return True, {
        'draft': payload,
        'message_id': result['message_id'],
        'timestamp': result['timestamp'],
    }


@transaction.atomic
def reject_draft(draft_id, user, note=''):
    """Bỏ qua một nháp — nhân viên sẽ tự trả lời hoặc không trả lời."""
    try:
        draft = MessageDraft.objects.select_for_update().get(id=draft_id)
    except MessageDraft.DoesNotExist:
        return False, {'error': 'Không tìm thấy bản nháp.', 'error_code': 'not_found'}

    if draft.status not in MessageDraft.OPEN_STATUSES:
        return False, {
            'error': f'Bản nháp đã ở trạng thái "{draft.get_status_display()}".',
            'error_code': 'already_resolved',
            'draft': serialize_draft(draft),
        }

    draft.status = MessageDraft.STATUS_REJECTED
    draft.stale_reason = (note or '')[:255]
    draft.reviewed_by = user if getattr(user, 'is_authenticated', False) else None
    draft.reviewed_at = timezone.now()
    draft.save(update_fields=['status', 'stale_reason', 'reviewed_by', 'reviewed_at', 'updated_at'])

    payload = serialize_draft(draft)
    transaction.on_commit(lambda: sync_broadcast_draft_event('draft_resolved', payload))
    return True, {'draft': payload}


def conversation_display_name(conversation):
    metadata = conversation.metadata if isinstance(conversation.metadata, dict) else {}
    return (
        metadata.get('user_name')
        or metadata.get('customer_name')
        or (f'User {conversation.user_id[:8]}' if conversation.user_id else conversation.session_id)
    )


def serialize_draft(draft, conversation=None):
    """Dạng JSON dùng chung cho API danh sách và cho sự kiện WebSocket."""
    if conversation is None:
        conversation = Conversation.objects.filter(session_id=draft.session_id).first()

    metadata = {}
    if conversation is not None and isinstance(conversation.metadata, dict):
        metadata = conversation.metadata

    ai_meta = draft.ai_meta if isinstance(draft.ai_meta, dict) else {}
    waited_seconds = int((timezone.now() - draft.created_at).total_seconds())

    window_error = None
    if conversation is not None and draft.is_open:
        window = facebook_messaging_window_error(conversation)
        if window:
            window_error = window['error']

    return {
        'id': str(draft.id),
        'session_id': draft.session_id,
        'channel': draft.channel,
        'status': draft.status,
        'status_label': draft.get_status_display(),
        'is_open': draft.is_open,
        'stale_reason': draft.stale_reason,
        'customer_name': conversation_display_name(conversation) if conversation else draft.session_id,
        'page_name': metadata.get('page_name') or metadata.get('oa_name') or '',
        'source_text': draft.source_text,
        'original_text': draft.original_text,
        'edited_text': draft.edited_text,
        'final_text': draft.final_text,
        'was_edited': draft.was_edited,
        'intent': ai_meta.get('intent') or '',
        'stop_bot': bool(ai_meta.get('stop_bot')),
        'error': draft.error,
        'window_error': window_error,
        'created_at': draft.created_at.isoformat(),
        'waited_seconds': waited_seconds,
        'reviewed_by': getattr(draft.reviewed_by, 'username', '') or '',
        'reviewed_at': draft.reviewed_at.isoformat() if draft.reviewed_at else None,
        'conversation_url': f'/c/{draft.session_id}',
    }


def recent_messages_for_draft(draft, limit=12):
    """Vài tin gần nhất của hội thoại, đủ để người duyệt nắm ngữ cảnh."""
    messages = (
        Message.objects.filter(session_id=draft.session_id)
        .order_by('-ts')[:limit]
    )
    return [
        {
            'id': str(m.id),
            'direction': m.direction,
            'text': m.text or '',
            'type': m.type,
            'ts': m.ts.isoformat() if m.ts else None,
        }
        for m in reversed(list(messages))
    ]
