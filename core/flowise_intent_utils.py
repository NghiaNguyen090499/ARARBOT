"""
Utilities for persisting and enriching Flowise intent callback records.
"""
import json
import logging
from datetime import timedelta

from django.utils import timezone

from core.models import FlowiseIntentRecord, Message

logger = logging.getLogger(__name__)


def _clean_text(value):
    if value is None:
        return ''
    text = str(value).strip()
    if not text:
        return ''
    lowered = text.lower()
    if lowered in {'null', 'none', 'undefined', 'n/a', 'na'}:
        return ''
    return text


def _json_safe(value):
    if value is None:
        return {}
    try:
        return json.loads(json.dumps(value, ensure_ascii=False))
    except Exception:
        return {}


def _normalize_value_set(*values):
    result = set()
    for value in values:
        cleaned = _clean_text(value).lower()
        if cleaned:
            result.add(cleaned)
    return result


def _extract_latest_user_question(session_id):
    latest = (
        Message.objects
        .filter(session_id=session_id, direction='in', type='text')
        .exclude(text__isnull=True)
        .exclude(text='')
        .order_by('-ts')
        .first()
    )
    return latest.text if latest else ''


def _is_placeholder_question(record, question_text):
    question_text = _clean_text(question_text)
    if not question_text:
        return True

    event_text = _clean_text(getattr(record, 'event_text', ''))
    intent_detail = _clean_text(getattr(record, 'intent_detail', ''))
    intent_value = _clean_text(getattr(record, 'intent', ''))
    flowise_intent = _clean_text(getattr(record, 'flowise_intent', ''))

    lowered = question_text.lower()
    known_placeholders = {
        event_text.lower(),
        intent_detail.lower(),
        intent_value.lower(),
        flowise_intent.lower(),
        'payment',
        'repair',
        'ask_branch',
        'order_intent',
    }
    known_placeholders.discard('')

    return lowered in known_placeholders


def _extract_latest_bot_response(session_id):
    latest = (
        Message.objects
        .filter(session_id=session_id, direction='out', type='text')
        .exclude(text__isnull=True)
        .exclude(text='')
        .order_by('-ts')
        .first()
    )
    if not latest:
        return '', ''
    source = ''
    if isinstance(latest.raw, dict):
        source = _clean_text(latest.raw.get('source'))
    return latest.text, source


def _find_recent_duplicate_record(
    *,
    session_id,
    payload,
    resolved_intent,
    flowise_intent,
    intent_detail,
    intent_detail_user,
    intent_detail_bot,
    event_type,
    event_text,
    resolved_question,
):
    """
    Detect duplicate callbacks from Flowise for the same user message.
    Flowise may send 2 webhook payloads in a short window with near-identical intent info.
    """
    cutoff = timezone.now() - timedelta(seconds=25)
    candidates = (
        FlowiseIntentRecord.objects
        .filter(session_id=session_id, created_at__gte=cutoff, bot_response='')
        .order_by('-created_at')[:6]
    )

    incoming_payload = _json_safe(payload)
    incoming_labels = _normalize_value_set(
        resolved_intent,
        flowise_intent,
        intent_detail,
        intent_detail_user,
        intent_detail_bot,
        event_type,
    )
    incoming_question = _clean_text(resolved_question).lower()
    incoming_event_text = _clean_text(event_text).lower()

    for record in candidates:
        existing_payload = _json_safe(record.payload)
        if incoming_payload and existing_payload and incoming_payload == existing_payload:
            return record

        existing_labels = _normalize_value_set(
            record.intent,
            record.flowise_intent,
            record.intent_detail,
            record.intent_detail_user,
            record.intent_detail_bot,
            record.event_type,
        )
        if incoming_labels and existing_labels and not incoming_labels.intersection(existing_labels):
            continue

        existing_question = _clean_text(record.user_question).lower()
        if incoming_question and existing_question and incoming_question != existing_question:
            continue

        existing_event_text = _clean_text(record.event_text).lower()
        if incoming_event_text and existing_event_text and incoming_event_text != existing_event_text:
            continue

        return record

    return None


def save_flowise_intent_record(
    *,
    conversation,
    payload,
    parsed_intent='',
    stop_bot=None,
    user_question='',
    bot_response='',
    reply_source='',
    original_mid='',
    fallback_response_from_messages=False,
):
    """
    Persist one Flowise callback event into FlowiseIntentRecord.
    Returns created record or None on failure.
    """
    if conversation is None:
        return None

    payload = payload if isinstance(payload, dict) else {}
    intent_event = payload.get('intent_event') if isinstance(payload.get('intent_event'), dict) else {}
    event_entities = intent_event.get('entities') if isinstance(intent_event.get('entities'), dict) else {}

    flowise_intent = _clean_text(payload.get('intent'))
    intent_detail = _clean_text(payload.get('intent_detail'))
    intent_detail_user = _clean_text(payload.get('intent_detail_user'))
    intent_detail_bot = _clean_text(payload.get('intent_detail_bot'))

    if not intent_detail:
        intent_detail = intent_detail_user

    event_type = _clean_text(intent_event.get('event_type'))
    event_text = _clean_text(intent_event.get('event_text'))
    confidence = intent_event.get('confidence')
    try:
        confidence = float(confidence) if confidence is not None else None
    except (TypeError, ValueError):
        confidence = None

    session_id = _clean_text(conversation.session_id)
    metadata = conversation.metadata if isinstance(conversation.metadata, dict) else {}
    chat_id = _clean_text(payload.get('chat_id')) or _clean_text(metadata.get('chat_id'))

    resolved_intent = _clean_text(parsed_intent) or event_type or intent_detail or flowise_intent
    latest_question = _clean_text(_extract_latest_user_question(session_id))
    resolved_question = latest_question or _clean_text(user_question) or event_text

    resolved_response = _clean_text(bot_response)
    resolved_reply_source = _clean_text(reply_source)
    if fallback_response_from_messages and not resolved_response:
        resolved_response, inferred_source = _extract_latest_bot_response(session_id)
        if not resolved_reply_source:
            resolved_reply_source = inferred_source

    duplicate_record = _find_recent_duplicate_record(
        session_id=session_id,
        payload=payload,
        resolved_intent=resolved_intent,
        flowise_intent=flowise_intent,
        intent_detail=intent_detail,
        intent_detail_user=intent_detail_user,
        intent_detail_bot=intent_detail_bot,
        event_type=event_type,
        event_text=event_text,
        resolved_question=resolved_question,
    )
    if duplicate_record:
        update_fields = []

        # Bản ghi cũ (tạo trước khi có scoping) chưa có công ty — vá luôn ở đây
        # để nó xuất hiện lại đúng tenant thay vì bị lọc mất.
        conversation_company_id = getattr(conversation, 'company_id', None)
        if duplicate_record.company_id is None and conversation_company_id:
            duplicate_record.company_id = conversation_company_id
            update_fields.append('company')

        if flowise_intent and duplicate_record.flowise_intent != flowise_intent:
            duplicate_record.flowise_intent = flowise_intent
            update_fields.append('flowise_intent')
        if resolved_intent and duplicate_record.intent != resolved_intent:
            duplicate_record.intent = resolved_intent
            update_fields.append('intent')
        if intent_detail and duplicate_record.intent_detail != intent_detail:
            duplicate_record.intent_detail = intent_detail
            update_fields.append('intent_detail')
        if intent_detail_user and duplicate_record.intent_detail_user != intent_detail_user:
            duplicate_record.intent_detail_user = intent_detail_user
            update_fields.append('intent_detail_user')
        if intent_detail_bot and duplicate_record.intent_detail_bot != intent_detail_bot:
            duplicate_record.intent_detail_bot = intent_detail_bot
            update_fields.append('intent_detail_bot')
        if event_type and duplicate_record.event_type != event_type:
            duplicate_record.event_type = event_type
            update_fields.append('event_type')
        if event_text and duplicate_record.event_text != event_text:
            duplicate_record.event_text = event_text
            update_fields.append('event_text')
        if confidence is not None and duplicate_record.confidence != confidence:
            duplicate_record.confidence = confidence
            update_fields.append('confidence')
        if event_entities and duplicate_record.entities != event_entities:
            duplicate_record.entities = event_entities
            update_fields.append('entities')
        if isinstance(stop_bot, bool) and duplicate_record.stop_bot != stop_bot:
            duplicate_record.stop_bot = stop_bot
            update_fields.append('stop_bot')
        if resolved_question and (
            not _clean_text(duplicate_record.user_question) or
            _is_placeholder_question(duplicate_record, duplicate_record.user_question)
        ):
            if duplicate_record.user_question != resolved_question:
                duplicate_record.user_question = resolved_question
                update_fields.append('user_question')
        if resolved_response and not _clean_text(duplicate_record.bot_response):
            duplicate_record.bot_response = resolved_response
            update_fields.append('bot_response')
        if resolved_reply_source and not _clean_text(duplicate_record.reply_source):
            duplicate_record.reply_source = resolved_reply_source
            update_fields.append('reply_source')
        if original_mid and not _clean_text(duplicate_record.original_mid):
            duplicate_record.original_mid = _clean_text(original_mid)
            update_fields.append('original_mid')

        payload_snapshot = _json_safe(payload)
        if payload_snapshot and duplicate_record.payload != payload_snapshot:
            duplicate_record.payload = payload_snapshot
            update_fields.append('payload')

        if update_fields:
            update_fields.append('updated_at')
            duplicate_record.save(update_fields=update_fields)

        logger.info(
            "FlowiseIntentRecord deduped: session=%s existing_id=%s",
            session_id,
            duplicate_record.id
        )
        return duplicate_record

    try:
        record = FlowiseIntentRecord.objects.create(
            company_id=getattr(conversation, 'company_id', None),
            conversation=conversation,
            session_id=session_id,
            chat_id=chat_id,
            channel=_clean_text(conversation.channel) or 'web',
            flowise_intent=flowise_intent,
            intent=resolved_intent,
            intent_detail=intent_detail,
            intent_detail_user=intent_detail_user,
            intent_detail_bot=intent_detail_bot,
            event_type=event_type,
            event_text=event_text,
            confidence=confidence,
            entities=event_entities,
            stop_bot=stop_bot if isinstance(stop_bot, bool) else None,
            user_question=resolved_question,
            bot_response=resolved_response,
            reply_source=resolved_reply_source,
            original_mid=_clean_text(original_mid),
            payload=_json_safe(payload),
        )
    except Exception as exc:
        logger.warning(
            "Failed to save FlowiseIntentRecord session=%s error=%s",
            session_id,
            exc
        )
        return None

    from core.automation import run_automations

    run_automations(
        'intent_matched',
        conversation,
        extra={
            'intent': resolved_intent or intent_detail or flowise_intent,
            'confidence': confidence,
            'message_text': resolved_question,
        },
    )
    if confidence is not None:
        run_automations(
            'bot_unsure',
            conversation,
            extra={
                'intent': resolved_intent,
                'confidence': confidence,
                'message_text': resolved_question,
            },
        )
    return record


def attach_flowise_bot_reply(
    *,
    session_id,
    bot_response,
    reply_source='flowise-bot',
    original_mid='',
    user_question='',
):
    """
    Attach bot response to most recent FlowiseIntentRecord for this session.
    Prefer latest pending item without bot_response to avoid overwriting old rows.
    """
    session_id = _clean_text(session_id)
    bot_response = _clean_text(bot_response)
    if not session_id or not bot_response:
        return None

    cutoff = timezone.now() - timedelta(minutes=20)
    queryset = FlowiseIntentRecord.objects.filter(
        session_id=session_id,
        created_at__gte=cutoff
    ).order_by('-created_at')

    record = queryset.filter(bot_response='').first() or queryset.first()
    if not record:
        return None

    update_fields = []
    if record.bot_response != bot_response:
        record.bot_response = bot_response
        update_fields.append('bot_response')

    cleaned_source = _clean_text(reply_source)
    if cleaned_source and record.reply_source != cleaned_source:
        record.reply_source = cleaned_source
        update_fields.append('reply_source')

    cleaned_mid = _clean_text(original_mid)
    if cleaned_mid and record.original_mid != cleaned_mid:
        record.original_mid = cleaned_mid
        update_fields.append('original_mid')

    cleaned_question = _clean_text(user_question)
    if cleaned_question and not _clean_text(record.user_question):
        record.user_question = cleaned_question
        update_fields.append('user_question')

    latest_question = _clean_text(_extract_latest_user_question(session_id))
    if latest_question and (
        not _clean_text(record.user_question)
        or _is_placeholder_question(record, record.user_question)
    ):
        if record.user_question != latest_question:
            record.user_question = latest_question
            if 'user_question' not in update_fields:
                update_fields.append('user_question')

    if update_fields:
        update_fields.append('updated_at')
        record.save(update_fields=update_fields)

    return record
