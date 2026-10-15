"""Background tasks for core app."""

import logging
from datetime import timedelta
from celery import shared_task
import requests
from django.conf import settings
from django.db import close_old_connections
from django.utils import timezone

from .models import Customer

logger = logging.getLogger(__name__)


@shared_task(
    bind=True,
    autoretry_for=(requests.RequestException,),
    retry_backoff=True,
    retry_jitter=True,
    retry_kwargs={"max_retries": 4},
)
def process_bot_document_task(self, document_id: str) -> dict:
    """
    Trích xuất nguồn tri thức ngoài request web.

    Tác vụ idempotent: chạy lại chỉ thay nội dung/trạng thái của đúng document
    hiện tại, không tạo thêm bản ghi. Lỗi mạng Google Docs được retry; lỗi định
    dạng được ghi ``failed`` ngay để người dùng biết cần thay nguồn.
    """
    close_old_connections()

    from .bot_context import process_bot_document
    from .models import BotDocument

    document = BotDocument.objects.filter(pk=document_id).first()
    if document is None:
        return {'status': 'missing', 'document_id': document_id}

    try:
        process_bot_document(document, raise_errors=True)
    except requests.RequestException:
        document.processing_status = 'pending'
        document.save(update_fields=['processing_status', 'updated_at'])
        raise
    except Exception as exc:  # lỗi nội dung/định dạng đã được lưu bởi processor
        logger.warning(
            'Bot document processing failed document_id=%s error=%s',
            document_id,
            exc,
        )
        return {
            'status': 'failed',
            'document_id': document_id,
            'error': str(exc)[:500],
        }

    return {
        'status': 'ready',
        'document_id': document_id,
        'characters': len(document.extracted_text or ''),
    }


def enqueue_bot_document_processing(document_id: str) -> None:
    """
    Gửi task lên Celery; nếu broker tạm lỗi thì xử lý tại tiến trình web để
    nguồn không bị kẹt vĩnh viễn ở trạng thái pending.
    """
    try:
        process_bot_document_task.delay(str(document_id))
    except Exception:
        logger.exception(
            'Could not enqueue bot document, falling back to synchronous processing: %s',
            document_id,
        )
        from .bot_context import process_bot_document
        from .models import BotDocument

        document = BotDocument.objects.filter(pk=document_id).first()
        if document is not None:
            process_bot_document(document)


@shared_task(
    bind=True,
    autoretry_for=(Exception,),
    retry_backoff=True,
    retry_jitter=True,
    retry_kwargs={"max_retries": 5},
)
def sync_customer_products_task(self, customer_id: str, force_update: bool = False) -> int:
    """
    Sync customer product interests in background worker.
    Returns the number of synced interests.
    """
    close_old_connections()

    try:
        customer = Customer.objects.get(id=customer_id)
    except Customer.DoesNotExist:
        logger.warning("Customer not found for sync task: customer_id=%s", customer_id)
        return 0

    synced_count = customer.sync_products_list(force_update=force_update)
    logger.info(
        "Customer product sync task completed: customer_id=%s synced_count=%s",
        customer_id,
        synced_count,
    )
    return int(synced_count or 0)


@shared_task(bind=True)
def sync_sales_customer_to_gsheet_task(self, customer_id: str) -> bool:
    """Push one SalesCustomer upsert to Google Sheet on the background worker."""
    close_old_connections()

    from .gsheet_sync import sync_customer_to_sheet
    from .sales_models import SalesCustomer

    try:
        customer = SalesCustomer.objects.get(id=customer_id)
    except SalesCustomer.DoesNotExist:
        logger.warning("SalesCustomer not found for gsheet sync: customer_id=%s", customer_id)
        return False

    ok = bool(sync_customer_to_sheet(customer))
    logger.info(
        "Google Sheet customer sync finished: customer_id=%s ok=%s",
        customer_id,
        ok,
    )
    return ok


@shared_task(
    bind=True,
    autoretry_for=(Exception,),
    retry_kwargs={"max_retries": 3, "countdown": 60},
)
def notify_sales_lead_created_task(self, lead_id: str) -> bool:
    """Placeholder outbound notification for new SalesLead hand-off."""
    close_old_connections()

    from .sales_models import SalesLead

    try:
        lead = SalesLead.objects.select_related('customer', 'conversation').get(id=lead_id)
    except SalesLead.DoesNotExist:
        logger.warning("SalesLead not found for lead-created notification: lead_id=%s", lead_id)
        return False

    customer = lead.customer
    logger.warning(
        (
            "Sales lead created needs hand-off: lead_id=%s conversation_id=%s "
            "session_id=%s phone=%s created_at=%s status=%s source=%s"
        ),
        lead.id,
        lead.conversation_id,
        getattr(lead.conversation, 'session_id', ''),
        customer.phone,
        lead.created_at.isoformat() if lead.created_at else '',
        lead.status,
        lead.source_channel,
    )
    return True


@shared_task(bind=True)
def sync_recent_sales_customers_to_gsheet_task(self, window_minutes: int = 15) -> dict:
    """Run a catch-up sync for recently updated SalesCustomer rows."""
    close_old_connections()

    from .gsheet_sync import sync_recent_customers_to_sheet

    result = sync_recent_customers_to_sheet(window_minutes=window_minutes)
    logger.info(
        "Google Sheet recent sync finished: window_minutes=%s result=%s",
        window_minutes,
        result,
    )
    return result


@shared_task(bind=True)
def run_gsheet_sync_job_task(
    self,
    scope: str,
    job_id: str,
    include_missing_backfill: bool = True,
) -> dict:
    """Run a named Google Sheet sync job on the dedicated worker queue."""
    close_old_connections()

    from .gsheet_sync import _run_sync_job

    result = _run_sync_job(
        scope=scope,
        job_id=job_id,
        task_id=self.request.id or "",
        include_missing_backfill=include_missing_backfill,
    )
    logger.info(
        "Google Sheet background job finished: scope=%s job_id=%s result=%s",
        scope,
        job_id,
        result,
    )
    return result


IMAGE_ATTACHMENT_TEXT_PLACEHOLDERS = {'[Image]', '[Attachment]'}


def _message_text_for_image_batch(message):
    text = (message.text or '').strip()
    if not text or text in IMAGE_ATTACHMENT_TEXT_PLACEHOLDERS:
        return ''
    return text


def _collect_facebook_image_batch_messages(session_id, image_message, upper_bound):
    from .models import Message

    last_out_before_image = Message.objects.filter(
        session_id=session_id,
        direction='out',
        ts__lt=image_message.ts,
    ).order_by('-ts', '-created_at').first()

    lower_bound = (
        last_out_before_image.ts
        if last_out_before_image
        else image_message.ts - timedelta(seconds=15)
    )

    messages = list(
        Message.objects.filter(
            session_id=session_id,
            direction='in',
            ts__gt=lower_bound,
            ts__lte=upper_bound,
        ).order_by('ts', 'created_at')
    )

    if image_message.id not in {message.id for message in messages}:
        messages.append(image_message)
        messages.sort(key=lambda item: (item.ts, item.created_at))

    return messages


def _aggregate_facebook_batch_parts(messages):
    text_parts = []
    attachments = []
    message_ids = []

    for message in messages:
        message_ids.append(str(message.id))

        text = _message_text_for_image_batch(message)
        if text:
            text_parts.append(text)

        if isinstance(message.attachments, list):
            attachments.extend(message.attachments)

    return '\n'.join(text_parts).strip(), attachments, message_ids


def _clear_matching_pending_image_batch(conversation, batch_id):
    conversation.refresh_from_db(fields=['metadata'])
    metadata = conversation.metadata if isinstance(conversation.metadata, dict) else {}
    pending = metadata.get('pending_image_batch')
    if isinstance(pending, dict) and pending.get('batch_id') == batch_id:
        metadata.pop('pending_image_batch', None)
        conversation.metadata = metadata
        conversation.save(update_fields=['metadata'])


def _pending_image_batch_matches(conversation, batch_id):
    conversation.refresh_from_db(fields=['metadata'])
    metadata = conversation.metadata if isinstance(conversation.metadata, dict) else {}
    pending = metadata.get('pending_image_batch')
    return isinstance(pending, dict) and pending.get('batch_id') == batch_id


@shared_task(bind=True)
def process_facebook_image_batch_task(self, session_id: str, image_message_id: str, batch_id: str) -> dict:
    """
    Debounced image-message processor.

    It waits in the Celery queue, then aggregates customer text/images since the
    last bot reply before the image. This lets image-first messages collect a
    caption, and lets text-before-image avoid a stale text-only answer if the
    image arrives while Flowise is still processing.
    """
    close_old_connections()

    if not getattr(settings, 'FACEBOOK_BOT_ENABLED', True):
        logger.info(
            "Facebook image batch skipped by global kill switch: session_id=%s batch_id=%s",
            session_id,
            batch_id,
        )
        return {'status': 'bot_disabled'}

    from .facebook_views import (
        _build_flowise_question_from_message,
        _send_facebook_bot_reply_for_question,
        get_active_facebook_page,
        get_customer_context,
    )
    from .image_extraction import extract_image_context_from_attachments
    from .models import Conversation, Message

    try:
        conversation = Conversation.objects.get(session_id=session_id)
    except Conversation.DoesNotExist:
        logger.warning("Image batch skipped, conversation not found: session_id=%s", session_id)
        return {'status': 'missing_conversation'}

    try:
        image_message = Message.objects.get(id=image_message_id, session_id=session_id, direction='in')
    except Message.DoesNotExist:
        _clear_matching_pending_image_batch(conversation, batch_id)
        logger.warning(
            "Image batch skipped, source image message not found: session_id=%s image_message_id=%s",
            session_id,
            image_message_id,
        )
        return {'status': 'missing_message'}

    if not _pending_image_batch_matches(conversation, batch_id):
        logger.info("Image batch skipped as stale: session_id=%s batch_id=%s", session_id, batch_id)
        return {'status': 'stale'}

    metadata = conversation.metadata if isinstance(conversation.metadata, dict) else {}
    page_id = metadata.get('page_id')
    page = get_active_facebook_page(page_id_from_event=page_id)
    if not page:
        _clear_matching_pending_image_batch(conversation, batch_id)
        logger.warning("Image batch skipped, no active Facebook page: session_id=%s page_id=%s", session_id, page_id)
        return {'status': 'missing_page'}

    from .draft_utils import review_mode_enabled
    from .facebook_views import _facebook_bot_enabled

    # Chế độ duyệt tin — kể cả khi nó đến từ lịch chạy bot ngoài giờ — vẫn phải
    # xử lý ảnh, vì đích đến là bản nháp chờ duyệt chứ không phải tin gửi thẳng.
    # Lúc đó hội thoại đã bị hạ sang mode 'human' nên hai chốt dưới đây sẽ chặn
    # nhầm nếu không chừa đường cho nó.
    review_active = review_mode_enabled(page=page, conversation=conversation)

    if conversation.mode != 'bot' and not review_active:
        _clear_matching_pending_image_batch(conversation, batch_id)
        logger.info("Image batch skipped because conversation is not in bot mode: session_id=%s", session_id)
        return {'status': 'not_bot_mode'}

    if not _facebook_bot_enabled(page=page, conversation=conversation) and not review_active:
        _clear_matching_pending_image_batch(conversation, batch_id)
        logger.info(
            "Facebook image batch skipped by scoped bot switch: session_id=%s page_id=%s",
            session_id,
            page_id,
        )
        return {'status': 'bot_disabled'}

    initial_messages = _collect_facebook_image_batch_messages(
        session_id,
        image_message,
        timezone.now(),
    )
    initial_text, attachments, initial_message_ids = _aggregate_facebook_batch_parts(initial_messages)
    if not attachments:
        _clear_matching_pending_image_batch(conversation, batch_id)
        logger.info("Image batch skipped, no image attachments remained: session_id=%s", session_id)
        return {'status': 'missing_attachments'}

    image_context, image_extraction_details = extract_image_context_from_attachments(
        attachments,
        user_text=initial_text,
        session_id=session_id,
    )

    if not _pending_image_batch_matches(conversation, batch_id):
        logger.info("Image batch skipped after extraction as stale: session_id=%s batch_id=%s", session_id, batch_id)
        return {'status': 'stale_after_extraction'}

    final_messages = _collect_facebook_image_batch_messages(
        session_id,
        image_message,
        timezone.now(),
    )
    final_text, final_attachments, final_message_ids = _aggregate_facebook_batch_parts(final_messages)

    try:
        raw_payload = dict(image_message.raw) if isinstance(image_message.raw, dict) else {}
        raw_payload['image_extraction'] = image_extraction_details
        raw_payload['image_batch'] = {
            'batch_id': batch_id,
            'source_message_ids': final_message_ids,
            'initial_source_message_ids': initial_message_ids,
            'attachment_count': len(final_attachments),
            'processed_at': timezone.now().isoformat(),
        }
        image_message.raw = raw_payload
        image_message.save(update_fields=['raw'])
    except Exception as exc:
        logger.warning("Failed to persist image batch details: session_id=%s error=%s", session_id, str(exc))

    flowise_question = _build_flowise_question_from_message(
        final_text,
        image_context=image_context,
        image_extraction_details=image_extraction_details,
    )
    if not flowise_question:
        _clear_matching_pending_image_batch(conversation, batch_id)
        logger.info("Image batch skipped, empty Flowise question: session_id=%s", session_id)
        return {'status': 'empty_question'}

    customer_context = get_customer_context(conversation)
    sent = _send_facebook_bot_reply_for_question(
        page=page,
        conversation=conversation,
        psid=conversation.user_id,
        mid=f"image-batch:{batch_id}",
        flowise_question=flowise_question,
        message_ts=timezone.now(),
        customer_context=customer_context,
    )

    _clear_matching_pending_image_batch(conversation, batch_id)
    logger.info(
        "Image batch processed: session_id=%s batch_id=%s sent=%s messages=%s",
        session_id,
        batch_id,
        sent,
        len(final_message_ids),
    )
    return {
        'status': 'sent' if sent else 'no_reply',
        'message_count': len(final_message_ids),
        'attachment_count': len(final_attachments),
    }


# ====== TRÍCH XUẤT HỒ SƠ KHÁCH TỪ HỘI THOẠI ======

PROFILE_EXTRACTION_LOCK_PREFIX = 'profile_extract_pending:'


def profile_extraction_debounce_seconds() -> int:
    value = getattr(settings, 'PROFILE_EXTRACTION_DEBOUNCE_SECONDS', 180)
    try:
        return max(5, int(value))
    except (TypeError, ValueError):
        return 180


def schedule_profile_extraction(session_id: str) -> bool:
    """
    Hẹn một lượt trích xuất hồ sơ cho hội thoại này.

    Gộp nhiều tin nhắn liên tiếp vào một lần chạy: khách nhắn năm tin trong ba
    mươi giây chỉ nên tốn một lượt, không phải năm. Khoá đặt trong cache bằng
    ``add()`` nên hai worker cùng lúc cũng chỉ một bên đặt được.

    Trả ``True`` nếu vừa hẹn mới, ``False`` nếu đã có lượt đang chờ hoặc tính
    năng đang tắt.
    """
    if not getattr(settings, 'PROFILE_EXTRACTION_ENABLED', True):
        return False
    if not session_id:
        return False

    from django.core.cache import cache

    delay = profile_extraction_debounce_seconds()
    lock_key = f'{PROFILE_EXTRACTION_LOCK_PREFIX}{session_id}'
    try:
        # Khoá sống lâu hơn countdown một chút để tác vụ kịp chạy và tự gỡ khoá
        # trước khi một lượt mới được hẹn.
        if not cache.add(lock_key, '1', timeout=delay + 60):
            return False
    except Exception:
        # Cache hỏng thì cứ chạy: trùng một lượt trích xuất vô hại (tác vụ
        # idempotent), còn bỏ hẳn thì mất dữ liệu.
        logger.warning('Không đặt được khoá gộp lượt trích xuất: %s', session_id, exc_info=True)

    try:
        extract_customer_profile_task.apply_async((session_id,), countdown=delay)
    except Exception:
        logger.warning(
            'Không xếp được tác vụ trích xuất hồ sơ vào hàng đợi: session_id=%s',
            session_id,
            exc_info=True,
        )
        return False
    return True


@shared_task
def backfill_outage_task() -> dict:
    """
    Đọc lại bằng mô hình những hội thoại đã rơi về bảng từ khoá trong sự cố AI
    vừa qua. ``llm_health.record_success`` xếp tác vụ này ngay khi đóng sự cố,
    thay cho dải nhắc chạy lệnh tay trước đây.
    """
    from io import StringIO

    from django.core.management import call_command

    close_old_connections()
    out = StringIO()
    try:
        call_command('backfill_customer_profiles', '--since-outage', '--refresh', stdout=out, stderr=out)
    except Exception:
        logger.error(
            'Tự đọc lại sau sự cố AI thất bại. Chạy tay: '
            'manage.py backfill_customer_profiles --since-outage --refresh\n%s',
            out.getvalue()[-2000:], exc_info=True,
        )
        return {'status': 'failed'}
    logger.info('Đọc lại sau sự cố AI xong:\n%s', out.getvalue())
    return {'status': 'ok'}


@shared_task(bind=True, max_retries=2)
def extract_customer_profile_task(self, session_id: str) -> dict:
    """
    Đọc transcript của một hội thoại và ghi hồ sơ khách rút ra được.

    Idempotent: chạy lại trên cùng hội thoại chỉ lấp thêm những ô còn trống,
    không nhân bản hồ sơ và không ghi đè dữ liệu người trực đã nhập.
    """
    close_old_connections()

    from django.core.cache import cache

    from .customer_ingest import apply_profile
    from .models import Conversation
    from .profile_extraction import extract_profile

    try:
        cache.delete(f'{PROFILE_EXTRACTION_LOCK_PREFIX}{session_id}')
    except Exception:
        pass

    if not getattr(settings, 'PROFILE_EXTRACTION_ENABLED', True):
        return {'status': 'disabled', 'session_id': session_id}

    conversation = (
        Conversation.objects.select_related('company')
        .filter(session_id=session_id)
        .first()
    )
    if conversation is None:
        return {'status': 'missing', 'session_id': session_id}

    if conversation.company_id is None:
        logger.warning(
            'Bỏ qua trích xuất hồ sơ: hội thoại chưa gắn công ty session_id=%s',
            session_id,
        )
        return {'status': 'no_company', 'session_id': session_id}

    profile = extract_profile(conversation)
    if profile is None:
        return {'status': 'nothing_found', 'session_id': session_id}

    customer, sales_customer, lead = apply_profile(conversation, profile)
    if customer is not None:
        # Chủ đề nhu cầu: chỉ tốn một lượt gọi khi needs_latest thực sự đổi
        # (mã băm khớp thì bỏ qua). Lỗi ở đây không được làm hỏng hồ sơ vừa ghi.
        from .need_topics import classify_customer_safely
        classify_customer_safely(customer)
        # Tóm tắt lịch sử: chỉ gửi những tin nhắn sau mốc lần trước, nên mỗi
        # lượt nhỏ như nhau dù hội thoại đã dài bao nhiêu.
        from .customer_summary import summarize_customer_safely
        summarize_customer_safely(customer)
    logger.info(
        'Trích xuất hồ sơ xong session_id=%s backend=%s phone=%s lead=%s',
        session_id,
        profile.get('backend'),
        profile.get('phone') or '(chưa có)',
        getattr(lead, 'pk', None),
    )
    return {
        'status': 'applied',
        'session_id': session_id,
        'backend': profile.get('backend'),
        'customer_id': str(customer.pk) if customer else None,
        'sales_customer_id': str(sales_customer.pk) if sales_customer else None,
        'lead_id': str(lead.pk) if lead else None,
    }


@shared_task(
    bind=True,
    autoretry_for=(requests.RequestException,),
    retry_backoff=True,
    retry_backoff_max=300,
    max_retries=6,
)
def sync_outbound_message_to_irc_task(self, message_id: str) -> str:
    """Báo một tin trang đã gửi khách sang IRC agent. Xem core/irc_outbound_sync.py."""
    from .irc_outbound_sync import IrcOutboundRetryable, sync_outbound_message

    close_old_connections()
    try:
        return sync_outbound_message(message_id)
    except IrcOutboundRetryable as exc:
        raise self.retry(exc=exc)
