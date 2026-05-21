"""Background tasks for core app."""

import logging
from datetime import timedelta
from celery import shared_task
from django.db import close_old_connections
from django.utils import timezone

from .models import Customer

logger = logging.getLogger(__name__)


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

    if conversation.mode != 'bot':
        _clear_matching_pending_image_batch(conversation, batch_id)
        logger.info("Image batch skipped because conversation is not in bot mode: session_id=%s", session_id)
        return {'status': 'not_bot_mode'}

    metadata = conversation.metadata if isinstance(conversation.metadata, dict) else {}
    page_id = metadata.get('page_id')
    page = get_active_facebook_page(page_id_from_event=page_id)
    if not page:
        _clear_matching_pending_image_batch(conversation, batch_id)
        logger.warning("Image batch skipped, no active Facebook page: session_id=%s page_id=%s", session_id, page_id)
        return {'status': 'missing_page'}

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
