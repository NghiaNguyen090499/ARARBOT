"""
Facebook Integration Views
Handles OAuth callbacks and webhook endpoints
"""
import json
import hmac
import hashlib
import base64
import requests
import logging
from core.company_scope import bind_conversation_company
import traceback
import time
from uuid import UUID
from datetime import datetime, timedelta
from urllib.parse import urlparse
from django.http import JsonResponse, HttpResponse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_http_methods
from django.contrib.auth.decorators import login_required
from django.shortcuts import render, redirect
from django.contrib import messages
from django.urls import reverse
from django.utils import timezone
from django.utils.dateparse import parse_datetime
from django.conf import settings
from django.db import transaction
from django.db.models import Q

from core.facebook_models import FacebookPage
from core.facebook_oauth import FacebookOAuthClient, create_or_update_page_from_oauth, facebook_graph_url
from core.flowise_utils import format_flowise_message, strip_markdown
from core.flowise_intent_utils import attach_flowise_bot_reply
from core.flowise_log_utils import save_flowise_log
from core.external_integrations import get_company_flowise_config
from core.draft_utils import (
    create_draft,
    mark_open_drafts_stale,
    review_mode_configured,
    review_mode_enabled,
)
from core.bot_schedule import (
    DAY_KEYS as SCHEDULE_DAY_KEYS,
    IGNORE_WORKSPACE_KEY as SCHEDULE_IGNORE_WORKSPACE_KEY,
    METADATA_KEY as SCHEDULE_METADATA_KEY,
    day_timeline,
    is_night_shift,
    night_shift_schedule,
    normalize_schedule,
    APPLIED_KEY as SCHEDULE_APPLIED_KEY,
    _format_moment as _format_schedule_moment,
    is_within_schedule,
    next_switch_change,
    resolve_bot_schedule,
    review_feature_enabled,
    schedule_forces_review,
    schedule_status,
)
from core.image_extraction import extract_image_context_from_attachments
from core.kpi import bot_reply_asks_for_phone, mark_conversation_escalated
from core.models import Conversation, Message
from core.network_security import build_flowise_prediction_url, validate_outbound_url
from core.connection_permissions import scoped_facebook_pages
from core.views import sync_broadcast_message_to_websocket, sync_broadcast_new_conversation_to_dashboard
from core.utils import normalize_message_text_for_dedupe, parse_timestamp_ms, should_ask_for_phone

logger = logging.getLogger(__name__)

# Temporary switch for testing: bypass template handoff replies
# and force chatbot responses to come from Flowise API.
FACEBOOK_BYPASS_TEMPLATE_MODE = getattr(settings, 'FACEBOOK_BYPASS_TEMPLATE_MODE', False)


def _metadata_bot_enabled(metadata):
    """Đọc cờ bot tùy chọn; ``None`` nghĩa là chưa cấu hình ở scope này."""
    if not isinstance(metadata, dict):
        return None
    for key in ('facebook_bot_enabled', 'bot_enabled'):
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


def _facebook_bot_enabled(page=None, conversation=None, company=None):
    """
    Công tắc bot theo tầng: toàn hệ thống -> Facebook Page -> workspace.

    Tắt bot không làm ``FacebookPage.is_active=False`` và không xóa token, nên
    webhook, đồng bộ hội thoại và gửi tin thủ công vẫn hoạt động bình thường.
    """
    if not bool(getattr(settings, 'FACEBOOK_BOT_ENABLED', True)):
        return False

    page_flag = _metadata_bot_enabled(getattr(page, 'metadata', None))
    if page_flag is not None:
        return page_flag

    resolved_company = (
        company
        or getattr(page, 'company', None)
        or getattr(conversation, 'company', None)
    )
    company_flag = _metadata_bot_enabled(getattr(resolved_company, 'metadata', None))
    if company_flag is not None:
        return company_flag
    return True


def apply_bot_schedule_to_switch(page, now=None, force=False, user=None):
    """
    Lịch giờ là hẹn giờ gạt công tắc bot: vào ca thì bật, hết ca thì tắt.

    Chỉ gạt khi lịch vừa đổi trạng thái so với lần áp gần nhất
    (``SCHEDULE_APPLIED_KEY``), tức là đúng lúc qua mốc giờ. Người trực bấm tay ở
    giữa ca thì được giữ nguyên tới mốc kế tiếp.

    - ``force``: áp ngay trạng thái hiện tại của lịch (vừa chọn chế độ / lưu lịch).
    - Lần đầu thấy một lịch chưa từng áp (lịch có từ trước bản này): chỉ ghi
      nhận, không gạt, để không tắt ngang con bot người trực vừa bật.

    Gọi từ webhook, trang quản lý Page và cron ``apply_bot_schedules`` mỗi phút.
    Trả ``True`` nếu công tắc vừa bị gạt sang trạng thái khác.
    """
    if review_feature_enabled():
        # Chế độ cũ: lịch hạ xuống duyệt tin theo từng tin, không gạt công tắc.
        return False
    schedule = resolve_bot_schedule(page=page)
    if not schedule or not schedule.get('enabled'):
        return False
    within = is_within_schedule(schedule, now)

    def applied_state(metadata):
        applied = metadata.get(SCHEDULE_APPLIED_KEY) if isinstance(metadata, dict) else None
        return applied.get('within') if isinstance(applied, dict) else None

    if not force and applied_state(page.metadata) == within:
        return False

    with transaction.atomic():
        locked = FacebookPage.objects.select_for_update().get(pk=page.pk)
        metadata = locked.metadata if isinstance(locked.metadata, dict) else {}
        previous = applied_state(metadata)
        if not force and previous == within:
            # Request khác vừa áp xong.
            page.metadata = metadata
            return False
        flip = force or previous is not None
        changed = flip and _facebook_bot_enabled(page=locked) != within
        metadata[SCHEDULE_APPLIED_KEY] = {'within': within, 'at': timezone.now().isoformat()}
        if flip:
            metadata['facebook_bot_enabled'] = within
            metadata['facebook_bot_updated_at'] = timezone.now().isoformat()
            metadata['facebook_bot_updated_by'] = getattr(user, 'pk', None)
        locked.metadata = metadata
        locked.save(update_fields=['metadata', 'updated_at'])
    page.metadata = metadata

    if changed:
        conversations_updated = _resync_page_conversations_to_switches(page)
        logger.info(
            'Bot schedule turned Facebook bot %s: page_id=%s conversations=%s',
            'on' if within else 'off', page.page_id, conversations_updated,
        )
        if not force:
            try:
                from core.admin_models import log_action

                log_action(
                    user=None,
                    action='connection_update',
                    description=(
                        f'Lịch giờ tự {"bật" if within else "tắt"} bot Facebook Page: '
                        f'{page.page_name or page.page_id}'
                    ),
                    company=page.company,
                    target_type='FacebookPage',
                    target_id=page.pk,
                    bot_enabled=within,
                    source='schedule',
                    conversations_updated=conversations_updated,
                )
            except Exception:
                logger.exception('Failed to audit scheduled bot switch page_id=%s', page.page_id)
    return changed


def _default_facebook_conversation_mode(page=None, company=None):
    return 'bot' if _facebook_bot_enabled(page=page, company=company) else 'human'


# Hội thoại bị hệ thống (công tắc bot hoặc lịch chạy theo giờ) hạ xuống chế độ
# người trực mang cờ này, để tới giờ mở cửa còn biết đường tự trả nó về bot.
# Người thật tiếp quản thì không mang cờ, nên không bao giờ bị kéo ngược lại.
BOT_AUTO_PAUSE_KEY = 'bot_auto_paused'


def _bot_auto_paused(conversation):
    metadata = getattr(conversation, 'metadata', None)
    return bool(isinstance(metadata, dict) and metadata.get(BOT_AUTO_PAUSE_KEY))


def _mark_bot_auto_paused(conversation, reason):
    metadata = conversation.metadata if isinstance(getattr(conversation, 'metadata', None), dict) else {}
    metadata[BOT_AUTO_PAUSE_KEY] = True
    metadata['bot_auto_paused_reason'] = reason
    metadata['bot_auto_paused_at'] = timezone.now().isoformat()
    conversation.metadata = metadata


def _clear_bot_auto_pause(conversation):
    metadata = conversation.metadata if isinstance(getattr(conversation, 'metadata', None), dict) else {}
    if not metadata.get(BOT_AUTO_PAUSE_KEY):
        return
    metadata[BOT_AUTO_PAUSE_KEY] = False
    metadata['bot_auto_resumed_at'] = timezone.now().isoformat()
    conversation.metadata = metadata


def _sync_conversation_mode_to_bot_switch(conversation, bot_enabled, page=None):
    """
    Kéo chế độ hội thoại theo công tắc bot đang có hiệu lực, cả hai chiều.

    Backward-compatible: hội thoại từng bị Flowise tự đẩy sang ``human``
    (``assignee='flowise'``) vẫn được đưa về bot như trước.

    Lịch chạy bot đóng rồi mở lại mỗi ngày, nên hội thoại phải tự quay về chế độ
    bot khi tới giờ — nếu không, một đêm ngoài giờ là đủ khoá nó ở chế độ người
    trực vĩnh viễn. Chỉ tự mở lại những hội thoại do chính hệ thống hạ xuống và
    chưa ai nhận; người thật đã tiếp quản (``assignee`` có giá trị) thì giữ
    nguyên, vì họ đang nói chuyện dở với khách.

    Trả về ``True`` nếu chế độ vừa đổi.
    """
    session_id = getattr(conversation, 'session_id', '-')

    if bot_enabled and conversation.mode == 'human' and (
        conversation.assignee == 'flowise'
        or (_bot_auto_paused(conversation) and not conversation.assignee)
    ):
        conversation.mode = 'bot'
        conversation.assignee = None
        _clear_bot_auto_pause(conversation)
        logger.info('Restored conversation to bot mode: %s', session_id)
        return True

    if not bot_enabled and conversation.mode == 'bot':
        conversation.mode = 'human'
        if conversation.assignee == 'flowise':
            conversation.assignee = None
        _mark_bot_auto_paused(
            conversation,
            'schedule' if schedule_forces_review(page=page, conversation=conversation) else 'switch',
        )
        logger.info(
            'Facebook bot disabled for now; keeping conversation in human mode: %s',
            session_id,
        )
        return True

    return False


def _facebook_agent_connection_config(page):
    """Resolve the same scoped agent connection used by Flowise prediction."""
    page_config = page.get_flowise_config() if page and hasattr(page, 'get_flowise_config') else {}
    company_config = get_company_flowise_config(getattr(page, 'company', None)) if page else {}

    api_base = (
        page_config.get('api_base')
        or company_config.get('api_base')
        or getattr(settings, 'FLOWISE_API_BASE', '')
    )
    api_token = (
        page_config.get('api_token')
        or company_config.get('api_token')
        or getattr(settings, 'FLOWISE_API_TOKEN', '')
    )
    allowed_hosts = page_config.get('allowed_hosts')
    if allowed_hosts is None:
        allowed_hosts = company_config.get('allowed_hosts')
    if allowed_hosts is None:
        allowed_hosts = getattr(settings, 'FLOWISE_ALLOWED_HOSTS', [])

    allow_private_hosts = page_config.get('allow_private_hosts')
    if allow_private_hosts is None:
        allow_private_hosts = company_config.get('allow_private_hosts')
    if allow_private_hosts is None:
        allow_private_hosts = getattr(settings, 'FLOWISE_ALLOW_PRIVATE_HOSTS', False)

    request_timeout = page_config.get('request_timeout')
    if request_timeout is None:
        request_timeout = company_config.get('request_timeout')
    if request_timeout is None:
        request_timeout = getattr(settings, 'FLOWISE_REQUEST_TIMEOUT', None)

    return {
        'api_base': api_base,
        'api_token': api_token,
        'allowed_hosts': allowed_hosts,
        'allow_private_hosts': allow_private_hosts,
        'request_timeout': request_timeout,
    }


def _build_facebook_ingest_url(api_base):
    """Map .../api/v1/prediction to the sibling ingest-only endpoint."""
    parsed = urlparse(str(api_base or '').strip())
    path = parsed.path.rstrip('/')
    if path.endswith('/prediction'):
        path = f"{path[:-len('/prediction')]}/ingest/facebook"
    else:
        path = f"{path}/ingest/facebook"
    return parsed._replace(path=path, params='', query='', fragment='').geturl()


def _sync_facebook_incoming_to_agent(
    *,
    page,
    conversation,
    incoming_message,
    facebook_message_id,
    customer_context=None,
):
    """Persist an inbound Facebook message in IRC without asking the bot to reply."""
    if not facebook_message_id:
        logger.warning(
            "Skipping IRC ingest because Facebook mid is missing: session=%s",
            getattr(conversation, 'session_id', '-'),
        )
        return False

    config = _facebook_agent_connection_config(page)
    if not config['api_base'] or not config['api_token']:
        logger.error("Missing IRC ingest configuration: Flowise API base/token")
        return False

    url = _build_facebook_ingest_url(config['api_base'])
    scheme = urlparse(url).scheme.lower()
    allowed_schemes = ("https", "http") if settings.DEBUG or scheme == "http" else ("https",)
    ok_url, reason = validate_outbound_url(
        url,
        allowed_schemes=allowed_schemes,
        allowed_hosts=config['allowed_hosts'],
        allow_private_hosts=config['allow_private_hosts'],
    )
    if not ok_url:
        logger.error("Blocked IRC ingest URL %s: %s", url, reason)
        return False

    customer_context = (
        customer_context
        if customer_context is not None
        else get_customer_context(conversation)
    )
    payload = {
        'sessionId': conversation.session_id,
        'messageId': facebook_message_id,
        'text': incoming_message.text,
        'timestamp': incoming_message.ts.isoformat() if incoming_message.ts else None,
        'customerName': customer_context.get('name') or None,
        'customerPhone': customer_context.get('phone') or None,
    }
    timeout = config['request_timeout']
    try:
        timeout = min(float(timeout), 10.0) if timeout is not None else 5.0
    except (TypeError, ValueError):
        timeout = 5.0

    try:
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
            result = response.json()
            logger.info(
                "IRC Facebook ingest complete: session=%s mid=%s status=%s",
                conversation.session_id,
                facebook_message_id,
                result.get('status', 'ok') if isinstance(result, dict) else 'ok',
            )
            return True
        logger.error(
            "IRC Facebook ingest failed: status=%s session=%s mid=%s",
            response.status_code,
            conversation.session_id,
            facebook_message_id,
        )
    except Exception as exc:
        logger.error(
            "IRC Facebook ingest request failed: session=%s mid=%s error=%s",
            conversation.session_id,
            facebook_message_id,
            exc,
        )
    return False


def _base64_url_decode(value):
    value = value.encode('utf-8') if isinstance(value, str) else value
    padding = b'=' * (-len(value) % 4)
    return base64.urlsafe_b64decode(value + padding)


def _get_facebook_app_secrets():
    secrets = []
    settings_secret = getattr(settings, 'FACEBOOK_APP_SECRET', '').strip()
    if settings_secret:
        secrets.append(settings_secret)

    try:
        page_secrets = (
            FacebookPage.objects.exclude(app_secret='')
            .values_list('app_secret', flat=True)
            .distinct()
        )
        secrets.extend(str(secret).strip() for secret in page_secrets if str(secret).strip())
    except Exception as exc:
        logger.warning("Unable to load Facebook app secrets from DB: %s", exc)

    return list(dict.fromkeys(secrets))


def _parse_facebook_signed_request(signed_request):
    if not signed_request or '.' not in signed_request:
        raise ValueError('Missing or invalid signed_request')

    encoded_sig, payload = signed_request.split('.', 1)
    decoded_payload = json.loads(_base64_url_decode(payload).decode('utf-8'))

    algorithm = str(decoded_payload.get('algorithm', '')).upper()
    if algorithm != 'HMAC-SHA256':
        raise ValueError(f'Unsupported signed_request algorithm: {algorithm or "missing"}')

    signature = _base64_url_decode(encoded_sig)
    payload_bytes = payload.encode('utf-8')
    for app_secret in _get_facebook_app_secrets():
        expected = hmac.new(app_secret.encode('utf-8'), payload_bytes, hashlib.sha256).digest()
        if hmac.compare_digest(signature, expected):
            return decoded_payload

    raise ValueError('Invalid signed_request signature')


def _facebook_data_deletion_code(facebook_user_id):
    digest = hashlib.sha256(
        f'{facebook_user_id}:{settings.SECRET_KEY}'.encode('utf-8')
    ).hexdigest()
    return f'fbdel_{digest[:24]}'


def _facebook_data_deletion_status_url(request, confirmation_code):
    return request.build_absolute_uri(
        reverse('facebook:data_deletion_status', args=[confirmation_code])
    )


def _delete_facebook_user_data(facebook_user_id):
    from core.sales_models import SalesCustomer

    deleted = {
        'messages': 0,
        'conversations': 0,
        'facebook_pages': 0,
        'sales_customers_updated': 0,
    }

    session_ids = list(
        Conversation.objects.filter(channel='facebook', user_id=facebook_user_id)
        .values_list('session_id', flat=True)
    )
    explicit_session_id = f'facebook:{facebook_user_id}'
    if explicit_session_id not in session_ids:
        session_ids.append(explicit_session_id)

    if session_ids:
        deleted['messages'] = Message.objects.filter(session_id__in=session_ids).delete()[0]
        deleted['conversations'] = Conversation.objects.filter(
            channel='facebook',
            session_id__in=session_ids,
        ).delete()[0]

    pages = FacebookPage.objects.filter(metadata__oauth_user_id=facebook_user_id)
    deleted['facebook_pages'] = pages.update(
        page_access_token='',
        user_access_token='',
        status='revoked',
        is_active=False,
    )

    for customer in SalesCustomer.objects.filter(social_ids__facebook_psid=facebook_user_id):
        social_ids = customer.social_ids if isinstance(customer.social_ids, dict) else {}
        social_ids.pop('facebook_psid', None)
        customer.social_ids = social_ids
        customer.save(update_fields=['social_ids'])
        deleted['sales_customers_updated'] += 1

    logger.info(
        "Facebook data deletion completed for user_id=%s summary=%s",
        facebook_user_id,
        deleted,
    )
    return deleted


def _is_truthy_flag(value):
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    if isinstance(value, str):
        return value.strip().lower() in {'true', '1', 'yes', 'y', 'on'}
    return False


def _facebook_pages_accessible_to(user):
    return scoped_facebook_pages(user, action='view')


def _user_can_manage_company_channel(user, company, channel):
    if not user or not getattr(user, 'is_authenticated', False):
        return False
    if user.is_superuser:
        return True

    try:
        from core.admin_models import UserRole

        user_role = UserRole.objects.get(user=user, company=company, is_active=True)
        return user_role.has_permission('manage', channel)
    except Exception:
        return False


def _resolve_oauth_target_company(user, company_id, channel='facebook'):
    if not company_id:
        return None, None

    try:
        from core.admin_models import Company

        company = Company.objects.get(id=UUID(str(company_id)), is_active=True)
    except (ValueError, TypeError, Company.DoesNotExist):
        return None, 'Không tìm thấy công ty cần kết nối.'

    if not _user_can_manage_company_channel(user, company, channel):
        return None, 'Bạn không có quyền kết nối nền tảng cho công ty này.'

    return company, None


def _credential_pages_queryset(app_id=''):
    queryset = FacebookPage.objects.filter(
        app_id__isnull=False,
    ).exclude(
        app_id='',
    ).exclude(
        app_secret='',
    )
    if app_id:
        queryset = queryset.filter(app_id=app_id)
    return queryset


def _extract_facebook_attachments(message_data):
    raw_attachments = message_data.get('attachments') or []
    if not isinstance(raw_attachments, list):
        return []

    attachments = []
    for attachment in raw_attachments:
        if not isinstance(attachment, dict):
            continue

        payload = attachment.get('payload') if isinstance(attachment.get('payload'), dict) else {}
        attachment_type = str(attachment.get('type') or 'file').strip().lower() or 'file'
        normalized = {
            'type': attachment_type,
            'payload': payload,
        }

        url = payload.get('url') or attachment.get('url')
        if url:
            normalized['url'] = url

        attachments.append(normalized)

    return attachments


def _get_facebook_message_type(text, attachments):
    if text:
        return 'text'
    if any((item.get('type') == 'image') for item in attachments if isinstance(item, dict)):
        return 'image'
    if attachments:
        return 'file'
    return 'text'


def _get_facebook_attachment_preview(message_type, attachments):
    if message_type == 'image':
        return '[Image]'
    if attachments:
        return '[Attachment]'
    return ''


def _build_flowise_question_from_message(text, image_context='', image_extraction_details=None):
    clean_text = (text or '').strip()
    attempted_image_extraction = bool(image_extraction_details)

    if image_context:
        customer_text = clean_text or '(Khách không nhập text, chỉ gửi ảnh)'
        return f"""Khách gửi: {customer_text}

Khách có gửi kèm ảnh. Nội dung ảnh đã được hệ thống OCR/trích xuất:
{image_context}

Hãy trả lời khách dựa trên cả tin nhắn và nội dung ảnh đã trích xuất."""

    if attempted_image_extraction:
        customer_text = clean_text or '(Khách không nhập text, chỉ gửi ảnh)'
        return f"""Khách gửi: {customer_text}

Khách có gửi kèm ảnh nhưng hệ thống chưa đọc được nội dung ảnh.
Nếu cần nội dung trong ảnh để tư vấn chính xác, hãy hỏi khách mô tả lại hoặc gửi ảnh rõ hơn."""

    return clean_text


def _image_batch_debounce_seconds():
    try:
        return max(float(getattr(settings, 'FACEBOOK_IMAGE_BATCH_DEBOUNCE_SECONDS', 2)), 0)
    except (TypeError, ValueError):
        return 2


def _parse_pending_image_batch_time(value):
    parsed = parse_datetime(str(value or ''))
    if parsed and timezone.is_naive(parsed):
        parsed = timezone.make_aware(parsed, timezone.get_current_timezone())
    return parsed


def _get_pending_image_batch(conversation):
    metadata = conversation.metadata if isinstance(conversation.metadata, dict) else {}
    pending = metadata.get('pending_image_batch')
    return pending if isinstance(pending, dict) else None


def _has_active_pending_image_batch(conversation):
    pending = _get_pending_image_batch(conversation)
    if not pending:
        return False

    expires_at = _parse_pending_image_batch_time(pending.get('expires_at'))
    if expires_at and timezone.now() > expires_at:
        return False
    return True


def _mark_pending_image_batch(conversation, incoming_message):
    debounce_seconds = _image_batch_debounce_seconds()
    now = timezone.now()
    batch_id = str(incoming_message.id)
    metadata = conversation.metadata if isinstance(conversation.metadata, dict) else {}
    metadata['pending_image_batch'] = {
        'batch_id': batch_id,
        'image_message_id': str(incoming_message.id),
        'collect_until': (now + timedelta(seconds=debounce_seconds)).isoformat(),
        'expires_at': (now + timedelta(seconds=max(debounce_seconds + 120, 120))).isoformat(),
        'created_at': now.isoformat(),
    }
    conversation.metadata = metadata
    conversation.save(update_fields=['metadata'])
    return batch_id, debounce_seconds


def _enqueue_facebook_image_batch(conversation, incoming_message, page=None):
    if not _facebook_bot_enabled(page=page, conversation=conversation):
        logger.info(
            "Facebook image bot processing disabled globally: session=%s",
            conversation.session_id,
        )
        return False

    batch_id, debounce_seconds = _mark_pending_image_batch(conversation, incoming_message)
    try:
        from core.tasks import process_facebook_image_batch_task

        process_facebook_image_batch_task.apply_async(
            args=[conversation.session_id, str(incoming_message.id), batch_id],
            countdown=debounce_seconds,
        )
        logger.info(
            "Queued Facebook image batch session=%s batch_id=%s delay=%ss",
            conversation.session_id,
            batch_id,
            debounce_seconds,
        )
        return True
    except Exception as e:
        logger.error(
            "Failed to enqueue Facebook image batch session=%s batch_id=%s error=%s",
            conversation.session_id,
            batch_id,
            str(e),
            exc_info=True,
        )
        return False


def _create_review_draft(
    *,
    conversation,
    source_message,
    reply_text,
    page=None,
    mid='',
    flowise_question='',
):
    """
    Cất câu AI vừa sinh thành nháp chờ duyệt thay vì gửi thẳng cho khách.

    Kèm theo ngữ cảnh Flowise đã quyết định (intent, ``stop_bot``) để người
    duyệt biết vì sao AI trả lời như vậy — và để về sau đối chiếu xem trong
    những tình huống nào bot đủ tin cậy cho chạy tự động.
    """
    conversation.refresh_from_db(fields=['metadata'])
    latest_metadata = conversation.metadata if isinstance(conversation.metadata, dict) else {}
    intent_context = _extract_stop_bot_intent_context(latest_metadata)

    ai_meta = {
        'intent': intent_context.get('label') or '',
        'intent_raw': intent_context.get('intent') or '',
        'stop_bot': _is_truthy_flag(latest_metadata.get('stop_bot')),
        'original_mid': mid or '',
        'question': (flowise_question or '')[:2000],
        'page_id': getattr(page, 'page_id', '') or '',
        'page_name': getattr(page, 'page_name', '') or '',
        'generated_at': timezone.now().isoformat(),
    }

    try:
        return create_draft(
            conversation,
            reply_text,
            source_message=source_message,
            ai_meta=ai_meta,
        )
    except Exception:
        # Nháp hỏng không được phép làm chết webhook — tin của khách đã lưu rồi.
        logger.exception(
            'Failed to store review draft: session=%s mid=%s',
            conversation.session_id,
            mid or 'N/A',
        )
        return None


def _send_facebook_bot_reply_for_question(
    *,
    page,
    conversation,
    psid,
    mid,
    flowise_question,
    message_ts,
    customer_context=None,
    suppress_if_pending_image=False,
):
    # Chế độ duyệt tin chặn mọi đường gửi thẳng, kể cả lối gom ảnh chạy trong
    # Celery: AI vẫn soạn câu nhưng chỉ dừng ở nháp chờ người bấm.
    if review_mode_enabled(page=page, conversation=conversation):
        if not flowise_question:
            return False
        draft_reply = get_flowise_response(
            flowise_question,
            conversation.session_id,
            customer_context if customer_context is not None else get_customer_context(conversation),
            message_ts,
            page=page,
            facebook_message_id=mid,
        )
        if draft_reply:
            _create_review_draft(
                conversation=conversation,
                source_message=None,
                reply_text=draft_reply,
                page=page,
                mid=mid,
                flowise_question=flowise_question,
            )
        return False

    if not _facebook_bot_enabled(page=page, conversation=conversation):
        logger.info(
            "Facebook bot reply suppressed by bot switch: session=%s",
            getattr(conversation, 'session_id', '-'),
        )
        return False

    if not flowise_question:
        return False

    session_id = conversation.session_id
    customer_context = customer_context if customer_context is not None else get_customer_context(conversation)
    metadata_before = conversation.metadata if isinstance(conversation.metadata, dict) else {}
    webhook_marker_before = metadata_before.get('flowise_webhook_updated_at')
    bot_reply = get_flowise_response(
        flowise_question,
        session_id,
        customer_context,
        message_ts,
        page=page,
        facebook_message_id=mid,
    )

    if suppress_if_pending_image:
        conversation.refresh_from_db(fields=['metadata'])
        if _has_active_pending_image_batch(conversation):
            logger.info(
                "Suppressing text-only Flowise reply because an image batch is pending: session=%s mid=%s",
                session_id,
                mid or 'N/A',
            )
            return False

    latest_metadata, webhook_changed = _wait_for_flowise_decision(
        conversation=conversation,
        previous_marker=webhook_marker_before,
    )
    latest_intent_context = _extract_stop_bot_intent_context(latest_metadata)
    latest_intent_type = latest_intent_context.get('label') or 'N/A'
    stop_bot_after = _is_truthy_flag(latest_metadata.get('stop_bot'))
    print(
        f" Post-Flowise decision: session={session_id}, mid={mid}, "
        f"webhook_changed={webhook_changed}, intent={latest_intent_type}, stop_bot={stop_bot_after}"
    )

    if suppress_if_pending_image:
        conversation.refresh_from_db(fields=['metadata'])
        if _has_active_pending_image_batch(conversation):
            logger.info(
                "Suppressing text-only Facebook reply after Flowise decision because an image batch is pending: "
                "session=%s mid=%s",
                session_id,
                mid or 'N/A',
            )
            return False

    # Ưu tiên quyết định từ Flowise webhook sau khi API prediction hoàn tất.
    if stop_bot_after and (webhook_changed or webhook_marker_before is None):
        if FACEBOOK_BYPASS_TEMPLATE_MODE:
            logger.info(
                "Template mode bypassed for testing. "
                f"session={session_id}, mid={mid}, intent={latest_intent_type}"
            )
        else:
            print(
                f"[template] stop_bot=True + intent={latest_intent_type} detected after Flowise for {session_id} "
                f"=> reply from template"
            )
            handoff_sent = _send_stop_bot_handoff_reply(
                page=page,
                conversation=conversation,
                psid=psid,
                mid=mid,
                customer_context=customer_context
            )
            if handoff_sent:
                return True
            logger.warning("stop_bot handoff send failed, fallback to Flowise response path")

    if not bot_reply:
        return False

    # Chống duplicate reply theo message id gốc từ user.
    # Nếu webhook bị retry, không gửi lại cùng một nội dung cho cùng mid.
    existing_by_mid = Message.objects.filter(
        session_id=session_id,
        direction='out',
        raw__original_mid=mid,
        raw__page_id=page.page_id,
    ).first()
    if existing_by_mid:
        logger.info(f"Skipping duplicate outgoing message by original_mid for session {session_id}, mid={mid}")
        return True

    send_result = page.send_text_message(psid, bot_reply)
    if not send_result.get('success'):
        logger.error("Failed to send Facebook Flowise reply: %s", send_result.get('error'))
        return False

    print(f" Reply source=flowise-bot session={session_id} mid={mid}")
    try:
        attach_flowise_bot_reply(
            session_id=session_id,
            bot_response=bot_reply,
            reply_source='flowise-bot',
            original_mid=mid,
            user_question=flowise_question,
        )
    except Exception:
        pass

    # Check duplicate for outgoing message.
    recent_out_msg = Message.objects.filter(
        session_id=session_id,
        direction='out',
        text=bot_reply,
        raw__page_id=page.page_id,
        ts__gte=timezone.now() - timedelta(seconds=30)
    ).first()

    if recent_out_msg:
        logger.info(f"Skipping duplicate outgoing message for session {session_id}")
        return True

    out_message = Message.objects.create(
        session_id=session_id,
        direction='out',
        type='text',
        text=bot_reply,
        raw={
            'source': 'flowise-bot',
            'fb_message_id': send_result.get('message_id'),
            'original_mid': mid,
            'page_id': page.page_id,
            'page_name': page.page_name,
        },
        ts=timezone.now()
    )

    try:
        out_message_data = {
            'id': str(out_message.id),
            'session_id': session_id,
            'direction': 'out',
            'type': 'text',
            'text': bot_reply,
            'ts': out_message.ts.isoformat(),
        }
        sync_broadcast_message_to_websocket(session_id, out_message_data)
    except Exception:
        pass

    return True


def _is_stop_bot_enabled(conversation, refresh=False):
    if refresh:
        conversation.refresh_from_db(fields=['metadata'])
    metadata = conversation.metadata if isinstance(conversation.metadata, dict) else {}
    return _is_truthy_flag(metadata.get('stop_bot'))


def _wait_for_flowise_decision(conversation, previous_marker=None, timeout_seconds=2.0, interval_seconds=0.2):
    """
    Wait briefly for Flowise webhook to update metadata after prediction API returns.
    Returns (latest_metadata, webhook_changed).
    """
    deadline = time.monotonic() + timeout_seconds
    latest_metadata = conversation.metadata if isinstance(conversation.metadata, dict) else {}
    webhook_changed = False

    while True:
        conversation.refresh_from_db(fields=['metadata'])
        latest_metadata = conversation.metadata if isinstance(conversation.metadata, dict) else {}
        marker = latest_metadata.get('flowise_webhook_updated_at')

        if previous_marker is None:
            if marker:
                webhook_changed = True
                break
        elif marker and marker != previous_marker:
            webhook_changed = True
            break

        if time.monotonic() >= deadline:
            break
        time.sleep(interval_seconds)

    return latest_metadata, webhook_changed


def _extract_stop_bot_intent_context(metadata):
    metadata = metadata if isinstance(metadata, dict) else {}
    intent_event = metadata.get('intent_event') if isinstance(metadata.get('intent_event'), dict) else {}
    event_type = str(intent_event.get('event_type') or '').strip()
    flowise_intent = str(metadata.get('flowise_intent') or metadata.get('session_intent') or '').strip()
    intent_detail = str(metadata.get('flowise_intent_detail') or metadata.get('intent_detail') or '').strip()
    label = event_type or intent_detail or flowise_intent or 'N/A'
    return {
        'event_type': event_type,
        'intent': flowise_intent,
        'intent_detail': intent_detail,
        'label': label,
    }


def _find_recent_duplicate_by_normalized_text(
    session_id,
    direction,
    text,
    message_ts,
    window_seconds=60,
    skip_sources=None,
):
    normalized_text = normalize_message_text_for_dedupe(text)
    if not normalized_text or not message_ts:
        return None

    skip_sources = set(skip_sources or [])
    candidates = Message.objects.filter(
        session_id=session_id,
        direction=direction,
        ts__gte=message_ts - timedelta(seconds=window_seconds),
        ts__lte=message_ts + timedelta(seconds=window_seconds),
    ).order_by('-ts')[:25]

    for candidate in candidates:
        raw = candidate.raw if isinstance(candidate.raw, dict) else {}
        if raw.get('source') in skip_sources:
            continue
        if normalize_message_text_for_dedupe(candidate.text) == normalized_text:
            return candidate
    return None


def _find_recent_outbound_duplicate_by_normalized_text(session_id, text, message_ts, window_seconds=60):
    return _find_recent_duplicate_by_normalized_text(
        session_id=session_id,
        direction='out',
        text=text,
        message_ts=message_ts,
        window_seconds=window_seconds,
        skip_sources={'facebook-echo'},
    )

def _build_stop_bot_handoff_reply(session_id, mid="", customer_context=None, intent_context=None):
    """
    Mục tiêu:
    - Câu chữ tự nhiên, ít "robot".
    - Nhiều biến thể trả lời (tone thân thiện / gọn / lịch sự).
    - Vẫn deterministic theo session_id + mid + template_group (để cùng 1 phiên không đổi liên tục).
    """

    customer_context = customer_context or {}
    intent_context = intent_context or {}

    name = (customer_context.get("name") or "").strip()
    phone = (customer_context.get("phone") or "").strip()
    hotline = getattr(settings, "CUSTOMER_SUPPORT_HOTLINE", "096.123.9797")

    intent_detail = (intent_context.get("intent_detail") or "").strip().lower()
    event_type = (intent_context.get("event_type") or "").strip().upper()
    flowise_intent = (intent_context.get("intent") or "").strip().lower()

    # --- helpers ---
    def _choice(seed_key: str, items):
        """Deterministic pick (stable theo seed_key)."""
        h = hashlib.sha256(seed_key.encode("utf-8")).hexdigest()
        idx = int(h, 16) % len(items)
        return items[idx], idx

    def _customer_greeting(seed_key: str):
        # Nhiều kiểu mở lời để bớt "Dạ anh/chị ạ," lặp lại
        if name:
            options = [
                f"Dạ {name} ơi,",
                f"Dạ em chào {name},",
                f"{name} ơi,",
                f"Dạ anh/chị {name} ạ,",
                f"Dạ {name} nhé,",
            ]
        else:
            options = [
                "Dạ anh/chị ơi,",
                "Dạ em chào anh/chị,",
                "Anh/chị ơi,",
                "Dạ anh/chị ạ,",
                "Em chào anh/chị,",
            ]
        return _choice(seed_key + ":greet", options)[0]

    def _contact_line(seed_key: str):
        # Tránh câu “Nhân viên sẽ…” lặp lại
        if phone:
            options = [
                f"Bên em sẽ gọi lại qua số {phone} sớm nhất ạ.",
                f"Em nhờ bạn bên em liên hệ lại theo số {phone} trong ít phút nữa nhé.",
                f"Bên em sẽ liên hệ theo số {phone} ngay khi có nhân viên phụ trách ạ.",
                f"Em đã để lại số {phone} để bên em gọi lại cho mình sớm nhất.",
            ]
        else:
            options = [
                "Bên em sẽ có bạn hỗ trợ liên hệ lại sớm nhất ạ.",
                "Em đã chuyển sang bạn phụ trách, bên em sẽ chủ động liên hệ lại sớm.",
                "Bên em sẽ gọi lại sớm ngay khi có nhân viên rảnh nhé.",
                "Em đã gửi yêu cầu cho đội ngũ hỗ trợ, bên em sẽ liên hệ lại sớm ạ.",
            ]
        return _choice(seed_key + ":contact", options)[0]

    def _hotline_line(seed_key: str):
        options = [
            f"Cần gấp anh/chị gọi giúp em {hotline} nhé.",
            f"Nếu muốn hỗ trợ nhanh, anh/chị gọi {hotline} giúp em ạ.",
            f"Anh/chị cần xử lý liền thì gọi {hotline} cho tiện nhé.",
            f"Hotline hỗ trợ nhanh: {hotline}.",
            f"Anh/chị có thể gọi {hotline} để được hỗ trợ ngay.",
        ]
        return _choice(seed_key + ":hotline", options)[0]

    def _handoff_core(seed_key: str):
        # Nội dung “chuyển nhân viên” đa dạng hơn
        options = [
            "Phần này em xin phép chuyển cho bạn phụ trách hỗ trợ trực tiếp để xử lý nhanh nhất ạ.",
            "Nội dung này cần nhân viên xử lý trực tiếp, em chuyển ngay giúp anh/chị nhé.",
            "Em đã ghi nhận rồi ạ—để chắc chắn đúng thông tin, em chuyển cho bạn phụ trách xử lý ngay.",
            "Em chuyển sang bộ phận liên quan để hỗ trợ anh/chị ngay bây giờ nhé.",
            "Em xin phép bàn giao cho nhân viên phụ trách để hỗ trợ mình sát nhất ạ.",
            "Để tránh sai sót, em chuyển case này cho bạn phụ trách hỗ trợ trực tiếp nhé.",
        ]
        return _choice(seed_key + ":handoffcore", options)[0]

    # --- classify ---
    use_payment_template = (
        intent_detail == "payment"
        or event_type == "PAYMENT_INTENT"
        or (flowise_intent == "out_core" and intent_detail == "payment")
    )
    use_repair_template = (
        intent_detail == "repair"
        or event_type == "REPAIR_INTENT"
        or (flowise_intent == "out_core" and intent_detail == "repair")
    )

    if use_payment_template:
        template_group = "payment"
    elif use_repair_template:
        template_group = "repair"
    else:
        template_group = "handoff"

    # Seed ổn định theo phiên + mid + group (mid rỗng thì dùng timestamp để vẫn "đổi" được theo tin nhắn)
    stable_mid = mid or timezone.now().isoformat()
    seed_key = f"{session_id}:{stable_mid}:{template_group}"

    greet = _customer_greeting(seed_key)
    contact = _contact_line(seed_key)
    hotline_text = _hotline_line(seed_key)
    handoff_core = _handoff_core(seed_key)

    # --- templates (nhiều cách nói, ít “bot”) ---
    # Note: cố tình viết ngắn, tự nhiên, có xuống dòng vừa đủ.
    payment_templates = [
    f"{greet} em đã ghi nhận rồi ạ, để em báo lại bạn phụ trách hỗ trợ mình liền nhé.\n{contact}",

    f"{greet} phần thanh toán em chuyển bộ phận xử lý giúp mình ngay ạ, chút bên em phản hồi lại nhé.\n{contact}",

    f"{greet} em note lại rồi ạ, để em nhờ bạn phụ trách kiểm tra và liên hệ lại mình sớm nha.\n{contact}",

    f"{greet} em tiếp nhận thông tin rồi ạ, bên em sẽ hỗ trợ mình ngay nhé.\n{contact}",

    f"{greet} để em báo lại bộ phận xử lý đơn giúp mình, chút sẽ có người liên hệ hỗ trợ ạ.\n{contact}",

    f"{greet} em ghi nhận rồi ạ, em chuyển xử lý cho mình liền nhé anh/chị.\n{contact}",

    f"{greet} ok ạ, em báo lại bên phụ trách hỗ trợ mình ngay đây ạ.\n{contact}",

    f"{greet} em đã nhận thông tin mình gửi, để em chuyển xử lý giúp mình sớm nhất nhé.\n{contact}",

    f"{greet} để em nhờ bên phụ trách check lại và hỗ trợ mình ngay ạ.\n{contact}",

    f"{greet} em báo lại bộ phận thanh toán rồi ạ, bên em sẽ phản hồi mình trong ít phút nhé.\n{contact}",
]

    repair_templates = [
        f"{greet} em đã ghi nhận nội dung bảo hành/sửa chữa ạ.\n"
        f"Em chuyển ngay cho kỹ thuật để liên hệ hướng dẫn quy trình tiếp nhận máy.\n"
        f"{contact}\n"
        f"{hotline_text}",

        f"{greet} em nhận thông tin rồi ạ.\n"
        f"Bạn kỹ thuật sẽ gọi lại để xác nhận tình trạng và tư vấn cách xử lý phù hợp.\n"
        f"{contact}",

        f"{greet} em chuyển case này sang bộ phận kỹ thuật giúp anh/chị nhé.\n"
        f"Bên em sẽ liên hệ lại sớm để hướng dẫn mang máy/đặt lịch kiểm tra.\n"
        f"{hotline_text}",
    ]

    handoff_templates = [
        f"{greet} {handoff_core}\n"
        f"{contact}\n"
        f"{hotline_text}",

        f"{greet} em đã ghi nhận và chuyển sang bạn phụ trách xử lý ngay ạ.\n"
        f"{contact}",

        f"{greet} em chuyển nội dung này cho bộ phận liên quan để hỗ trợ anh/chị cho đúng nhất nhé.\n"
        f"{contact}\n"
        f"{hotline_text}",

        f"{greet} phần này cần hỗ trợ trực tiếp, em chuyển ngay giúp anh/chị ạ.\n"
        f"{contact}",

        f"{greet} em đã tạo yêu cầu hỗ trợ và bàn giao cho bạn phụ trách.\n"
        f"{contact}\n"
        f"{hotline_text}",

        f"{greet} em xin phép chuyển qua nhân viên phụ trách để xử lý nhanh cho mình.\n"
        f"{contact}",
    ]

    if template_group == "payment":
        selected_templates = payment_templates
    elif template_group == "repair":
        selected_templates = repair_templates
    else:
        selected_templates = handoff_templates

    reply, idx = _choice(seed_key + ":reply", selected_templates)
    return reply, idx, template_group


def _send_stop_bot_handoff_reply(page, conversation, psid, mid, customer_context=None):
    """
    Send fixed handoff response when stop_bot is enabled.
    """
    session_id = conversation.session_id
    metadata = conversation.metadata if isinstance(conversation.metadata, dict) else {}
    intent_context = _extract_stop_bot_intent_context(metadata)
    reply_text, template_index, template_group = _build_stop_bot_handoff_reply(
        session_id,
        mid,
        customer_context,
        intent_context=intent_context,
    )

    existing = Message.objects.filter(
        session_id=session_id,
        direction='out',
        raw__source='stop-bot-handoff',
        raw__original_mid=mid,
        raw__page_id=page.page_id,
    ).first()
    if existing:
        logger.info(f"Duplicate stop-bot handoff reply detected, skipping mid={mid}")
        return True

    send_result = page.send_text_message(psid, reply_text)
    if not send_result.get('success'):
        logger.error(f"Failed to send stop-bot handoff reply: {send_result.get('error')}")
        return False

    out_message = Message.objects.create(
        session_id=session_id,
        direction='out',
        type='text',
        text=reply_text,
        raw={
            'source': 'stop-bot-handoff',
            'fb_message_id': send_result.get('message_id'),
            'facebook_response': send_result,
            'original_mid': mid,
            'stop_bot': True,
            'template_index': template_index,
            'template_group': template_group,
            'intent_label': intent_context.get('label'),
            'intent_detail': intent_context.get('intent_detail'),
            'page_id': page.page_id,
            'page_name': page.page_name,
        },
        ts=timezone.now()
    )
    mark_conversation_escalated(
        conversation,
        reason='stop_bot_handoff',
        source='facebook_stop_bot',
        actor_type='bot',
        metadata={
            'message_id': str(out_message.id),
            'original_mid': mid,
            'template_group': template_group,
            'intent_label': intent_context.get('label'),
        },
    )

    try:
        attach_flowise_bot_reply(
            session_id=session_id,
            bot_response=reply_text,
            reply_source='stop-bot-handoff',
            original_mid=mid,
        )
    except Exception:
        pass

    try:
        out_message_data = {
            'id': str(out_message.id),
            'session_id': session_id,
            'direction': 'out',
            'type': 'text',
            'text': reply_text,
            'ts': out_message.ts.isoformat(),
        }
        sync_broadcast_message_to_websocket(session_id, out_message_data)
    except Exception:
        pass

    logger.info(f"Sent stop-bot handoff reply for session {session_id}")
    print(
        f"🧭 Reply source=template (stop_bot=True) session={session_id} "
        f"mid={mid} intent={intent_context.get('label')} "
        f"intent_detail={intent_context.get('intent_detail') or 'N/A'} "
        f"template_group={template_group} template_index={template_index}"
    )

    # One-shot behavior: sau khi đã gửi handoff template thì tự hạ cờ stop_bot.
    # Tin nhắn mới sẽ quay lại luồng Flowise bình thường.
    try:
        metadata = conversation.metadata if isinstance(conversation.metadata, dict) else {}
        if _is_truthy_flag(metadata.get('stop_bot')):
            metadata['stop_bot'] = False
            metadata['stop_bot_consumed_at'] = timezone.now().isoformat()
            conversation.metadata = metadata
            conversation.save(update_fields=['metadata'])
            logger.info(f"Reset stop_bot=False after handoff for session {session_id}")
    except Exception as e:
        logger.warning(f"Failed to reset stop_bot after handoff for {session_id}: {e}")

    return True

# ============================================================================
# Facebook Pages Management View
# ============================================================================

@require_http_methods(["GET"])
@login_required
def facebook_pages_manage(request):
    """
    View to manage Facebook Pages - display permissions, sync conversations
    URL: /facebook/pages/
    """
    try:
        # Get pages for current user
        queryset = _facebook_pages_accessible_to(request.user).filter(is_active=True).select_related('company')

        pages = list(queryset.order_by('-created_at'))
        for page in pages:
            try:
                apply_bot_schedule_to_switch(page)
            except Exception:
                logger.exception('Failed to apply bot schedule page_id=%s', page.page_id)
            # Hai mức khác nhau, đừng trộn: ``*_switch`` là công tắc người
            # dùng đã gạt và quyết định nhãn của nút bấm; ``ui_*`` là hiệu lực
            # ngay lúc này, đã tính cả lịch chạy theo giờ, và chỉ để hiển thị
            # trạng thái. Trộn hai thứ làm nút "Tắt duyệt tin" hiện lúc nửa đêm
            # dù chẳng ai bật duyệt tin cả.
            page.ui_review_switch = review_mode_configured(page=page)
            page.ui_schedule = schedule_status(page=page)
            page.ui_review_mode = review_mode_enabled(page=page)
            # Bật duyệt tin thì bot không còn tự gửi, nên đừng hiển thị "đang
            # bật" ở ô Bot tự động — người dùng sẽ hiểu nhầm là khách vẫn được
            # trả lời ngay.
            page.ui_bot_enabled = _facebook_bot_enabled(page=page) and not page.ui_review_mode
            # Nút Bật/Tắt bot đi theo công tắc, giống nút duyệt tin. Trước đây nút
            # đọc ``ui_bot_enabled`` nên ban ngày (ngoài giờ bot) hiện "Bật bot"
            # dù công tắc vẫn bật — người trực bấm vào chẳng đổi được gì.
            page.ui_bot_switch = _facebook_bot_enabled(page=page)
            page.ui_bot_mode = page_bot_mode_summary(page)
        connect_company = None
        try:
            from core.admin_models import get_user_company
            connect_company = get_user_company(request.user)
        except Exception as exc:
            logger.debug("Could not infer user company for Facebook OAuth: %s", exc)

        if not connect_company:
            page_companies = [p.company for p in pages if p.company_id]
            unique_company_ids = {p.company_id for p in pages if p.company_id}
            if len(unique_company_ids) == 1 and page_companies:
                connect_company = page_companies[0]

        # Calculate stats
        active_pages = sum(1 for p in pages if p.is_token_valid())
        
        # Get conversation and message counts
        page_ids = [p.page_id for p in pages]
        total_conversations = 0
        total_messages = 0
        
        if page_ids:
            # Count conversations for these pages
            all_facebook_convs = Conversation.objects.filter(channel='facebook')
            for conv in all_facebook_convs:
                metadata = conv.metadata or {}
                if str(metadata.get('page_id', '')) in [str(pid) for pid in page_ids]:
                    total_conversations += 1
            
            # Count messages
            session_ids = [c.session_id for c in all_facebook_convs]
            if session_ids:
                total_messages = Message.objects.filter(session_id__in=session_ids[:1000]).count()
        
        context = {
            'pages': pages,
            'workspace_schedule': schedule_status(company=connect_company) if connect_company else None,
            'active_pages': active_pages,
            'total_conversations': total_conversations,
            'total_messages': total_messages,
            'connect_company': connect_company,
        }
        
        return render(request, 'core/facebook_pages_manage.html', context)
        
    except Exception as e:
        logger.error(f"Error in facebook_pages_manage: {e}")
        logger.error(traceback.format_exc())
        messages.error(request, f'Lỗi: {str(e)}')
        return redirect('/')


BOT_MODE_OFF = 'off'
BOT_MODE_ALWAYS = 'always'
BOT_MODE_NIGHT = 'night'
BOT_MODE_CUSTOM = 'custom'


def page_bot_mode_summary(page, now=None):
    """
    Gộp công tắc bot + lịch giờ + duyệt tin thành một câu người trực đọc là hiểu.

    Trước đây ba thứ nằm ở ba ô riêng; người dùng thấy "Bot tự động: Bật" mà
    không để ý ô lịch ghi "Ngoài giờ", và bot im cả đêm. Ở đây chỉ còn:
    chế độ đang chọn (``mode``), một tiêu đề, một câu giải thích và tông màu.

    ``tone``: ``on`` bot đang tự trả lời · ``wait`` AI soạn nháp chờ duyệt ·
    ``off`` bot tắt · ``alert`` cấu hình khiến bot không bao giờ tự chạy.
    """
    page_metadata = page.metadata if isinstance(page.metadata, dict) else {}
    own_schedule = normalize_schedule(page_metadata.get(SCHEDULE_METADATA_KEY))
    schedule = resolve_bot_schedule(page=page)
    status = schedule_status(page=page, now=now, schedule=schedule)
    scheduled = bool(schedule and schedule.get('enabled'))
    inherited = scheduled and own_schedule is None
    switch_on = _facebook_bot_enabled(page=page)

    if not review_feature_enabled():
        return _timer_bot_mode_summary(page, schedule, status, scheduled, inherited, switch_on, now)

    if not switch_on:
        mode = BOT_MODE_OFF
    elif not scheduled:
        mode = BOT_MODE_ALWAYS
    elif not inherited and is_night_shift(schedule, now):
        mode = BOT_MODE_NIGHT
    else:
        mode = BOT_MODE_CUSTOM

    summary = {
        'mode': mode,
        'inherited': inherited,
        'timeline': day_timeline(schedule, now) if scheduled and mode != BOT_MODE_OFF else None,
        'next_change_label': status.get('next_change_label') or '',
    }
    next_label = summary['next_change_label']

    if mode == BOT_MODE_OFF:
        summary.update(
            tone='off',
            headline='Bot đang tắt',
            detail='Khách nhắn tới chỉ được người trực trả lời tay.'
                   + (' AI không soạn nháp.' if review_feature_enabled() else ''),
        )
    elif review_mode_configured(page=page):
        summary.update(
            tone='wait',
            headline='AI soạn sẵn, chờ người duyệt',
            detail='Đang bật "Duyệt tin trước khi gửi" nên bot không tự gửi cho khách. '
                   'Tắt duyệt tin để bot trả lời ngay.',
        )
    elif status.get('stuck'):
        summary.update(
            tone='alert',
            headline='Bot sẽ không tự trả lời nữa',
            detail='Lịch giờ không còn khung nào sắp tới (khung phát sinh đã hết hạn). '
                   'Chọn lại chế độ bên trên.',
        )
    elif mode == BOT_MODE_ALWAYS:
        summary.update(
            tone='on',
            headline='Bot đang tự trả lời khách',
            detail='Cả ngày lẫn đêm, không giới hạn giờ.',
        )
    elif status.get('within'):
        detail = 'Bot tự trả lời khách.'
        if next_label:
            after = 'AI soạn nháp chờ người duyệt' if review_feature_enabled() else 'người trực trả lời tay'
            detail = f'Hết ca bot lúc {next_label}. Sau đó {after}.'
        summary.update(tone='on', headline='Đang trong ca bot', detail=detail)
    else:
        detail = (
            'AI soạn sẵn câu trả lời ở mục Duyệt tin, người trực bấm gửi.'
            if review_feature_enabled()
            else 'Bot không trả lời, người trực trả lời khách bằng tay.'
        )
        if next_label:
            detail += f' Bot tự trả lời lại lúc {next_label}.'
        summary.update(tone='wait', headline='Ngoài ca bot — người trực trả lời', detail=detail)

    if inherited and mode != BOT_MODE_OFF:
        summary['detail'] += ' (Đang theo lịch mặc định của workspace.)'
    return summary


def _timer_bot_mode_summary(page, schedule, status, scheduled, inherited, switch_on, now=None):
    """
    Thẻ chế độ bot khi lịch là hẹn giờ gạt công tắc (tính năng duyệt tin tắt).

    Bot chạy hay không chỉ do công tắc; lịch chỉ báo mốc tự bật/tự tắt kế tiếp.
    ``switch`` cho giao diện hiện nút "Bật ngay"/"Tắt ngay" khi đang theo lịch.
    """
    if scheduled:
        mode = BOT_MODE_NIGHT if (not inherited and is_night_shift(schedule, now)) else BOT_MODE_CUSTOM
    elif switch_on:
        mode = BOT_MODE_ALWAYS
    else:
        mode = BOT_MODE_OFF

    change = next_switch_change(schedule, switch_on, now) if scheduled else None
    change_label = _format_schedule_moment(change[0], now, schedule) if change else ''
    summary = {
        'mode': mode,
        'inherited': inherited,
        'switch': switch_on,
        'timeline': day_timeline(schedule, now) if scheduled else None,
        'next_change_label': change_label,
    }

    if mode == BOT_MODE_OFF:
        summary.update(
            tone='off',
            headline='Bot đang tắt',
            detail='Khách nhắn tới chỉ được người trực trả lời tay.',
        )
    elif mode == BOT_MODE_ALWAYS:
        summary.update(
            tone='on',
            headline='Bot đang tự trả lời khách',
            detail='Cả ngày lẫn đêm, không giới hạn giờ.',
        )
    elif status.get('stuck') and not switch_on:
        summary.update(
            tone='alert',
            headline='Bot sẽ không tự bật nữa',
            detail='Lịch giờ không còn khung nào sắp tới (khung phát sinh đã hết hạn). '
                   'Chọn lại chế độ bên trên.',
        )
    elif switch_on:
        detail = '' if status.get('within') else 'Đang bật tay ngoài ca. '
        detail += f'Tự tắt lúc {change_label}.' if change_label else 'Không có mốc tự tắt sắp tới.'
        summary.update(tone='on', headline='Bot đang tự trả lời khách', detail=detail)
    else:
        detail = 'Đang tắt tay trong ca. ' if status.get('within') else ''
        detail += 'Người trực trả lời tay.'
        if change_label:
            detail += f' Bot tự bật lúc {change_label}.'
        summary.update(tone='wait', headline='Bot đang nghỉ — người trực trả lời', detail=detail)

    if inherited:
        summary['detail'] += ' (Đang theo lịch mặc định của workspace.)'
    return summary


def _set_page_bot_switch(page, enabled, user):
    metadata = page.metadata if isinstance(page.metadata, dict) else {}
    metadata['facebook_bot_enabled'] = bool(enabled)
    metadata['facebook_bot_updated_at'] = timezone.now().isoformat()
    metadata['facebook_bot_updated_by'] = user.pk
    page.metadata = metadata


@require_http_methods(["POST"])
@login_required
def facebook_page_bot_mode(request, page_id):
    """
    Chọn chế độ bot cho Page bằng một lần bấm: ``off`` · ``always`` · ``night``.

    Mỗi chế độ đặt cả công tắc lẫn lịch cùng lúc, để không còn trạng thái lưng
    chừng kiểu "công tắc bật nhưng lịch chặn". Chế độ tự đặt giờ đi qua
    ``/schedule/`` với ``turn_on_bot``.
    """
    page = (
        _facebook_pages_accessible_to(request.user)
        .select_related('company')
        .filter(page_id=str(page_id).strip())
        .first()
    )
    if not page:
        return JsonResponse({'success': False, 'error': 'Không tìm thấy Facebook Page'}, status=404)
    if not _user_can_manage_company_channel(request.user, page.company, 'facebook'):
        return JsonResponse({'success': False, 'error': 'Bạn không có quyền quản lý bot của Page này'}, status=403)

    try:
        payload = json.loads(request.body or b'{}')
    except (json.JSONDecodeError, UnicodeDecodeError):
        payload = {}
    mode = str((payload if isinstance(payload, dict) else {}).get('mode') or request.POST.get('mode') or '').strip()
    if mode not in (BOT_MODE_OFF, BOT_MODE_ALWAYS, BOT_MODE_NIGHT):
        return JsonResponse({'success': False, 'error': 'Chế độ bot không hợp lệ'}, status=400)

    _set_page_bot_switch(page, mode != BOT_MODE_OFF, request.user)
    metadata = page.metadata
    if mode == BOT_MODE_ALWAYS:
        metadata.pop(SCHEDULE_METADATA_KEY, None)
        metadata[SCHEDULE_IGNORE_WORKSPACE_KEY] = True
    elif mode == BOT_MODE_NIGHT:
        schedule = dict(night_shift_schedule())
        schedule['updated_at'] = timezone.now().isoformat()
        schedule['updated_by'] = request.user.pk
        metadata[SCHEDULE_METADATA_KEY] = schedule
        metadata.pop(SCHEDULE_IGNORE_WORKSPACE_KEY, None)
    elif not review_feature_enabled():
        # ``off`` khi lịch là hẹn giờ gạt công tắc: phải dừng lịch, nếu không
        # 22:00 nó lại tự bật. Giữ các khung giờ để bật lại không phải đặt lại.
        own = normalize_schedule(metadata.get(SCHEDULE_METADATA_KEY))
        if own is not None:
            own['enabled'] = False
            metadata[SCHEDULE_METADATA_KEY] = own
        else:
            metadata[SCHEDULE_IGNORE_WORKSPACE_KEY] = True
    # ``off`` (chế độ duyệt tin cũ): giữ nguyên lịch, bật lại ca đêm/tự đặt giờ
    # không phải đặt lại.
    if mode != BOT_MODE_NIGHT:
        metadata.pop(SCHEDULE_APPLIED_KEY, None)
    page.metadata = metadata
    page.save(update_fields=['metadata', 'updated_at'])
    if mode == BOT_MODE_NIGHT:
        # Ca đêm chọn lúc 10:00 sáng thì bot nghỉ ngay, 22:00 tự bật.
        apply_bot_schedule_to_switch(page, force=True, user=request.user)

    conversations_updated = _resync_page_conversations_to_switches(page)
    summary = page_bot_mode_summary(page)

    labels = {
        BOT_MODE_OFF: 'Tắt bot',
        BOT_MODE_ALWAYS: 'Bot luôn bật',
        BOT_MODE_NIGHT: 'Bot ca đêm 22:00–08:00',
    }
    try:
        from core.admin_models import log_action

        log_action(
            user=request.user,
            action='connection_update',
            description=f'Chế độ bot Facebook Page: {labels[mode]} — {page.page_name or page.page_id}',
            company=page.company,
            target_type='FacebookPage',
            target_id=page.pk,
            bot_mode=mode,
            conversations_updated=conversations_updated,
        )
    except Exception:
        logger.exception('Failed to audit Facebook Page bot mode page_id=%s', page.page_id)

    return JsonResponse({
        'success': True,
        'mode': summary['mode'],
        'summary': summary,
        'conversations_updated': conversations_updated,
        'message': f'{labels[mode]}. {summary["headline"]}.',
    })


def _resync_page_conversations_to_switches(page):
    """
    Kéo hội thoại của Page về đúng chế độ mà các công tắc hiện tại quy định.

    Tắt bot (hoặc bật duyệt tin) thì đẩy hội thoại sang ``human`` — phần này đã
    có từ trước. Nhưng chiều ngược lại trước đây bị bỏ quên: bật bot lại chỉ đổi
    một cờ trong metadata, còn hàng nghìn hội thoại cũ vẫn kẹt ở ``human`` nên
    khách nhắn vào vẫn không được trả lời. Nút "Bật bot" khi đó không làm đúng
    tên của nó.

    Chỉ đụng hội thoại **chưa ai nhận**. Hội thoại nhân viên đang cầm
    (``assignee`` có giá trị thật) thì để yên, đừng giật khỏi tay họ.

    Cố tình đọc ``review_mode_configured`` chứ không phải ``review_mode_enabled``:
    lịch chạy theo giờ đổi trạng thái mỗi ngày, không thể mỗi lần lại quét cả
    bảng. Việc theo giờ đã có ``_sync_conversation_mode_to_bot_switch`` lo từng
    hội thoại một lúc khách nhắn tới.
    """
    conversations = Conversation.objects.filter(
        channel='facebook',
        metadata__page_id=page.page_id,
    )

    if _facebook_bot_enabled(page=page) and not review_mode_configured(page=page):
        return (
            conversations.filter(mode='human')
            .filter(Q(assignee__isnull=True) | Q(assignee='') | Q(assignee='flowise'))
            .update(mode='bot', assignee=None)
        )

    return conversations.filter(mode='bot').update(mode='human')


@require_http_methods(["POST"])
@login_required
def facebook_page_bot_toggle(request, page_id):
    """Bật/tắt bot cho một Page mà không thay đổi kết nối OAuth của Page."""
    page = (
        _facebook_pages_accessible_to(request.user)
        .select_related('company')
        .filter(page_id=str(page_id).strip())
        .first()
    )
    if not page:
        return JsonResponse({'success': False, 'error': 'Không tìm thấy Facebook Page'}, status=404)
    if not _user_can_manage_company_channel(request.user, page.company, 'facebook'):
        return JsonResponse({'success': False, 'error': 'Bạn không có quyền quản lý bot của Page này'}, status=403)

    enabled = _is_truthy_flag(request.POST.get('enabled'))
    metadata = page.metadata if isinstance(page.metadata, dict) else {}
    metadata['facebook_bot_enabled'] = enabled
    metadata['facebook_bot_updated_at'] = timezone.now().isoformat()
    metadata['facebook_bot_updated_by'] = request.user.pk
    page.metadata = metadata
    # Chỉ cập nhật metadata; tuyệt đối không đụng token, status hay is_active.
    page.save(update_fields=['metadata', 'updated_at'])

    conversations_updated = _resync_page_conversations_to_switches(page)

    try:
        from core.admin_models import log_action

        log_action(
            user=request.user,
            action='connection_update',
            description=f'{"Bật" if enabled else "Tắt"} bot Facebook Page: {page.page_name or page.page_id}',
            company=page.company,
            target_type='FacebookPage',
            target_id=page.pk,
            bot_enabled=enabled,
            conversations_updated=conversations_updated,
        )
    except Exception:
        logger.exception('Failed to audit Facebook Page bot toggle page_id=%s', page.page_id)

    return JsonResponse({
        'success': True,
        'bot_enabled': enabled,
        'page_active': page.is_active,
        'connection_status': page.status,
        'conversations_updated': conversations_updated,
        'message': (
            'Đã bật bot; kết nối Facebook vẫn giữ nguyên.'
            if enabled
            else 'Đã tắt bot; kết nối Facebook và gửi tin thủ công vẫn hoạt động.'
        ),
    })


@require_http_methods(["POST"])
@login_required
def facebook_page_review_toggle(request, page_id):
    """
    Bật/tắt chế độ duyệt tin cho một Page.

    Bật: AI vẫn soạn câu trả lời nhưng dừng ở ``/duyet-tin/`` chờ người bấm gửi.
    Tắt: quay lại đúng hành vi của công tắc bot — bật thì tự gửi, tắt thì im.
    """
    page = (
        _facebook_pages_accessible_to(request.user)
        .select_related('company')
        .filter(page_id=str(page_id).strip())
        .first()
    )
    if not page:
        return JsonResponse({'success': False, 'error': 'Không tìm thấy Facebook Page'}, status=404)
    if not _user_can_manage_company_channel(request.user, page.company, 'facebook'):
        return JsonResponse({'success': False, 'error': 'Bạn không có quyền quản lý bot của Page này'}, status=403)

    enabled = _is_truthy_flag(request.POST.get('enabled'))
    if enabled and not review_feature_enabled():
        return JsonResponse(
            {'success': False, 'error': 'Tính năng duyệt tin đã tắt trên hệ thống'},
            status=400,
        )
    metadata = page.metadata if isinstance(page.metadata, dict) else {}
    metadata['facebook_review_mode'] = enabled
    metadata['facebook_review_mode_updated_at'] = timezone.now().isoformat()
    metadata['facebook_review_mode_updated_by'] = request.user.pk
    page.metadata = metadata
    page.save(update_fields=['metadata', 'updated_at'])

    # Bật duyệt tin nghĩa là không có gì tự đi tới khách nữa, nên hội thoại
    # phải rời chế độ bot — nếu không, dashboard vẫn hiển thị "bot đang trả lời".
    # Tắt duyệt tin thì ngược lại, phải trả hội thoại về cho bot.
    conversations_updated = _resync_page_conversations_to_switches(page)

    try:
        from core.admin_models import log_action

        log_action(
            user=request.user,
            action='connection_update',
            description=(
                f'{"Bật" if enabled else "Tắt"} chế độ duyệt tin Facebook Page: '
                f'{page.page_name or page.page_id}'
            ),
            company=page.company,
            target_type='FacebookPage',
            target_id=page.pk,
            review_mode=enabled,
            conversations_updated=conversations_updated,
        )
    except Exception:
        logger.exception('Failed to audit Facebook Page review toggle page_id=%s', page.page_id)

    return JsonResponse({
        'success': True,
        'review_mode': enabled,
        'conversations_updated': conversations_updated,
        'message': (
            'Đã bật duyệt tin: AI soạn sẵn câu trả lời, bạn duyệt rồi mới gửi cho khách.'
            if enabled
            else 'Đã tắt duyệt tin; Page quay lại theo công tắc bot.'
        ),
    })


def _parse_schedule_payload(request):
    """Đọc lịch từ request; trả ``(schedule_or_None, error)``."""
    try:
        payload = json.loads(request.body or b'{}')
    except (json.JSONDecodeError, UnicodeDecodeError):
        return None, 'Dữ liệu lịch không hợp lệ'
    if not isinstance(payload, dict):
        return None, 'Dữ liệu lịch không hợp lệ'

    raw = payload.get('schedule') if isinstance(payload.get('schedule'), dict) else payload
    if not _is_truthy_flag(raw.get('enabled')):
        # Tắt lịch: xoá hẳn khỏi metadata để tầng dưới (workspace) được hỏi lại,
        # thay vì để lại một lịch rỗng đang tắt che mất lịch mặc định.
        return None, ''

    schedule = normalize_schedule({
        'enabled': True,
        'timezone': raw.get('timezone') or settings.TIME_ZONE,
        'windows': raw.get('windows'),
        'extra': raw.get('extra'),
    })
    # Lịch bật mà không còn khung giờ nào gần như luôn là gõ nhầm, không phải ý
    # định "đóng cửa cả tuần" — bắt sửa còn hơn để cả tuần chạy chế độ duyệt mà
    # người đặt không hay. Chỉ có khung phát sinh thì hợp lệ: "bình thường người
    # trực, riêng hôm nay cho bot chạy".
    if schedule is None or not (
        any(schedule['windows'][day] for day in SCHEDULE_DAY_KEYS) or schedule.get('extra')
    ):
        return None, 'Lịch phải có ít nhất một khung giờ hợp lệ'
    # Bỏ lặng lẽ một khung phát sinh nhập sai là đúng cái lỗi khiến người đặt
    # tưởng bot sẽ chạy mà nó không chạy — nên báo lại thay vì nuốt.
    from core.bot_schedule import invalid_extra_count
    if invalid_extra_count(raw.get('extra')):
        return None, 'Có khung giờ phát sinh thiếu ngày hoặc giờ — kiểm tra lại'
    return schedule, ''


def _store_schedule(holder, schedule, user):
    metadata = holder.metadata if isinstance(holder.metadata, dict) else {}
    # Đặt hoặc bỏ lịch bằng hộp thoại nghĩa là thôi "Luôn bật": bỏ lịch thì Page
    # quay về lịch mặc định của workspace như hộp thoại vẫn hứa.
    metadata.pop(SCHEDULE_IGNORE_WORKSPACE_KEY, None)
    if schedule is None:
        metadata.pop(SCHEDULE_METADATA_KEY, None)
    else:
        schedule = dict(schedule)
        schedule['updated_at'] = timezone.now().isoformat()
        schedule['updated_by'] = user.pk
        metadata[SCHEDULE_METADATA_KEY] = schedule
    holder.metadata = metadata
    holder.save(update_fields=['metadata'])
    return schedule


@require_http_methods(["POST"])
@login_required
def facebook_page_schedule_update(request, page_id):
    """
    Đặt khung giờ bot tự trả lời cho một Page.

    Ngoài khung giờ, bot không im: AI vẫn soạn câu trả lời và đẩy vào hàng chờ
    duyệt. Kết nối OAuth, token và việc gửi tin thủ công không bị đụng tới.
    """
    page = (
        _facebook_pages_accessible_to(request.user)
        .select_related('company')
        .filter(page_id=str(page_id).strip())
        .first()
    )
    if not page:
        return JsonResponse({'success': False, 'error': 'Không tìm thấy Facebook Page'}, status=404)
    if not _user_can_manage_company_channel(request.user, page.company, 'facebook'):
        return JsonResponse({'success': False, 'error': 'Bạn không có quyền quản lý bot của Page này'}, status=403)

    schedule, error = _parse_schedule_payload(request)
    if error:
        return JsonResponse({'success': False, 'error': error}, status=400)

    # Chọn "Tự đặt giờ" trên thẻ Page: lưu lịch là bật luôn công tắc, để không
    # còn cảnh đặt giờ xong mà bot vẫn tắt.
    turn_on_bot = False
    try:
        turn_on_bot = _is_truthy_flag(json.loads(request.body or b'{}').get('turn_on_bot'))
    except (json.JSONDecodeError, UnicodeDecodeError, AttributeError):
        pass
    if turn_on_bot and schedule is not None:
        _set_page_bot_switch(page, True, request.user)

    schedule = _store_schedule(page, schedule, request.user)
    if schedule is not None and schedule.get('enabled'):
        # Lưu lịch là áp luôn: đang ngoài ca thì tắt, trong ca thì bật.
        apply_bot_schedule_to_switch(page, force=True, user=request.user)
    if turn_on_bot and schedule is not None:
        _resync_page_conversations_to_switches(page)
    status = schedule_status(page=page)

    try:
        from core.admin_models import log_action

        log_action(
            user=request.user,
            action='connection_update',
            description=(
                f'{"Đặt" if schedule else "Bỏ"} khung giờ bot Facebook Page: '
                f'{page.page_name or page.page_id}'
            ),
            company=page.company,
            target_type='FacebookPage',
            target_id=page.pk,
            bot_schedule=schedule,
        )
    except Exception:
        logger.exception('Failed to audit Facebook Page schedule update page_id=%s', page.page_id)

    return JsonResponse({
        'success': True,
        'schedule': status,
        'message': (
            'Đã lưu khung giờ. Ngoài giờ, AI vẫn soạn sẵn câu trả lời chờ bạn duyệt.'
            if schedule
            else 'Đã bỏ khung giờ riêng của Page; Page theo lịch mặc định của workspace.'
        ),
    })


@require_http_methods(["POST"])
@login_required
def facebook_workspace_schedule_update(request):
    """Đặt khung giờ mặc định cho cả workspace; Page có lịch riêng vẫn được ưu tiên."""
    from core.admin_models import get_user_company

    company = get_user_company(request.user)
    if not company:
        return JsonResponse(
            {'success': False, 'error': 'Không xác định được workspace của bạn'},
            status=400,
        )
    if not _user_can_manage_company_channel(request.user, company, 'facebook'):
        return JsonResponse(
            {'success': False, 'error': 'Bạn không có quyền đổi lịch của workspace'},
            status=403,
        )

    schedule, error = _parse_schedule_payload(request)
    if error:
        return JsonResponse({'success': False, 'error': error}, status=400)

    schedule = _store_schedule(company, schedule, request.user)
    status = schedule_status(company=company)

    try:
        from core.admin_models import log_action

        log_action(
            user=request.user,
            action='connection_update',
            description=f'{"Đặt" if schedule else "Bỏ"} khung giờ bot mặc định của workspace',
            company=company,
            target_type='Company',
            target_id=company.pk,
            bot_schedule=schedule,
        )
    except Exception:
        logger.exception('Failed to audit workspace schedule update company_id=%s', company.pk)

    return JsonResponse({
        'success': True,
        'schedule': status,
        'message': (
            'Đã lưu khung giờ mặc định cho workspace.'
            if schedule
            else 'Đã bỏ khung giờ mặc định; các Page không có lịch riêng sẽ chạy không giới hạn giờ.'
        ),
    })


# ============================================================================
# Facebook Messages View
# ============================================================================

@require_http_methods(["GET"])
@login_required
def facebook_messages(request):
    """
    View to display Facebook conversations and messages
    URL: /facebook/messages/
    """
    from django.core.paginator import Paginator
    from core.models import Conversation, Message
    
    try:
        # Get query parameters
        query = request.GET.get('q', '').strip()
        page_id_filter = request.GET.get('page_id', '').strip()
        page_num = request.GET.get('page', 1)
        
        facebook_pages = list(
            _facebook_pages_accessible_to(request.user).filter(is_active=True).order_by('-created_at')
        )
        accessible_page_ids = [page.page_id for page in facebook_pages]

        conversations = Conversation.objects.filter(channel='facebook')
        if accessible_page_ids:
            conversations = conversations.filter(metadata__page_id__in=accessible_page_ids)
        else:
            conversations = conversations.none()
        conversations = conversations.order_by('-last_message_at')
        
        # Search filter
        if query:
            conversations = conversations.filter(
                Q(session_id__icontains=query) |
                Q(user_id__icontains=query) |
                Q(metadata__page_name__icontains=query)
            )
        
        # Filter by Page ID - handle both string and number formats
        # Note: Don't use contains lookup as it's not supported on all database backends
        if page_id_filter:
            if page_id_filter not in accessible_page_ids:
                conversations = conversations.none()
            else:
                conversations = conversations.filter(metadata__page_id=page_id_filter)
    except Exception as e:
        logger.error(f"Error in facebook_messages view: {e}")
        logger.error(traceback.format_exc())
        from django.contrib import messages
        messages.error(request, f'Lỗi khi tải dữ liệu: {str(e)}')
        facebook_pages = []
        conversations = Conversation.objects.none()
        query = ''
        page_id_filter = ''
        page_num = 1
    
    # Paginate first (before adding extra attributes)
    paginator = Paginator(conversations, 20)
    page_obj = paginator.get_page(page_num)
    
    # Get latest message for each conversation in current page
    session_ids_for_page = [conv.session_id for conv in page_obj]
    
    # Get all latest messages for conversations in current page (optimize query)
    latest_messages = {}
    if session_ids_for_page:
        from django.db.models import Max
        latest_msg_times = Message.objects.filter(
            session_id__in=session_ids_for_page
        ).values('session_id').annotate(
            max_ts=Max('ts')
        )
        
        for item in latest_msg_times:
            latest_msg = Message.objects.filter(
                session_id=item['session_id'],
                ts=item['max_ts']
            ).first()
            if latest_msg:
                latest_messages[item['session_id']] = latest_msg
    
    # Get message counts for conversations in current page
    message_counts = {}
    if session_ids_for_page:
        from django.db.models import Count
        counts = Message.objects.filter(
            session_id__in=session_ids_for_page
        ).values('session_id').annotate(
            count=Count('id')
        )
        message_counts = {item['session_id']: item['count'] for item in counts}
    
    # Add attributes to conversations in current page
    for conv in page_obj:
        conv.latest_message = latest_messages.get(conv.session_id)
        conv.message_count = message_counts.get(conv.session_id, 0)
        
        # Ensure metadata is a dict (not None)
        if conv.metadata is None:
            conv.metadata = {}
    
    # Get stats
    try:
        total_conversations = conversations.count()
        total_messages = Message.objects.filter(
            session_id__in=conversations.values_list('session_id', flat=True)
        ).count()
    except Exception as e:
        logger.error(f"Error getting stats: {e}")
        total_conversations = 0
        total_messages = 0
    
    context = {
        'page_obj': page_obj,
        'query': query,
        'page_id_filter': page_id_filter,
        'facebook_pages': facebook_pages,
        'total_conversations': total_conversations,
        'total_messages': total_messages,
    }
    
    return render(request, 'core/facebook_messages.html', context)


@require_http_methods(["GET"])
@login_required
def facebook_page_conversations(request, page_id):
    """
    View to display conversations for a specific Facebook Page
    URL: /facebook/pages/<page_id>/conversations/
    """
    from django.core.paginator import Paginator
    from django.shortcuts import get_object_or_404
    from core.models import Conversation, Message
    
    # Get Facebook Page - scoped to the current user's Page/company permissions.
    facebook_page = _facebook_pages_accessible_to(request.user).filter(page_id=page_id, is_active=True).first()
    if not facebook_page:
        from django.http import Http404
        raise Http404("Facebook Page not found")
    
    # Get query parameters
    query = request.GET.get('q', '').strip()
    page_num = request.GET.get('page', 1)
    mode_filter = request.GET.get('mode', '').strip()
    
    # Get conversations for this page
    # Note: Don't use contains lookup as it's not supported on all database backends
    # Try both string and integer formats for page_id
    all_facebook_convs = Conversation.objects.filter(channel='facebook').order_by('-last_message_at')
    
    # Filter by page_id - try both database filter and Python filter
    filtered_convs = []
    for conv in all_facebook_convs:
        metadata = conv.metadata or {}
        conv_page_id = metadata.get('page_id')
        
        # Compare as strings to handle both string and integer formats
        if conv_page_id and str(conv_page_id) == str(page_id):
            filtered_convs.append(conv.id)
    
    # If we found conversations, use them
    if filtered_convs:
        conversations = Conversation.objects.filter(id__in=filtered_convs).order_by('-last_message_at')
    else:
        # No conversations found - return empty queryset
        conversations = Conversation.objects.none()
    
    # Search filter
    if query:
        conversations = conversations.filter(
            Q(session_id__icontains=query) |
            Q(user_id__icontains=query) |
            Q(metadata__user_name__icontains=query) |
            Q(metadata__customer_name__icontains=query)
        )
    
    # Mode filter
    if mode_filter:
        conversations = conversations.filter(mode=mode_filter)
    
    # Paginate first (before adding extra attributes)
    paginator = Paginator(conversations, 30)
    page_obj = paginator.get_page(page_num)
    
    # Get latest message and stats for each conversation in current page
    session_ids_for_page = [conv.session_id for conv in page_obj]
    
    # Get all latest messages for conversations in current page (optimize query)
    latest_messages = {}
    if session_ids_for_page:
        from django.db.models import Max
        latest_msg_times = Message.objects.filter(
            session_id__in=session_ids_for_page
        ).values('session_id').annotate(
            max_ts=Max('ts')
        )
        
        for item in latest_msg_times:
            latest_msg = Message.objects.filter(
                session_id=item['session_id'],
                ts=item['max_ts']
            ).first()
            if latest_msg:
                latest_messages[item['session_id']] = latest_msg
    
    # Get message counts for conversations in current page
    message_counts = {}
    if session_ids_for_page:
        from django.db.models import Count
        counts = Message.objects.filter(
            session_id__in=session_ids_for_page
        ).values('session_id').annotate(
            count=Count('id')
        )
        message_counts = {item['session_id']: item['count'] for item in counts}
    
    # Add attributes to conversations in current page
    for conv in page_obj:
        conv.latest_message = latest_messages.get(conv.session_id)
        conv.message_count = message_counts.get(conv.session_id, 0)
        
        # Ensure metadata is a dict (not None)
        if conv.metadata is None:
            conv.metadata = {}
        
        # Get display name
        metadata = conv.metadata or {}
        conv.display_name = (
            metadata.get('user_name') or
            metadata.get('customer_name') or
            f"User {conv.user_id[:8]}" if conv.user_id else conv.session_id
        )
        conv.initials = ''.join(part[0] for part in conv.display_name.split()[:2]).upper() if conv.display_name else 'U'
    
    # Get stats for this page (evaluate queryset once)
    conversations_list = list(conversations)
    total_conversations = len(conversations_list)
    
    session_ids = [conv.session_id for conv in conversations_list]
    total_messages = Message.objects.filter(session_id__in=session_ids).count() if session_ids else 0
    
    active_conversations = sum(1 for conv in conversations_list if conv.closed_at is None)
    bot_mode_conversations = sum(1 for conv in conversations_list if conv.mode == 'bot')
    human_mode_conversations = sum(1 for conv in conversations_list if conv.mode == 'human')
    
    # Get all Facebook Pages for navigation
    all_pages = _facebook_pages_accessible_to(request.user).filter(is_active=True).order_by('-created_at')
    
    # Debug: Log info about conversations
    logger.info(f"Page {page_id} ({facebook_page.page_name}): Found {total_conversations} conversations, {total_messages} messages")
    if total_conversations == 0:
        # Check if there are any Facebook conversations at all
        all_facebook_count = Conversation.objects.filter(channel='facebook').count()
        logger.info(f"Total Facebook conversations in DB: {all_facebook_count}")
        if all_facebook_count > 0:
            # Sample some conversations to see their metadata
            sample_convs = Conversation.objects.filter(channel='facebook')[:10]
            logger.info(f"Sample conversations metadata (showing page_id distribution):")
            page_id_counts = {}
            for conv in sample_convs:
                metadata = conv.metadata or {}
                conv_page_id = metadata.get('page_id')
                if conv_page_id:
                    page_id_counts[str(conv_page_id)] = page_id_counts.get(str(conv_page_id), 0) + 1
                logger.info(f"  - session_id={conv.session_id}, page_id={conv_page_id}, page_name={metadata.get('page_name', 'N/A')}")
            
            if page_id_counts:
                logger.info(f"Page ID distribution in conversations: {page_id_counts}")
                logger.info(f"âš ï¸ No conversations found for page_id={page_id}, but found conversations for other pages: {list(page_id_counts.keys())}")
    
    context = {
        'facebook_page': facebook_page,
        'page_obj': page_obj,
        'query': query,
        'mode_filter': mode_filter,
        'total_conversations': total_conversations,
        'total_messages': total_messages,
        'active_conversations': active_conversations,
        'bot_mode_conversations': bot_mode_conversations,
        'human_mode_conversations': human_mode_conversations,
        'all_pages': all_pages,
    }
    
    return render(request, 'core/facebook_page_conversations.html', context)


@require_http_methods(["GET"])
@login_required
def facebook_webhook_debug(request):
    """
    Debug page to check Facebook webhook status and Flowise connection
    URL: /facebook/webhook/debug/
    """
    from django.conf import settings
    
    # Test Flowise connection
    flowise_test_result = None
    try:
        flowise_url = getattr(settings, 'FLOWISE_API_BASE', '').strip()
        flow_id = getattr(settings, 'FLOWISE_FLOW_ID', '').strip()
        api_token = getattr(settings, 'FLOWISE_API_TOKEN', '').strip()
        if not (flowise_url and flow_id and api_token):
            raise ValueError('Flowise configuration is incomplete')
        
        url = f"{flowise_url.rstrip('/')}/{flow_id}"
        headers = {
            'Content-Type': 'application/json',
            'Accept': 'application/json',
            'Authorization': f'Bearer {api_token}'
        }
        
        
        payload = {
            'question': 'test',
            'overrideConfig': {
                'sessionId': 'test-session-debug'
            }
        }
        
        response = requests.post(url, json=payload, headers=headers, timeout=10)
        flowise_test_result = {
            'status_code': response.status_code,
            'success': response.status_code == 200,
            'response': response.text[:500] if response.text else 'No response'
        }
    except Exception as e:
        flowise_test_result = {
            'success': False,
            'error': str(e)
        }
    
    context = {
        'facebook_pages': _facebook_pages_accessible_to(request.user).filter(is_active=True).order_by('-created_at'),
        'flowise_url': getattr(settings, 'FLOWISE_API_BASE', '') or '(not configured)',
        'flow_id': getattr(settings, 'FLOWISE_FLOW_ID', '') or '(not configured)',
        'webhook_verify_token': 'configured' if getattr(settings, 'FACEBOOK_WEBHOOK_VERIFY_TOKEN', '') else 'not configured',
        'flowise_test_result': flowise_test_result,
    }
    
    return render(request, 'core/facebook_webhook_debug.html', context)


# ============================================================================
# Helper Functions
# ============================================================================

def get_active_facebook_page(page_id_from_event=None, page_id=None):
    """
    Pick the best matching active FacebookPage, preferring current app_id.
    """
    queryset = FacebookPage.objects.filter(is_active=True)

    if page_id_from_event:
        queryset = queryset.filter(page_id=str(page_id_from_event).strip())
    elif page_id:
        queryset = queryset.filter(page_id=str(page_id).strip())

    preferred_app_id = getattr(settings, 'FACEBOOK_APP_ID', '').strip()
    if preferred_app_id:
        page = queryset.filter(app_id=preferred_app_id).order_by('-updated_at').first()
        if page:
            return page
        logger.warning(
            "No active FacebookPage for page_id=%s with app_id=%s; falling back to any active Page",
            page_id_from_event or page_id or 'N/A',
            preferred_app_id
        )

    return queryset.order_by('-updated_at').first()


def get_facebook_user_profile(page, psid):
    """
    Get Facebook user profile from Graph API
    
    Args:
        page: FacebookPage instance
        psid: Page-scoped user ID
        
    Returns:
        dict: User profile data or None if error
    
    Note:
        Cáº§n permission 'pages_read_engagement' trong Facebook App Ä‘á»ƒ láº¥y user profile.
        Náº¿u gáº·p lỗi (#3) Application does not have the capability, cáº§n:
        1. VÃ o Facebook App Dashboard â†’ App Review â†’ Permissions and Features
        2. Request permission 'pages_read_engagement' (Standard Access)
        3. Xem thÃªm: FACEBOOK_PERMISSIONS_SETUP.md
        
        Workaround: Avatar sáº½ tá»± Ä‘á»™ng Ä‘Æ°á»£c láº¥y qua webhook khi user gá»­i tin nháº¯n
        (khÃ´ng cáº§n permission Ä‘áº·c biá»‡t cho webhook).
    """
    try:
        # Validate PSID - bá» qua test data vÃ  PSID khÃ´ng há»£p lá»‡
        if not psid or not isinstance(psid, str):
            return None
        
        # Bá» qua test data
        test_psids = ['fb_user_123', 'user123', 'user456', 'user789', 'test_user', 'demo_user']
        if psid.lower() in [t.lower() for t in test_psids]:
            logger.debug(f"Skipping test PSID: {psid}")
            return None
        
        # PSID há»£p lá»‡ thưá»ng lÃ  sá»‘ dÃ i (Ã­t nháº¥t 10 chá»¯ sá»‘)
        # Bá» qua náº¿u quÃ¡ ngáº¯n hoáº·c khÃ´ng pháº£i sá»‘
        if len(psid) < 10 or not psid.isdigit():
            logger.debug(f"Skipping invalid PSID format: {psid}")
            return None
        
        token = page.get_valid_token()
        if not token:
            logger.debug(f"No valid token to get user profile for {psid}")
            return None
        
        url = facebook_graph_url(psid)
        params = {
            'fields': 'name,profile_pic',
            'access_token': token
        }
        
        logger.debug("Fetching profile for PSID %s (page_id=%s app_id=%s)", psid, page.page_id, page.app_id)
        response = requests.get(url, params=params, timeout=10)
        
        if response.status_code == 200:
            data = response.json()
            logger.info(f"âœ… Profile fetched for PSID {psid}: name={data.get('name', 'N/A')}")
            
            # Xá»­ lÃ½ profile_pic - cÃ³ thá»ƒ lÃ  string URL hoáº·c object vá»›i data.url
            profile_pic = data.get('profile_pic', '')
            if isinstance(profile_pic, dict):
                # Náº¿u lÃ  object, láº¥y URL tá»« data.url
                profile_pic = profile_pic.get('data', {}).get('url', '') or profile_pic.get('url', '')
            
            return {
                'name': data.get('name', ''),
                'profile_pic': profile_pic
            }
        else:
            # Chá»‰ log warning cho lỗi permission hoáº·c lỗi thá»±c sá»±, khÃ´ng log cho test data
            try:
                error_data = response.json()
                error_msg = error_data.get('error', {}).get('message', '')
                error_code = error_data.get('error', {}).get('code', '')
                
                # Kiá»ƒm tra lỗi permission (#3) - Application does not have the capability
                if error_code == 3 or 'does not have the capability' in error_msg.lower():
                    logger.warning(
                        "âš ï¸ PERMISSION ISSUE - psid=%s page_id=%s: %s. "
                        "Token cÃ³ thá»ƒ Ä‘Æ°á»£c táº¡o trÆ°á»›c khi permission 'pages_read_engagement' Ä‘Æ°á»£c approve. "
                        "Cáº§n re-authenticate OAuth Ä‘á»ƒ token má»›i cÃ³ permission nÃ y. "
                        "Xem: /facebook/pages/ Ä‘á»ƒ káº¿t ná»‘i láº¡i.",
                        psid,
                        page.page_id,
                        error_msg[:100]
                    )
                    # Return None Ä‘á»ƒ webhook biáº¿t lÃ  lỗi permission
                    return None
                # Bá» qua má»™t sá»‘ lỗi phá»• biáº¿n (object khÃ´ng tá»“n táº¡i, permission, etc.)
                elif error_code in [100, 803] or 'does not exist' in error_msg.lower() or 'missing permission' in error_msg.lower():
                    logger.debug(f"Profile not available for PSID {psid}: {error_msg[:100]}")
                else:
                    logger.warning(
                        "Failed to get user profile for psid=%s page_id=%s app_id=%s: %s - %s",
                        psid,
                        page.page_id,
                        page.app_id,
                        response.status_code,
                        error_msg[:200]
                    )
            except:
                logger.debug(f"Failed to get user profile for PSID {psid}: HTTP {response.status_code}")
            return None
    except Exception as e:
        logger.debug(f"Error getting Facebook user profile for {psid}: {str(e)}")
        return None


def get_customer_context(conversation):
    """
    Láº¥y thÃ´ng tin khÃ¡ch hÃ ng tá»« CSDL Ä‘á»ƒ gá»­i lÃ m context cho Flowise
    
    Args:
        conversation: Conversation instance
        
    Returns:
        dict: Customer context data vá»›i cÃ¡c thÃ´ng tin:
            - customer_exists: True/False
            - name: TÃªn khÃ¡ch hÃ ng
            - phone: Sá»‘ Ä‘iá»‡n thoáº¡i
            - products_latest: Sáº£n pháº©m quan tÃ¢m má»›i nháº¥t
            - products_list: Danh sÃ¡ch sáº£n pháº©m quan tÃ¢m
            - products_interested: Chi tiáº¿t sáº£n pháº©m quan tÃ¢m tá»« CustomerProductInterest
    """
    try:
        from .models import Customer

        metadata = conversation.metadata if isinstance(conversation.metadata, dict) else {}
        facebook_name = str(
            metadata.get('user_name')
            or metadata.get('customer_name')
            or ''
        ).strip()
        
        # TÃ¬m customer profile tá»« conversation
        try:
            customer = conversation.customer_profile
            customer_exists = True
            
            # Láº¥y danh sÃ¡ch sáº£n pháº©m quan tÃ¢m chi tiáº¿t
            products_interested = []
            try:
                interests = customer.get_interested_products()
                for interest in interests[:10]:  # Giá»›i háº¡n 10 sáº£n pháº©m Ä‘á»ƒ trÃ¡nh payload quÃ¡ lá»›n
                    product_info = {
                        'product_name': interest.product.base_name if interest.product else '',
                        'interest_level': interest.get_interest_level_display(),
                        'mentioned_at': interest.mentioned_at.strftime('%Y-%m-%d %H:%M') if interest.mentioned_at else '',
                    }
                    if interest.config_interested:
                        product_info['config'] = interest.config_interested.ten_san_pham
                    products_interested.append(product_info)
            except Exception as e:
                logger.warning(f"Failed to get interested products: {str(e)}")
                products_interested = []
            
            context = {
                'customer_exists': True,
                'name': customer.name or facebook_name,
                'phone': customer.phone or '',
                'products_latest': customer.products_latest or '',
                'products_list': customer.products_list or [],
                'products_interested': products_interested,
            }
            
            print(f"âœ… Customer context: {context}")
            
        except Customer.DoesNotExist:
            # Customer chưa cÃ³ trong CSDL
            customer_exists = False
            context = {
                'customer_exists': False,
                'name': facebook_name,
                'phone': '',
                'products_latest': '',
                'products_list': [],
                'products_interested': [],
            }
            logger.info(f"â„¹ï¸ Customer not found in database for session: {conversation.session_id}")
            print(f"â„¹ï¸ New customer - no existing data")
        
        return context
        
    except Exception as e:
        logger.error(f"âŒ Error getting customer context: {str(e)}", exc_info=True)
        print(f"âŒ Error getting customer context: {str(e)}")
        # Return empty context on error
        return {
            'customer_exists': False,
            'name': '',
            'phone': '',
            'products_latest': '',
            'products_list': [],
            'products_interested': [],
        }


# ============================================================================
# OAuth Views
# ============================================================================

@login_required
@require_http_methods(["GET"])
def facebook_oauth_list_apps(request):
    """
    Get list of Facebook apps with App ID and App Secret for dropdown
    GET /facebook/oauth/apps/
    """
    try:
        pages = _facebook_pages_accessible_to(request.user).filter(
            app_id__isnull=False
        ).exclude(
            app_id=''
        ).exclude(
            app_secret=''
        ).values('id', 'app_id', 'page_name', 'page_id').order_by('app_id', '-created_at')
        
        apps = []
        seen_app_ids = set()
        
        for page in pages:
            app_id = page['app_id']
            if app_id not in seen_app_ids:
                seen_app_ids.add(app_id)
                apps.append({
                    'app_id': app_id,
                    'has_app_secret': True,
                    'target_id': str(page['id']),
                    'page_name': page.get('page_name', ''),
                    'page_id': page.get('page_id', ''),
                    'display_name': f"{page.get('page_name', 'Page')} ({app_id[:10]}...)" if page.get('page_name') else f"App {app_id[:10]}..."
                })
        
        return JsonResponse({
            'success': True,
            'apps': apps
        })
    except Exception as e:
        logger.error(f'Error listing apps: {str(e)}', exc_info=True)
        return JsonResponse({
            'success': False,
            'error': str(e)
        }, status=500)


@require_http_methods(["GET"])
@login_required
def facebook_oauth_start(request):
    """
    Start OAuth flow for Facebook Page
    """
    requested_app_id = (request.GET.get('app_id') or '').strip()
    session_app_id = (request.session.get('facebook_app_id') or '').strip()
    settings_app_id = (getattr(settings, 'FACEBOOK_APP_ID', '') or '').strip()
    settings_app_secret = (getattr(settings, 'FACEBOOK_APP_SECRET', '') or '').strip()
    app_id = requested_app_id or session_app_id or settings_app_id
    if requested_app_id:
        app_secret = (
            (request.session.get('facebook_app_secret') or '').strip()
            if session_app_id == requested_app_id
            else ''
        )
        if not app_secret and settings_app_id == requested_app_id:
            app_secret = settings_app_secret
    else:
        app_secret = (request.session.get('facebook_app_secret') or '').strip() or settings_app_secret
    target_page_id = (request.GET.get('page_id') or '').strip()
    target_record_id = (request.GET.get('target_id') or '').strip()
    target_company_id = (request.GET.get('company_id') or '').strip()
    target_page = None
    target_company = None

    if target_company_id:
        target_company, company_error = _resolve_oauth_target_company(
            request.user,
            target_company_id,
            channel='facebook',
        )
        if company_error:
            return JsonResponse({
                'error': 'Invalid company_id',
                'message': company_error,
            }, status=403)

    if target_record_id:
        try:
            target_page = _facebook_pages_accessible_to(request.user).only('id', 'app_id', 'app_secret').get(
                id=UUID(str(target_record_id))
            )
            app_id = app_id or target_page.app_id
            app_secret = app_secret or target_page.app_secret
        except (ValueError, TypeError, FacebookPage.DoesNotExist):
            logger.warning(
                'OAuth start target record not found or invalid: target_id=%s',
                target_record_id,
            )
    
    if not app_id or not app_secret:
        try:
            page = _credential_pages_queryset(app_id).filter(
                id__in=_facebook_pages_accessible_to(request.user).values('id')
            ).order_by('-updated_at').first()
            if page:
                app_id = page.app_id
                app_secret = page.app_secret
        except Exception as exc:
            logger.warning("OAuth start fallback page lookup failed: %s", exc)

    if (not app_id or not app_secret) and target_company:
        try:
            page = _credential_pages_queryset(app_id).filter(
                company=target_company
            ).order_by('-updated_at').first()
            if page:
                app_id = page.app_id
                app_secret = page.app_secret
        except Exception as exc:
            logger.warning("OAuth start target company credential lookup failed: %s", exc)

    if (not app_id or not app_secret) and target_company:
        try:
            page = _credential_pages_queryset(app_id).order_by('-updated_at').first()
            if page:
                app_id = page.app_id
                app_secret = page.app_secret
                logger.info(
                    'Using existing Facebook App credentials as OAuth seed for company_id=%s app_id=%s',
                    target_company_id,
                    app_id,
                )
        except Exception as exc:
            logger.warning("OAuth start global credential lookup failed: %s", exc)
    
    if not app_id or not app_secret:
        return JsonResponse({
            'error': 'Missing app_id or app_secret'
        }, status=400)
    
    app_id = str(app_id).strip()
    app_secret = str(app_secret).strip()
    
    request.session['facebook_app_id'] = app_id
    request.session['facebook_app_secret'] = app_secret
    if target_page_id:
        request.session['facebook_target_page_id'] = target_page_id
    else:
        request.session.pop('facebook_target_page_id', None)
    if target_record_id:
        request.session['facebook_target_record_id'] = target_record_id
    else:
        request.session.pop('facebook_target_record_id', None)
    if target_company_id:
        request.session['facebook_target_company_id'] = target_company_id
    else:
        request.session.pop('facebook_target_company_id', None)
    
    oauth_client = FacebookOAuthClient(app_id, app_secret)
    auth_url, state = oauth_client.get_authorization_url()
    
    request.session['facebook_oauth_state'] = state
    
    return redirect(auth_url)


@require_http_methods(["GET"])
@login_required
def facebook_oauth_connect(request):
    """
    Simple endpoint to connect Facebook Page
    """
    query_string = request.META.get('QUERY_STRING', '')
    url = '/facebook/oauth/start/'
    if query_string:
        url = f'{url}?{query_string}'
    return redirect(url)


@csrf_exempt
@require_http_methods(["POST"])
def facebook_data_deletion_callback(request):
    """
    Meta user data deletion callback.

    Meta sends a signed_request form field. We validate it with the Facebook app
    secret, delete locally stored Facebook data that matches the user id, then
    return the confirmation payload Meta expects.
    """
    try:
        signed_request = request.POST.get('signed_request', '')
        payload = _parse_facebook_signed_request(signed_request)
        facebook_user_id = str(payload.get('user_id') or '').strip()
        if not facebook_user_id:
            return JsonResponse({'error': 'Missing user_id'}, status=400)

        _delete_facebook_user_data(facebook_user_id)
        confirmation_code = _facebook_data_deletion_code(facebook_user_id)
        return JsonResponse({
            'url': _facebook_data_deletion_status_url(request, confirmation_code),
            'confirmation_code': confirmation_code,
        })
    except ValueError as exc:
        logger.warning("Invalid Facebook data deletion callback: %s", exc)
        return JsonResponse({'error': str(exc)}, status=400)
    except Exception as exc:
        logger.error("Facebook data deletion callback failed: %s", exc, exc_info=True)
        return JsonResponse({'error': 'Unable to process data deletion request'}, status=500)


@require_http_methods(["GET"])
def facebook_data_deletion_status(request, confirmation_code):
    return JsonResponse({
        'status': 'completed',
        'confirmation_code': confirmation_code,
    })


@require_http_methods(["GET"])
@login_required
def facebook_oauth_callback(request):
    """
    OAuth callback endpoint
    """
    try:
        code = request.GET.get('code')
        state = request.GET.get('state')
        error = request.GET.get('error')
        
        if error:
            logger.error(f'OAuth error from Facebook: {error}')
            return render(request, 'core/facebook_oauth_result.html', {
                'success': False,
                'error': error
            })
        
        if not code:
            return render(request, 'core/facebook_oauth_result.html', {
                'success': False,
                'error': 'No authorization code received'
            })

        expected_state = request.session.get('facebook_oauth_state')
        if not expected_state or state != expected_state:
            logger.warning('Facebook OAuth callback rejected because state did not match')
            return render(request, 'core/facebook_oauth_result.html', {
                'success': False,
                'error': 'Invalid OAuth state'
            })
        
        app_id = request.session.get('facebook_app_id')
        app_secret = request.session.get('facebook_app_secret')
        target_page_id = request.session.get('facebook_target_page_id')
        target_record_id = request.session.get('facebook_target_record_id')
        target_company_id = request.session.get('facebook_target_company_id')
        target_page = None
        target_company = None
        target_user = request.user if request.user.is_authenticated else None
        
        if not app_id or not app_secret:
            return render(request, 'core/facebook_oauth_result.html', {
                'success': False,
                'error': 'Missing app credentials in session'
            })

        if target_record_id:
            try:
                target_page = _facebook_pages_accessible_to(request.user).select_related('company', 'user').get(
                    id=UUID(str(target_record_id))
                )
                target_page_id = target_page.page_id
                target_company = target_page.company
                target_user = target_page.user or target_user
            except (ValueError, TypeError, FacebookPage.DoesNotExist):
                logger.warning(
                    'OAuth callback target record not found or invalid: target_id=%s',
                    target_record_id,
                )
        elif target_company_id:
            target_company, company_error = _resolve_oauth_target_company(
                request.user,
                target_company_id,
                channel='facebook',
            )
            if company_error:
                logger.warning(
                    'OAuth callback target company not found or not allowed: company_id=%s error=%s',
                    target_company_id,
                    company_error,
                )
                return render(request, 'core/facebook_oauth_result.html', {
                    'success': False,
                    'error': company_error,
                })
        
        page, error_msg = create_or_update_page_from_oauth(
            app_id, app_secret, code,
            page_id=target_page_id or None,
            user=target_user,
            company=target_company,
        )
        
        if page:
            return render(request, 'core/facebook_oauth_result.html', {
                'success': True,
                'page': page
            })
        else:
            return render(request, 'core/facebook_oauth_result.html', {
                'success': False,
                'error': error_msg or 'Failed to connect page'
            })
    except Exception as e:
        logger.error(f'Error in OAuth callback: {str(e)}', exc_info=True)
        return render(request, 'core/facebook_oauth_result.html', {
            'success': False,
            'error': str(e)
        })
    finally:
        request.session.pop('facebook_oauth_state', None)
        request.session.pop('facebook_target_page_id', None)
        request.session.pop('facebook_target_record_id', None)
        request.session.pop('facebook_target_company_id', None)


@login_required
@require_http_methods(["POST"])
def facebook_sync_profiles(request):
    """
    Sync user profiles for all Facebook conversations
    POST /facebook/sync-profiles/
    """
    try:
        force = request.GET.get('force', 'false').lower() == 'true'
        session_id = request.GET.get('session_id', '').strip()
        try:
            limit = int(request.GET.get('limit', 50))
        except (TypeError, ValueError):
            limit = 50

        conversations = Conversation.objects.filter(
            session_id__startswith='facebook:'
        )
        if session_id:
            conversations = conversations.filter(session_id=session_id)
        
        updated = 0
        failed = 0
        
        active_pages = _facebook_pages_accessible_to(request.user).filter(is_active=True)
        preferred_app_id = getattr(settings, 'FACEBOOK_APP_ID', '').strip()
        if preferred_app_id:
            pages_for_app = active_pages.filter(app_id=preferred_app_id)
            if pages_for_app.exists():
                active_pages = pages_for_app
        default_page = active_pages.first() if active_pages.count() == 1 else None
        
        if not active_pages.exists():
            return JsonResponse({
                'success': False,
                'error': 'No active Facebook Pages found'
            }, status=400)
        
        for conv in conversations[:limit]:  # Limit sync size
            try:
                psid = conv.user_id
                if not psid:
                    continue
                
                metadata = conv.metadata or {}
                if not force and metadata.get('user_avatar') and metadata.get('user_name'):
                    continue

                page_id = metadata.get('page_id')
                pages_to_try = []
                if page_id:
                    page = active_pages.filter(page_id=page_id).first()
                    if page:
                        pages_to_try = [page]
                elif default_page:
                    pages_to_try = [default_page]
                else:
                    pages_to_try = list(active_pages)

                if not pages_to_try:
                    failed += 1
                    continue

                user_profile = None
                matched_page = None
                for page in pages_to_try:
                    user_profile = get_facebook_user_profile(page, psid)
                    if user_profile:
                        matched_page = page
                        break

                if user_profile and matched_page:
                    metadata.update({
                        'user_avatar': user_profile.get('profile_pic', ''),
                        'user_name': user_profile.get('name', ''),
                        'page_id': matched_page.page_id,
                        'page_name': matched_page.page_name,
                    })
                    conv.metadata = metadata
                    conv.save()
                    updated += 1
                else:
                    failed += 1
            except Exception as e:
                logger.warning(f"Error syncing profile: {str(e)}")
                failed += 1
        
        return JsonResponse({
            'success': True,
            'message': f'Synced {updated} profiles, {failed} failed',
            'data': {
                'updated': updated,
                'failed': failed
            }
        })
    except Exception as e:
        logger.error(f"Error syncing profiles: {str(e)}", exc_info=True)
        return JsonResponse({
            'success': False,
            'error': str(e)
        }, status=500)


@login_required
@require_http_methods(["POST"])
def facebook_sync_conversations(request):
    """
    Sync Facebook conversations and messages from Graph API
    POST /facebook/sync-conversations/
    Body: {"page_id": "...", "limit": 25, "messages_limit": 50, "since": "...", "sync_profiles": false}
    """
    try:
        payload = json.loads(request.body) if request.body else {}
    except json.JSONDecodeError:
        return JsonResponse({'success': False, 'error': 'Invalid JSON'}, status=400)

    page_id = payload.get('page_id') or request.GET.get('page_id')
    limit = payload.get('limit') or request.GET.get('limit') or 25
    messages_limit = payload.get('messages_limit') or request.GET.get('messages_limit') or 50
    since = payload.get('since') or request.GET.get('since')
    sync_profiles = str(payload.get('sync_profiles') or request.GET.get('sync_profiles') or 'false').lower() == 'true'

    try:
        limit = int(limit)
    except (TypeError, ValueError):
        limit = 25
    try:
        messages_limit = int(messages_limit)
    except (TypeError, ValueError):
        messages_limit = 50

    limit = max(1, min(limit, 200))
    messages_limit = max(1, min(messages_limit, 200))

    since_ts = None
    if since:
        since_value = str(since).strip()
        if since_value.isdigit():
            since_ts = int(since_value)
        else:
            for fmt in ("%Y-%m-%dT%H:%M:%S%z", "%Y-%m-%dT%H:%M:%S"):
                try:
                    parsed = datetime.strptime(since_value, fmt)
                    if parsed.tzinfo is None:
                        parsed = timezone.make_aware(parsed, timezone.get_current_timezone())
                    since_ts = int(parsed.timestamp())
                    break
                except ValueError:
                    continue

    pages = _facebook_pages_accessible_to(request.user).filter(is_active=True)
    if page_id:
        pages = pages.filter(page_id=str(page_id).strip())

    preferred_app_id = getattr(settings, 'FACEBOOK_APP_ID', '').strip()
    if preferred_app_id:
        pages_for_app = pages.filter(app_id=preferred_app_id)
        if pages_for_app.exists():
            pages = pages_for_app
        elif page_id:
            return JsonResponse({
                'success': False,
                'error': f'No active Facebook Page for app_id {preferred_app_id}'
            }, status=404)
        else:
            logger.warning(
                "No active FacebookPage with app_id=%s; falling back to all active Pages",
                preferred_app_id
            )

    if not pages.exists():
        return JsonResponse({'success': False, 'error': 'No active Facebook Pages found'}, status=404)

    def fetch_paginated(url, params, max_items):
        items = []
        next_url = url
        next_params = params
        while next_url and len(items) < max_items:
            response = requests.get(next_url, params=next_params, timeout=15)
            if response.status_code != 200:
                raise ValueError(f"HTTP {response.status_code}: {response.text[:200]}")
            data = response.json()
            batch = data.get('data', [])
            if isinstance(batch, list) and batch:
                remaining = max_items - len(items)
                items.extend(batch[:remaining])
            next_url = data.get('paging', {}).get('next')
            next_params = None
        return items

    def parse_fb_time(value):
        if not value:
            return None
        try:
            parsed = datetime.strptime(value, "%Y-%m-%dT%H:%M:%S%z")
            return parsed.astimezone(timezone.get_current_timezone())
        except ValueError:
            return None

    results = []
    for page in pages:
        page_result = {
            'page_id': page.page_id,
            'page_name': page.page_name,
            'conversations_fetched': 0,
            'conversations_upserted': 0,
            'messages_saved': 0,
            'messages_skipped': 0,
            'errors': [],
        }

        token = page.get_valid_token()
        if not token:
            page_result['errors'].append('No valid page access token')
            results.append(page_result)
            continue

        conv_url = facebook_graph_url(f"{page.page_id}/conversations")
        conv_params = {
            'access_token': token,
            'limit': limit,
            'fields': 'participants,updated_time,unread_count,link'
        }
        if since_ts:
            conv_params['since'] = since_ts

        try:
            conversations = fetch_paginated(conv_url, conv_params, limit)
        except Exception as e:
            page_result['errors'].append(str(e))
            results.append(page_result)
            continue

        page_result['conversations_fetched'] = len(conversations)

        for conv in conversations:
            conv_id = conv.get('id')
            participants = conv.get('participants', {}).get('data', [])
            user_participant = None

            for participant in participants:
                participant_id = participant.get('id')
                if participant_id and str(participant_id) != str(page.page_id):
                    user_participant = participant
                    break

            if not user_participant:
                continue

            psid = user_participant.get('id')
            if not psid:
                continue

            session_id = f"facebook:{psid}"
            conversation, created = Conversation.objects.get_or_create(
                session_id=session_id,
                defaults={
                    'company': page.company,
                    'channel': 'facebook',
                    'user_id': psid,
                    'mode': _default_facebook_conversation_mode(page=page),
                    'metadata': {
                        'page_id': page.page_id,
                        'page_name': page.page_name,
                        'fb_conversation_id': conv_id,
                        'user_name': user_participant.get('name', ''),
                    }
                }
            )
            bind_conversation_company(conversation, page.company)

            if created:
                page_result['conversations_upserted'] += 1

            metadata = conversation.metadata or {}
            metadata_updates = {}
            if metadata.get('page_id') != page.page_id:
                metadata_updates['page_id'] = page.page_id
            if metadata.get('page_name') != page.page_name:
                metadata_updates['page_name'] = page.page_name
            if conv_id and metadata.get('fb_conversation_id') != conv_id:
                metadata_updates['fb_conversation_id'] = conv_id
            if user_participant.get('name') and not metadata.get('user_name'):
                metadata_updates['user_name'] = user_participant.get('name')

            if sync_profiles and (not metadata.get('user_name') or not metadata.get('user_avatar')):
                user_profile = get_facebook_user_profile(page, psid)
                if user_profile:
                    metadata_updates['user_name'] = user_profile.get('name', metadata.get('user_name', ''))
                    metadata_updates['user_avatar'] = user_profile.get('profile_pic', metadata.get('user_avatar', ''))

            if metadata_updates:
                metadata.update(metadata_updates)
                conversation.metadata = metadata
                conversation.save(update_fields=['metadata'])

            if not conv_id:
                continue

            msg_url = facebook_graph_url(f"{conv_id}/messages")
            msg_params = {
                'access_token': token,
                'limit': messages_limit,
                'fields': 'id,message,from,to,created_time,attachments'
            }
            if since_ts:
                msg_params['since'] = since_ts

            try:
                messages = fetch_paginated(msg_url, msg_params, messages_limit)
            except Exception as e:
                page_result['errors'].append(f"{conv_id}: {str(e)}")
                continue

            latest_message_ts = None
            for msg in messages:
                msg_id = msg.get('id')
                from_info = msg.get('from') or {}
                from_id = from_info.get('id')
                direction = 'out' if from_id and str(from_id) == str(page.page_id) else 'in'
                text = msg.get('message') or ''
                message_ts = parse_fb_time(msg.get('created_time')) or timezone.now()

                # Kiá»ƒm tra duplicate theo nhiá»u cÃ¡ch
                is_duplicate = False
                if msg_id:
                    # Check theo raw__id, raw__mid, raw__message__mid
                    existing = Message.objects.filter(
                        session_id=session_id
                    ).filter(
                        Q(raw__id=msg_id) | 
                        Q(raw__mid=msg_id) | 
                        Q(raw__message__mid=msg_id) |
                        Q(raw__message__id=msg_id) |
                        Q(raw__fb_message_id=msg_id) |
                        Q(raw__message_id=msg_id) |
                        Q(raw__facebook_response__message_id=msg_id)
                    ).first()
                    if existing:
                        is_duplicate = True
                
                # Kiá»ƒm tra duplicate theo text vÃ  timestamp (náº¿u khÃ´ng cÃ³ msg_id)
                if not is_duplicate:
                    if text and message_ts:
                        similar_msg = _find_recent_duplicate_by_normalized_text(
                            session_id=session_id,
                            direction=direction,
                            text=text,
                            message_ts=message_ts,
                            window_seconds=60,
                            skip_sources={'facebook-echo'},
                        )
                        if similar_msg:
                            is_duplicate = True
                
                if is_duplicate:
                    page_result['messages_skipped'] += 1
                    continue

                attachments = []
                attachments_data = msg.get('attachments', {}).get('data', [])
                if isinstance(attachments_data, list):
                    attachments = attachments_data

                if not latest_message_ts or message_ts > latest_message_ts:
                    latest_message_ts = message_ts

                message_type = 'text' if text else ('file' if attachments else 'text')

                raw_payload = dict(msg)
                raw_payload['source'] = 'facebook-graph'
                raw_payload['conversation_id'] = conv_id
                raw_payload['page_id'] = page.page_id
                raw_payload['page_name'] = page.page_name
                if msg_id and 'mid' not in raw_payload:
                    raw_payload['mid'] = msg_id

                Message.objects.create(
                    session_id=session_id,
                    direction=direction,
                    type=message_type,
                    text=text,
                    attachments=attachments,
                    raw=raw_payload,
                    ts=message_ts
                )
                page_result['messages_saved'] += 1

            updated_time = parse_fb_time(conv.get('updated_time'))
            candidates = [ts for ts in [latest_message_ts, updated_time] if ts]
            if candidates:
                new_last = max(candidates)
                if not conversation.last_message_at or new_last > conversation.last_message_at:
                    conversation.last_message_at = new_last
                    conversation.save(update_fields=['last_message_at'])

        page.last_sync_at = timezone.now()
        page.save(update_fields=['last_sync_at'])
        results.append(page_result)

    return JsonResponse({
        'success': True,
        'results': results
    })


# ============================================================================
# Webhook Views
# ============================================================================

def verify_facebook_signature(request_body, signature, secret_key):
    """
    Verify Facebook webhook signature
    """
    if not signature or not secret_key:
        return False
    
    expected = 'sha256=' + hmac.new(
        secret_key.encode('utf-8'),
        request_body,
        hashlib.sha256
    ).hexdigest()
    
    return hmac.compare_digest(signature, expected)


def _facebook_signature_secrets(page_id=None, payload=None):
    secrets = []
    seen = set()

    def add(secret):
        secret = str(secret or '').strip()
        if secret and secret not in seen:
            seen.add(secret)
            secrets.append(secret)

    add(getattr(settings, 'FACEBOOK_APP_SECRET', ''))

    page_ids = set()
    if page_id:
        page_ids.add(str(page_id).strip())
    if isinstance(payload, dict):
        for entry in payload.get('entry', []) or []:
            if not isinstance(entry, dict):
                continue
            entry_id = entry.get('id')
            if entry_id:
                page_ids.add(str(entry_id).strip())
            for event in entry.get('messaging', []) or []:
                if isinstance(event, dict):
                    recipient = event.get('recipient') or {}
                    recipient_id = recipient.get('id') if isinstance(recipient, dict) else ''
                    if recipient_id:
                        page_ids.add(str(recipient_id).strip())

    if page_ids:
        for page in FacebookPage.objects.filter(is_active=True, page_id__in=page_ids).only('app_secret'):
            add(page.app_secret)

    return secrets


def _facebook_webhook_signature_valid(request_body, signature, page_id=None, payload=None):
    if not getattr(settings, 'FACEBOOK_REQUIRE_SIGNATURE', False):
        return True
    for secret in _facebook_signature_secrets(page_id=page_id, payload=payload):
        if verify_facebook_signature(request_body, signature, secret):
            return True
    return False


@csrf_exempt
@require_http_methods(["GET", "POST"])
def facebook_webhook(request, page_id=None):
    """
    Facebook webhook endpoint
    """
    if request.method == 'GET':
        hub_mode = request.GET.get('hub.mode')
        hub_verify_token = request.GET.get('hub.verify_token')
        hub_challenge = request.GET.get('hub.challenge')
        
        if hub_mode == 'subscribe':
            verify_token = getattr(settings, 'FACEBOOK_WEBHOOK_VERIFY_TOKEN', '').strip()
            if page_id:
                try:
                    page = get_active_facebook_page(page_id=page_id)
                    if page:
                        verify_token = page.webhook_verify_token or verify_token
                except Exception as exc:
                    logger.warning(
                        "Facebook webhook page verify-token lookup failed page_id=%s err=%s",
                        page_id,
                        exc,
                    )
            if not verify_token:
                logger.warning("Facebook webhook verification attempted without configured verify token")
                return HttpResponse('Verification token is not configured', status=403)

            if hub_verify_token == verify_token:
                return HttpResponse(hub_challenge, content_type='text/plain')
            else:
                return HttpResponse('Verification token mismatch', status=403)
        return HttpResponse('Invalid request', status=400)
    
    # Handle POST
    try:
        raw_body = request.body
        if not raw_body:
            return JsonResponse({'error': 'Empty request body'}, status=400)
        
        data = json.loads(raw_body.decode('utf-8'))
        signature = request.headers.get('X-Hub-Signature-256', '')
        if not _facebook_webhook_signature_valid(raw_body, signature, page_id=page_id, payload=data):
            logger.warning("Rejected Facebook webhook with invalid signature page_id=%s", page_id or 'auto')
            return JsonResponse({'error': 'Invalid signature'}, status=403)

        entries = data.get('entry', [])
        logger.info(
            "Facebook webhook received object=%s entries=%s page_id=%s",
            data.get('object'),
            len(entries),
            page_id or 'auto',
        )
        for entry in entries:
            messaging = entry.get('messaging', [])
            for event in messaging:
                if 'message' in event:
                    message_data = event.get('message', {})
                    # Xá»­ lÃ½ echo messages (tin nháº¯n tá»« page)
                    if message_data.get('is_echo'):
                        handle_echo_message(page_id, event)
                    else:
                        # Tin nháº¯n tá»« user
                        handle_user_message(page_id, event)
                elif 'postback' in event:
                    handle_user_postback(page_id, event)
        
        return JsonResponse({'status': 'ok'})
    except Exception as e:
        logger.error(f"Error processing webhook: {str(e)}", exc_info=True)
        return JsonResponse({'error': 'Webhook processing failed'}, status=500)


# ============================================================================
# Event Handlers
# ============================================================================

def handle_user_message(page_id, event):
    """
    Handle user text message event and auto-reply via Flowise chatbot
    """
    try:
        sender = event.get('sender', {})
        psid = sender.get('id')
        recipient = event.get('recipient', {})
        page_id_from_event = recipient.get('id')
        message_data = event.get('message', {})
        text = message_data.get('text') or ''
        attachments = _extract_facebook_attachments(message_data)
        message_type = _get_facebook_message_type(text, attachments)
        stored_text = text or _get_facebook_attachment_preview(message_type, attachments)
        mid = message_data.get('mid', '')
        timestamp = event.get('timestamp', '')

        if message_data.get('is_echo'):
            logger.info(f"Ignoring echo message mid={mid or 'N/A'} sender={psid} recipient={page_id_from_event}")
            return

        if not psid or (not text and not attachments):
            return
        
        session_id = f"facebook:{psid}"
        
        # Check duplicate
        if mid:
            existing = Message.objects.filter(
                session_id=session_id,
                direction='in'
            ).filter(
                Q(raw__message__mid=mid) | Q(raw__mid=mid)
            ).first()
            if existing:
                return
        
        # Get Page
        page = get_active_facebook_page(page_id_from_event=page_id_from_event, page_id=page_id)
        
        if not page:
            return
        
        # Create/get conversation
        conversation, created = Conversation.objects.get_or_create(
            session_id=session_id,
            defaults={
                'company': page.company,
                'channel': 'facebook',
                'user_id': psid,
                'mode': _default_facebook_conversation_mode(page=page),
                'metadata': {
                    'page_id': page.page_id,
                    'page_name': page.page_name,
                }
            }
        )
        bind_conversation_company(conversation, page.company)
        
        if not created:
            metadata = conversation.metadata or {}
            metadata.update({
                'page_id': page.page_id,
                'page_name': page.page_name,
            })
            conversation.metadata = metadata
            conversation.save(update_fields=['metadata'])
        
        # Get user profile if needed
        needs_profile = not conversation.metadata.get('user_avatar') or not conversation.metadata.get('user_name')
        if needs_profile:
            logger.info(f"ðŸ”„ Fetching profile for PSID {psid} (has_avatar={bool(conversation.metadata.get('user_avatar'))}, has_name={bool(conversation.metadata.get('user_name'))})")
            user_profile = get_facebook_user_profile(page, psid)
            if user_profile:
                profile_pic = user_profile.get('profile_pic', '')
                user_name = user_profile.get('name', '')
                if profile_pic or user_name:
                    metadata = conversation.metadata or {}
                    if profile_pic:
                        metadata['user_avatar'] = profile_pic
                        logger.info(f"âœ… Avatar fetched for PSID {psid}: {profile_pic[:50]}...")
                    if user_name:
                        metadata['user_name'] = user_name
                        logger.info(f"  Name fetched for PSID {psid}: {user_name}")
                    conversation.metadata = metadata
                    conversation.save(update_fields=['metadata'])
                else:
                    logger.warning(f"Profile fetched but no avatar/name for PSID {psid}")
            else:
                logger.info(f"Could not fetch profile for PSID {psid}. "
                           f"Check log for details. "
                           f"If permission error (#3), re-authenticate OAuth at /facebook/pages/")
        
        conversation.refresh_from_db()

        # Qua mốc giờ của lịch thì gạt công tắc ngay ở đây, không chờ cron.
        try:
            apply_bot_schedule_to_switch(page)
        except Exception:
            logger.exception('Failed to apply bot schedule page_id=%s', getattr(page, 'page_id', '-'))
        bot_enabled = _facebook_bot_enabled(page=page, conversation=conversation)
        # Bật duyệt tin thì không bao giờ tự gửi, kể cả khi công tắc bot đang
        # bật: AI vẫn soạn câu, nhưng phải có người bấm mới đi tới khách.
        review_active = review_mode_enabled(page=page, conversation=conversation)
        if review_active:
            bot_enabled = False

        _sync_conversation_mode_to_bot_switch(conversation, bot_enabled, page=page)

        conversation.last_message_at = timezone.now()
        conversation.save()
        
        # Broadcast new conversation to dashboard if this is a new one
        if created:
            try:
                conv_data = {
                    'session_id': session_id,
                    'channel': 'facebook',
                    'user_id': psid,
                    'mode': conversation.mode,
                    'metadata': conversation.metadata,
                    'created_at': conversation.created_at.isoformat() if conversation.created_at else None,
                    'last_message_at': conversation.last_message_at.isoformat() if conversation.last_message_at else None,
                }
                sync_broadcast_new_conversation_to_dashboard(conv_data)
            except Exception as e:
                logger.warning(f"Failed to broadcast new conversation: {e}")
        
        # Save message
        message_ts = parse_timestamp_ms(timestamp) if timestamp else timezone.now()
        
        raw_payload = dict(event)
        raw_payload['page_id'] = page.page_id
        raw_payload['page_name'] = page.page_name

        incoming_message = Message.objects.create(
            session_id=session_id,
            direction='in',
            type=message_type,
            text=stored_text,
            attachments=attachments,
            raw=raw_payload,
            ts=message_ts
        )
        logger.info(
            "Saved Facebook incoming message session=%s mid=%s type=%s attachments=%s",
            session_id,
            mid or 'N/A',
            message_type,
            len(attachments),
        )

        # Khách vừa nói thêm, nên câu AI đã soạn cho tin trước không còn chắc
        # đúng. Đánh dấu chứ không xoá: người duyệt vẫn đọc được rồi tự quyết.
        mark_open_drafts_stale(session_id)

        # Khách nhắn lại → huỷ tin nhắc đang chờ; nếu vừa được nhắc thì ghi nhận đã trả lời.
        from core.followup import on_customer_message
        on_customer_message(session_id, message_ts)

        from core.automation import run_automations

        run_automations('message_in', conversation, message=incoming_message)


        # Broadcast to WebSocket
        try:
            websocket_message = {
                'id': str(incoming_message.id),
                'session_id': session_id,
                'direction': 'in',
                'type': message_type,
                'text': stored_text,
                'attachments': attachments,
                'raw': raw_payload,
                'ts': message_ts.isoformat(),
                'created_at': incoming_message.created_at.isoformat(),
            }
            sync_broadcast_message_to_websocket(session_id, websocket_message)
        except Exception as exc:
            logger.warning("OAuth start fallback page lookup failed: %s", exc)

        # Check and save phone number from message (same as Zalo)
        if text:
            try:
                from core.utils import check_and_save_phone_number
                existing_phone = (conversation.metadata or {}).get('phone') or (conversation.metadata or {}).get('customer_phone')
                phone, is_new = check_and_save_phone_number(conversation, text)
                if phone:
                    if is_new:
                        if existing_phone:
                            logger.info(f"Facebook: SDT updated: {existing_phone} -> {phone}")
                            print(f"Facebook: SDT updated: {existing_phone} -> {phone}")
                        else:
                            logger.info(f"Facebook: Found and saved new phone number: {phone}")
                            print(f"Facebook: Found and saved new phone number: {phone}")
            except Exception as e:
                logger.warning(f"Facebook: Error checking phone number: {str(e)}")

        # Đồng bộ độc lập với công tắc bot. Endpoint IRC chỉ lưu inbound, không
        # sinh AI và không gửi bất kỳ nội dung nào cho khách.
        _sync_facebook_incoming_to_agent(
            page=page,
            conversation=conversation,
            incoming_message=incoming_message,
            facebook_message_id=mid,
        )

        # Chế độ duyệt cũng phải gom ảnh như chế độ tự động, nếu không thì khách
        # gửi ảnh sẽ chẳng có nháp nào để duyệt.
        ai_answers_this_message = (bot_enabled and conversation.mode == 'bot') or review_active

        if ai_answers_this_message and attachments:
            if _enqueue_facebook_image_batch(conversation, incoming_message, page=page):
                return

        if (
            ai_answers_this_message
            and text
            and not attachments
            and _has_active_pending_image_batch(conversation)
        ):
            logger.info(
                "Skipping immediate Flowise call for text while image batch is pending: session=%s mid=%s",
                session_id,
                mid or 'N/A',
            )
            return

        image_context = ''
        image_extraction_details = []
        if attachments:
            image_context, image_extraction_details = extract_image_context_from_attachments(
                attachments,
                user_text=text,
                session_id=session_id,
            )
            if image_extraction_details:
                try:
                    raw_payload = dict(incoming_message.raw) if isinstance(incoming_message.raw, dict) else {}
                    raw_payload['image_extraction'] = image_extraction_details
                    incoming_message.raw = raw_payload
                    incoming_message.save(update_fields=['raw'])
                except Exception as e:
                    logger.warning("Failed to persist image extraction details: %s", str(e))

        flowise_question = _build_flowise_question_from_message(
            text,
            image_context=image_context,
            image_extraction_details=image_extraction_details,
        )

        if not bot_enabled:
            # The Facebook switch controls delivery to Messenger, not IRC
            # observability. IRC prediction stores the bot answer in its own
            # conversation, while this branch deliberately never calls
            # ``page.send_text_message``.
            if flowise_question:
                irc_bot_reply = get_flowise_response(
                    flowise_question,
                    session_id,
                    get_customer_context(conversation),
                    message_ts,
                    page=page,
                    facebook_message_id=mid,
                )
                logger.info(
                    "IRC bot preview generated without Facebook delivery: "
                    "session=%s mid=%s success=%s",
                    session_id,
                    mid or 'N/A',
                    bool(irc_bot_reply),
                )
                # Chế độ duyệt tin: giữ lại câu AI vừa sinh thay vì bỏ đi, để
                # người đọc và bấm gửi ở /duyet-tin/.
                if irc_bot_reply and review_mode_enabled(page=page, conversation=conversation):
                    _create_review_draft(
                        conversation=conversation,
                        source_message=incoming_message,
                        reply_text=irc_bot_reply,
                        page=page,
                        mid=mid,
                        flowise_question=flowise_question,
                    )
            else:
                logger.info(
                    "IRC bot preview skipped because message content is empty: "
                    "session=%s mid=%s",
                    session_id,
                    mid or 'N/A',
                )
            return
        
        # Auto-reply if bot mode
        if conversation.mode == 'bot' and flowise_question:
            _send_facebook_bot_reply_for_question(
                page=page,
                conversation=conversation,
                psid=psid,
                mid=mid,
                flowise_question=flowise_question,
                message_ts=message_ts,
                suppress_if_pending_image=not bool(attachments),
            )
    except Exception as e:
        logger.error(f"Error handling user message: {str(e)}", exc_info=True)


def handle_echo_message(page_id, event):
    """
    Handle echo message (tin nháº¯n tá»« page gá»­i Ä‘i)
    Khi page gá»­i tin nháº¯n, Facebook sáº½ gá»­i webhook vá»›i is_echo=true
    """
    try:
        sender = event.get('sender', {})
        psid = sender.get('id')  # ÄÃ¢y lÃ  page_id trong echo message
        recipient = event.get('recipient', {})
        user_psid = recipient.get('id')  # ÄÃ¢y lÃ  PSID cá»§a user nháº­n tin nháº¯n
        message_data = event.get('message', {})
        text = message_data.get('text', '')
        mid = message_data.get('mid', '')
        timestamp = event.get('timestamp', '')
        
        if not user_psid or not text or not mid:
            return
        
        session_id = f"facebook:{user_psid}"
        
        # Check duplicate - kiá»ƒm tra theo mid vÃ  text+timestamp
        # Kiá»ƒm tra theo nhiá»u cÃ¡ch vÃ¬ message cÃ³ thá»ƒ Ä‘Æ°á»£c lÆ°u tá»« dashboard hoáº·c bot
        existing = Message.objects.filter(
            session_id=session_id,
            direction='out'
        ).filter(
            Q(raw__message__mid=mid) | 
            Q(raw__mid=mid) | 
            Q(raw__fb_message_id=mid) |
            Q(raw__message_id=mid) |
            Q(raw__facebook_response__message_id=mid)
        ).first()
        
        # Náº¿u khÃ´ng tÃ¬m tháº¥y theo mid, kiá»ƒm tra theo text vÃ  timestamp (trong 10 giÃ¢y)
        if not existing and text:
            message_ts = parse_timestamp_ms(timestamp) if timestamp else timezone.now()
            
            # Kiá»ƒm tra message cÃ³ cÃ¹ng text vÃ  timestamp gáº§n nhau
            similar_msg = Message.objects.filter(
                session_id=session_id,
                direction='out',
                text=text,
                ts__gte=message_ts - timedelta(seconds=10),
                ts__lte=message_ts + timedelta(seconds=10)
            ).first()
            
            if similar_msg:
                existing = similar_msg
                logger.info(f"Duplicate echo message detected by text+timestamp, skipping mid={mid}")
            else:
                normalized_match = _find_recent_outbound_duplicate_by_normalized_text(
                    session_id=session_id,
                    text=text,
                    message_ts=message_ts,
                    window_seconds=60,
                )
                if normalized_match:
                    existing = normalized_match
                    logger.info(
                        "Duplicate echo message detected by normalized text, skipping mid=%s existing_id=%s",
                        mid,
                        normalized_match.id,
                    )
        
        if existing:
            logger.info(f"Duplicate echo message detected, skipping mid={mid} (existing_id={existing.id})")
            return
        
        # Get Page
        page = get_active_facebook_page(page_id_from_event=psid, page_id=page_id)
        if not page:
            return
        
        # Get or create conversation
        conversation, _ = Conversation.objects.get_or_create(
            session_id=session_id,
            defaults={
                'company': page.company,
                'channel': 'facebook',
                'user_id': user_psid,
                'mode': _default_facebook_conversation_mode(page=page),
                'metadata': {
                    'page_id': page.page_id,
                    'page_name': page.page_name,
                }
            }
        )
        bind_conversation_company(conversation, page.company)
        
        # Update conversation metadata
        if conversation:
            metadata = conversation.metadata or {}
            metadata.update({
                'page_id': page.page_id,
                'page_name': page.page_name,
            })
            conversation.metadata = metadata
            conversation.last_message_at = timezone.now()
            conversation.save(update_fields=['metadata', 'last_message_at'])
        
        # Parse timestamp
        message_ts = parse_timestamp_ms(timestamp) if timestamp else timezone.now()
        
        # Save message
        out_message = Message.objects.create(
            session_id=session_id,
            direction='out',
            type='text',
            text=text,
            raw={
                **event,
                'source': 'facebook-echo',
                'is_echo': True,
                'page_id': page.page_id,
                'page_name': page.page_name,
            },
            ts=message_ts
        )
        
        # Broadcast to WebSocket
        try:
            message_data = {
                'id': str(out_message.id),
                'session_id': session_id,
                'direction': 'out',
                'type': 'text',
                'text': text,
                'ts': message_ts.isoformat(),
            }
            sync_broadcast_message_to_websocket(session_id, message_data)
        except Exception as exc:
            logger.warning("Failed to broadcast Facebook echo message session=%s err=%s", session_id, exc)
        
        logger.info(f"âœ… Echo message saved: session={session_id}, mid={mid}, text={text[:50]}")
        
    except Exception as e:
        logger.error(f"Error handling echo message: {str(e)}", exc_info=True)


def handle_user_postback(page_id, event):
    """
    Handle user postback event
    """
    sender = event.get('sender', {})
    psid = sender.get('id')
    postback = event.get('postback', {})
    payload = postback.get('payload', '')
    
    logger.info(f"Facebook postback from {psid}: {payload}")






def _append_phone_request_if_needed(clean_text, session_id):
    """Add a final phone ask when Flowise skipped it but policy says it is due."""
    if not clean_text:
        return clean_text, False
    try:
        conversation = Conversation.objects.filter(session_id=session_id).first()
        if not conversation:
            return clean_text, False
        if not should_ask_for_phone(conversation) or bot_reply_asks_for_phone(clean_text):
            return clean_text, False
        # Business guardrail: keep Flowise's answer intact, only append the
        # missing collection ask required for lead hand-off.
        return clean_text.rstrip() + "\n\nAnh/chị để lại SĐT để bên em hỗ trợ nhanh hơn được không ạ?", True
    except Exception:
        return clean_text, False


def get_flowise_response(
    question,
    session_id,
    customer_context=None,
    message_time=None,
    page=None,
    facebook_message_id=None,
):
    """
    Get response from Flowise chatbot API

    Args:
        question: User's question/message
        session_id: Conversation session ID for context
        customer_context: Dict chua thong tin khach hang (name, phone, products)
        message_time: Datetime of the incoming message to forward to Flowise

    Returns:
        str: Bot response text, or None if error
    """
    try:
        import time
        
        page_flowise_config = page.get_flowise_config() if page and hasattr(page, 'get_flowise_config') else {}
        company_flowise_config = get_company_flowise_config(getattr(page, 'company', None)) if page else {}
        flowise_url = (
            page_flowise_config.get('api_base')
            or company_flowise_config.get('api_base')
            or getattr(settings, 'FLOWISE_API_BASE', '')
        )
        flow_id = (
            page_flowise_config.get('flow_id')
            or company_flowise_config.get('flow_id')
            or getattr(settings, 'FLOWISE_FLOW_ID', '')
        )
        api_token = (
            page_flowise_config.get('api_token')
            or company_flowise_config.get('api_token')
            or getattr(settings, 'FLOWISE_API_TOKEN', '')
        )
        flowise_timeout = getattr(settings, 'FLOWISE_REQUEST_TIMEOUT', None)
        if company_flowise_config.get('request_timeout') is not None:
            flowise_timeout = company_flowise_config.get('request_timeout')
        if page_flowise_config.get('request_timeout') is not None:
            flowise_timeout = page_flowise_config.get('request_timeout')

        allowed_hosts = page_flowise_config.get('allowed_hosts')
        if allowed_hosts is None:
            allowed_hosts = company_flowise_config.get('allowed_hosts')
        if allowed_hosts is None:
            allowed_hosts = getattr(settings, 'FLOWISE_ALLOWED_HOSTS', [])

        allow_private_hosts = page_flowise_config.get('allow_private_hosts')
        if allow_private_hosts is None:
            allow_private_hosts = company_flowise_config.get('allow_private_hosts')
        if allow_private_hosts is None:
            allow_private_hosts = getattr(settings, 'FLOWISE_ALLOW_PRIVATE_HOSTS', False)

        if not flowise_url or not flow_id:
            logger.error("Missing Flowise configuration: FLOWISE_API_BASE/FLOWISE_FLOW_ID")
            return None

        url = build_flowise_prediction_url(flowise_url, flow_id)
        flowise_scheme = urlparse(url).scheme.lower()
        allowed_flowise_schemes = ("https", "http") if settings.DEBUG or flowise_scheme == "http" else ("https",)
        ok_url, reason = validate_outbound_url(
            url,
            allowed_schemes=allowed_flowise_schemes,
            allowed_hosts=allowed_hosts,
            allow_private_hosts=allow_private_hosts,
        )
        if not ok_url:
            logger.error("Blocked Flowise URL %s: %s", url, reason)
            return None

        headers = {
            'Content-Type': 'application/json',
            'Accept': 'application/json',
            'Authorization': f'Bearer {api_token}'
        }

        # Lay thoi gian tin nhan de gui kem cho Flowise
        try:
            if message_time:
                message_dt = message_time
                if timezone.is_naive(message_dt):
                    message_dt = timezone.make_aware(message_dt, timezone.get_current_timezone())
                message_dt = timezone.localtime(message_dt)
            else:
                message_dt = timezone.localtime(timezone.now())
            message_time_text = message_dt.strftime("%Y-%m-%d %H:%M:%S")
        except Exception:
            message_time_text = timezone.now().strftime("%Y-%m-%d %H:%M:%S")

        customer_name = ''
        customer_phone = ''
        customer_info_parts = []

        # Chuan bi question voi customer context
        if customer_context:
            customer_name = customer_context.get('name', '') or ''
            customer_phone = customer_context.get('phone', '') or ''

            if customer_context.get('customer_exists'):
                if customer_name:
                    customer_info_parts.append(f"Tên: {customer_name}")
                if customer_phone:
                    customer_info_parts.append(f"SDT: {customer_phone}")
            else:
                logger.info("No existing customer info - treating as new customer")
                print("No existing customer info - treating as new customer")
        else:
            logger.info("No customer context provided")

        customer_info_text = " | ".join(customer_info_parts) if customer_info_parts else "Khách hàng mới, chưa có hồ sơ"

        # Bao gom day du thong tin yeu cau gui toi Flowise
        final_question = f"""{customer_info_text}

Ngày/giờ: {message_time_text}
Content từ khách hàng: {question}"""
        from core.bot_context import enrich_flowise_question
        final_question = enrich_flowise_question(
            question,
            final_question,
            company=getattr(page, "company", None),
            owner=getattr(page, "user", None),
            facebook_page=page,
            channel="facebook",
        )

        payload = {
            'question': final_question,
            'overrideConfig': {
                'sessionId': session_id
            }
        }
        if facebook_message_id:
            payload['overrideConfig']['facebookMessageId'] = facebook_message_id

        api_msg = f"🤖 Calling Flowise API: url={url}, session_id={session_id}"
        logger.info(api_msg)
        print(api_msg)

        # Äo thá»i gian response
        start_time = time.time()
        
        if flowise_timeout is not None:
            request_timeout = flowise_timeout
        else:
            # Flowise doi khi phan hoi cham >30s, tang timeout de tranh bot fallback qua som
            request_timeout = 60

        response = requests.post(
            url=url,
            json=payload,
            headers=headers,
            timeout=request_timeout,
        )
        
        # TÃ­nh thá»i gian response (ms)
        response_time_ms = int((time.time() - start_time) * 1000)

        status_msg = f"🤖 Flowise API response: status={response.status_code}, time={response_time_ms}ms"
        logger.info(status_msg)
        print(status_msg)

        if response.status_code == 200:
            try:
                data = response.json()
            except ValueError:
                logger.error(f" Flowise API invalid JSON: {response.text[:200]}")
                print(f" Flowise API invalid JSON: {response.text[:200]}")
                return None
            
            if isinstance(data, dict):
                # Log response keys for debugging
                logger.debug(f" Response keys: {list(data.keys())}")
                
                text = (
                    data.get('text') or
                    data.get('response') or
                    data.get('message') or
                    data.get('answer') or
                    str(data.get('data', ''))
                )
                if text:
                    formatted_text = format_flowise_message(text)
                    # Loai bo markdown vi Facebook Messenger khong ho tro
                    clean_text = strip_markdown(formatted_text or str(text).strip())
                    clean_text, phone_request_appended = _append_phone_request_if_needed(clean_text, session_id)
                    if phone_request_appended:
                        data = dict(data)
                        data['flowise_text_raw'] = text
                        data['phone_request_appended'] = True
                        data['text'] = clean_text
	                    
                    response_msg = f"âœ… Flowise text extracted: {clean_text[:100]}..."
                    logger.info(response_msg)
                    print(response_msg)
                    
                    # ðŸ“ LÆ°u log vÃ o database (giá»‘ng như Zalo)
                    save_flowise_log(
                        session_id=session_id,
                        question=final_question,
                        response_data=data,
                        response_status=response.status_code,
                        response_time_ms=response_time_ms,
                        is_error=False
                    )
                    
                    return clean_text
                else:
                    warning_msg = f"⚠️ Flowise response format unexpected: {json.dumps(data, ensure_ascii=False)[:200]}"
                    logger.warning(warning_msg)
                    print(warning_msg)
                    return getattr(settings, 'FACEBOOK_FLOWISE_EMPTY_REPLY', '') or None
            elif isinstance(data, str):
                # LÆ°u log cho string response
                save_flowise_log(
                    session_id=session_id,
                    question=final_question,
                    response_data={'text': data},
                    response_status=response.status_code,
                    response_time_ms=response_time_ms,
                    is_error=False
                )
                return strip_markdown(data.strip())
            else:
                logger.warning(f"⚠️ Flowise returned unexpected format: {type(data)}")
                print(f"⚠️ Flowise returned unexpected format: {type(data)}")
                return None
        else:
            # Parse error response
            try:
                error_data = response.json()
                error_message = error_data.get('message', response.text[:200])
                
                # Check for specific errors
                if 'quota' in error_message.lower() or '429' in error_message:
                    logger.error(f"⚠️ Flowise API quota exceeded: {error_message[:200]}")
                    print(f"⚠️ Flowise API quota exceeded: {error_message[:200]}")
                else:
                    error_msg = f"⚠️ Flowise API error: {response.status_code} - {error_message[:200]}"
                    logger.error(error_msg)
                    print(error_msg)
                    
                # LÆ°u log lỗi vÃ o database
                save_flowise_log(
                    session_id=session_id,
                    question=final_question,
                    response_data=error_data if isinstance(error_data, dict) else {'error': response.text[:500]},
                    response_status=response.status_code,
                    response_time_ms=response_time_ms,
                    is_error=True,
                    error_message=error_message[:500] if error_message else f"HTTP {response.status_code}"
                )
            except:
                error_msg = f"⚠️ Flowise API error: {response.status_code} - {response.text[:200]}"
                logger.error(error_msg)
                print(error_msg)
                
                # LÆ°u log lỗi
                save_flowise_log(
                    session_id=session_id,
                    question=final_question,
                    response_data={'error': response.text[:500]},
                    response_status=response.status_code,
                    response_time_ms=response_time_ms,
                    is_error=True,
                    error_message=f"HTTP {response.status_code}"
                )
            
            return None
            
    except requests.exceptions.Timeout:
        error_msg = "⚠️ Flowise API timeout"
        logger.error(error_msg)
        print(error_msg)
        return None
    except requests.exceptions.RequestException as e:
        error_msg = f"⚠️ Flowise API request error: {str(e)}"
        logger.error(error_msg)
        print(error_msg)
        return None
    except Exception as e:
        error_msg = f"⚠️ Unexpected error calling Flowise: {str(e)}"
        logger.error(error_msg, exc_info=True)
        print(error_msg)
        return None
