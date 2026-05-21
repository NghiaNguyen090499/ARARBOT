"""
Facebook Integration Views
Handles OAuth callbacks and webhook endpoints
"""
import json
import hmac
import hashlib
import requests
import logging
import traceback
import time
from uuid import UUID
from datetime import datetime, timedelta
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
from django.db.models import Q

from core.facebook_models import FacebookPage
from core.facebook_oauth import FacebookOAuthClient, create_or_update_page_from_oauth
from core.flowise_utils import format_flowise_message, strip_markdown
from core.flowise_intent_utils import attach_flowise_bot_reply
from core.flowise_log_utils import save_flowise_log
from core.image_extraction import extract_image_context_from_attachments
from core.kpi import bot_reply_asks_for_phone, mark_conversation_escalated
from core.models import Conversation, Message
from core.network_security import build_flowise_prediction_url, validate_outbound_url
from core.views import sync_broadcast_message_to_websocket, sync_broadcast_new_conversation_to_dashboard
from core.utils import normalize_message_text_for_dedupe, parse_timestamp_ms, should_ask_for_phone

logger = logging.getLogger(__name__)

# Temporary switch for testing: bypass template handoff replies
# and force chatbot responses to come from Flowise API.
FACEBOOK_BYPASS_TEMPLATE_MODE = getattr(settings, 'FACEBOOK_BYPASS_TEMPLATE_MODE', False)


def _is_truthy_flag(value):
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    if isinstance(value, str):
        return value.strip().lower() in {'true', '1', 'yes', 'y', 'on'}
    return False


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


def _enqueue_facebook_image_batch(conversation, incoming_message):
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
    if not flowise_question:
        return False

    session_id = conversation.session_id
    customer_context = customer_context if customer_context is not None else get_customer_context(conversation)
    metadata_before = conversation.metadata if isinstance(conversation.metadata, dict) else {}
    webhook_marker_before = metadata_before.get('flowise_webhook_updated_at')
    bot_reply = get_flowise_response(flowise_question, session_id, customer_context, message_ts)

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
        raw__original_mid=mid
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
        raw__original_mid=mid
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
        queryset = FacebookPage.objects.filter(is_active=True)
        if not request.user.is_superuser:
            queryset = queryset.filter(user=request.user)
        
        pages = list(queryset.order_by('-created_at'))
        
        # Calculate stats
        active_pages = sum(1 for p in pages if p.is_token_valid)
        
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
            'active_pages': active_pages,
            'total_conversations': total_conversations,
            'total_messages': total_messages,
        }
        
        return render(request, 'core/facebook_pages_manage.html', context)
        
    except Exception as e:
        logger.error(f"Error in facebook_pages_manage: {e}")
        logger.error(traceback.format_exc())
        messages.error(request, f'Lá»—i: {str(e)}')
        return redirect('/')


# ============================================================================
# Facebook Messages View
# ============================================================================

@require_http_methods(["GET"])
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
        
        # Get all Facebook conversations
        conversations = Conversation.objects.filter(channel='facebook').order_by('-last_message_at')
        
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
            try:
                # Try as string first
                conversations = conversations.filter(metadata__page_id=page_id_filter)
            except Exception as e:
                logger.warning(f"Error filtering by page_id {page_id_filter} as string: {e}")
                # Fallback: try as integer if page_id is numeric
                try:
                    page_id_int = int(page_id_filter)
                    conversations = conversations.filter(metadata__page_id=page_id_int)
                except (ValueError, Exception) as e2:
                    # If both fail, filter in Python after querying
                    logger.warning(f"Could not filter by page_id {page_id_filter} in DB, filtering in Python: {e2}")
                    # We'll filter in Python after pagination
                    pass
    except Exception as e:
        logger.error(f"Error in facebook_messages view: {e}")
        logger.error(traceback.format_exc())
        from django.contrib import messages
        messages.error(request, f'Lá»—i khi táº£i dá»¯ liá»‡u: {str(e)}')
        conversations = Conversation.objects.filter(channel='facebook').order_by('-last_message_at')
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
    
    # Get all Facebook Pages for filter - filter theo user náº¿u Ä‘Ã£ Ä‘Äƒng nháº­p
    try:
        queryset = FacebookPage.objects.filter(is_active=True)
        if hasattr(request, 'user') and request.user.is_authenticated:
            queryset = queryset.filter(user=request.user)
        facebook_pages = list(queryset.order_by('-created_at'))
    except Exception as e:
        logger.error(f"Error loading Facebook Pages: {e}")
        facebook_pages = []
    
    # Get stats
    try:
        total_conversations = Conversation.objects.filter(channel='facebook').count()
        total_messages = Message.objects.filter(session_id__startswith='facebook:').count()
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
    
    # Get Facebook Page - use filter().first() to handle duplicates
    facebook_page = FacebookPage.objects.filter(page_id=page_id, is_active=True).first()
    if not facebook_page:
        from django.http import Http404
        raise Http404("Facebook Page not found")
    
    # Check permission - user pháº£i cÃ³ quyá»n truy cáº­p page nÃ y
    if request.user.is_authenticated:
        # Náº¿u user khÃ´ng pháº£i superuser, kiá»ƒm tra quyá»n
        if not request.user.is_superuser:
            # Kiá»ƒm tra xem user cÃ³ quyá»n truy cáº­p page nÃ y khÃ´ng
            if facebook_page.user and facebook_page.user != request.user:
                # Kiá»ƒm tra qua company
                if facebook_page.company:
                    from core.admin_models import get_user_company
                    user_company = get_user_company(request.user)
                    if not user_company or user_company != facebook_page.company:
                        from django.contrib import messages
                        messages.error(request, 'Báº¡n khÃ´ng cÃ³ quyá»n truy cáº­p page nÃ y')
                        return redirect('/')
    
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
    queryset = FacebookPage.objects.filter(is_active=True)
    if request.user.is_authenticated and not request.user.is_superuser:
        queryset = queryset.filter(user=request.user)
    all_pages = queryset.order_by('-created_at')
    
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
        flowise_url = getattr(settings, 'FLOWISE_API_BASE', 'https://chat.mobilecity.vn/api/v1/prediction/')
        flow_id = getattr(settings, 'FLOWISE_FLOW_ID', '604bb28a-c81b-4b46-aa0b-dff1d8f667b7')
        api_token = getattr(settings, 'FLOWISE_API_TOKEN', 'L3kmxY4fmPOsjLSqt6gWTT3oomP-nFymejDrnnsXoiU')
        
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
        'facebook_pages': FacebookPage.objects.filter(is_active=True).order_by('-created_at'),
        'flowise_url': getattr(settings, 'FLOWISE_API_BASE', 'https://chat.mobilecity.vn/api/v1/prediction/'),
        'flow_id': getattr(settings, 'FLOWISE_FLOW_ID', '604bb28a-c81b-4b46-aa0b-dff1d8f667b7'),
        'webhook_verify_token': getattr(settings, 'FACEBOOK_WEBHOOK_VERIFY_TOKEN', 'facebook_verify_token_2024'),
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
        Náº¿u gáº·p lá»—i (#3) Application does not have the capability, cáº§n:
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
        
        # PSID há»£p lá»‡ thÆ°á»ng lÃ  sá»‘ dÃ i (Ã­t nháº¥t 10 chá»¯ sá»‘)
        # Bá» qua náº¿u quÃ¡ ngáº¯n hoáº·c khÃ´ng pháº£i sá»‘
        if len(psid) < 10 or not psid.isdigit():
            logger.debug(f"Skipping invalid PSID format: {psid}")
            return None
        
        token = page.get_valid_token()
        if not token:
            logger.debug(f"No valid token to get user profile for {psid}")
            return None
        
        url = f'https://graph.facebook.com/v24.0/{psid}'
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
            # Chá»‰ log warning cho lá»—i permission hoáº·c lá»—i thá»±c sá»±, khÃ´ng log cho test data
            try:
                error_data = response.json()
                error_msg = error_data.get('error', {}).get('message', '')
                error_code = error_data.get('error', {}).get('code', '')
                
                # Kiá»ƒm tra lá»—i permission (#3) - Application does not have the capability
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
                    # Return None Ä‘á»ƒ webhook biáº¿t lÃ  lá»—i permission
                    return None
                # Bá» qua má»™t sá»‘ lá»—i phá»• biáº¿n (object khÃ´ng tá»“n táº¡i, permission, etc.)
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
                'name': customer.name or '',
                'phone': customer.phone or '',
                'products_latest': customer.products_latest or '',
                'products_list': customer.products_list or [],
                'products_interested': products_interested,
            }
            
            print(f"âœ… Customer context: {context}")
            
        except Customer.DoesNotExist:
            # Customer chÆ°a cÃ³ trong CSDL
            customer_exists = False
            context = {
                'customer_exists': False,
                'name': '',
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

@csrf_exempt
@require_http_methods(["GET"])
def facebook_oauth_list_apps(request):
    """
    Get list of Facebook apps with App ID and App Secret for dropdown
    GET /facebook/oauth/apps/
    """
    try:
        pages = FacebookPage.objects.filter(
            app_id__isnull=False
        ).exclude(
            app_id=''
        ).exclude(
            app_secret=''
        ).values('app_id', 'app_secret', 'page_name', 'page_id').order_by('app_id', '-created_at')
        
        apps = []
        seen_app_ids = set()
        
        for page in pages:
            app_id = page['app_id']
            if app_id not in seen_app_ids:
                seen_app_ids.add(app_id)
                apps.append({
                    'app_id': app_id,
                    'app_secret': page['app_secret'],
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
def facebook_oauth_start(request):
    """
    Start OAuth flow for Facebook Page
    """
    app_id = request.GET.get('app_id') or request.session.get('facebook_app_id') or getattr(settings, 'FACEBOOK_APP_ID', '')
    app_secret = request.GET.get('app_secret') or request.session.get('facebook_app_secret') or getattr(settings, 'FACEBOOK_APP_SECRET', '')
    target_page_id = (request.GET.get('page_id') or '').strip()
    target_record_id = (request.GET.get('target_id') or '').strip()
    target_page = None

    if target_record_id:
        try:
            target_page = FacebookPage.objects.only('id', 'app_id', 'app_secret').get(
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
            page = FacebookPage.objects.filter(
                app_id__isnull=False
            ).exclude(app_id='').exclude(app_secret='').first()
            if page:
                app_id = page.app_id
                app_secret = page.app_secret
        except Exception:
            pass
    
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
    
    oauth_client = FacebookOAuthClient(app_id, app_secret)
    auth_url, state = oauth_client.get_authorization_url()
    
    request.session['facebook_oauth_state'] = state
    
    return redirect(auth_url)


@require_http_methods(["GET"])
def facebook_oauth_connect(request):
    """
    Simple endpoint to connect Facebook Page
    """
    return redirect('/facebook/oauth/start/')


@require_http_methods(["GET"])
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
        
        app_id = request.session.get('facebook_app_id')
        app_secret = request.session.get('facebook_app_secret')
        target_page_id = request.session.get('facebook_target_page_id')
        target_record_id = request.session.get('facebook_target_record_id')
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
                target_page = FacebookPage.objects.select_related('company', 'user').get(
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
        request.session.pop('facebook_target_page_id', None)
        request.session.pop('facebook_target_record_id', None)


@csrf_exempt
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
        
        active_pages = FacebookPage.objects.filter(is_active=True)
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
                    page = get_active_facebook_page(page_id=page_id)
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


@csrf_exempt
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

    if page_id:
        pages = FacebookPage.objects.filter(page_id=str(page_id).strip(), is_active=True)
    else:
        pages = FacebookPage.objects.filter(is_active=True)
        if request.user.is_authenticated:
            pages = pages.filter(user=request.user)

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

        conv_url = f"https://graph.facebook.com/v19.0/{page.page_id}/conversations"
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
                    'channel': 'facebook',
                    'user_id': psid,
                    'mode': 'bot',
                    'metadata': {
                        'page_id': page.page_id,
                        'page_name': page.page_name,
                        'fb_conversation_id': conv_id,
                        'user_name': user_participant.get('name', ''),
                    }
                }
            )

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

            msg_url = f"https://graph.facebook.com/v19.0/{conv_id}/messages"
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
            verify_token = getattr(settings, 'FACEBOOK_WEBHOOK_VERIFY_TOKEN', 'facebook_verify_token_2024')
            if page_id:
                try:
                    page = get_active_facebook_page(page_id=page_id)
                    if page:
                        verify_token = page.webhook_verify_token or verify_token
                except Exception:
                    pass
            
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
        
        # Debug: In ra webhook payload tá»« Facebook
        logger.info(f"ðŸ“¥ Facebook Webhook received: {json.dumps(data, ensure_ascii=False, indent=2)}")
        
        entries = data.get('entry', [])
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
        return JsonResponse({'error': str(e)}, status=500)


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
                'channel': 'facebook',
                'user_id': psid,
                'mode': 'bot',
                'metadata': {
                    'page_id': page.page_id,
                    'page_name': page.page_name,
                }
            }
        )
        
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

        # Backward-compatible: restore bot mode if previously auto-switched by Flowise
        if conversation.mode == 'human' and conversation.assignee == 'flowise':
            conversation.mode = 'bot'
            conversation.assignee = None
            logger.info(f"Restored conversation to bot mode: {session_id}")

        conversation.last_message_at = timezone.now()
        conversation.save()
        
        # Broadcast new conversation to dashboard if this is a new one
        if created:
            try:
                conv_data = {
                    'session_id': session_id,
                    'channel': 'facebook',
                    'user_id': psid,
                    'mode': 'bot',
                    'metadata': conversation.metadata,
                    'created_at': conversation.created_at.isoformat() if conversation.created_at else None,
                    'last_message_at': conversation.last_message_at.isoformat() if conversation.last_message_at else None,
                }
                sync_broadcast_new_conversation_to_dashboard(conv_data)
            except Exception as e:
                logger.warning(f"Failed to broadcast new conversation: {e}")
        
        # Save message
        message_ts = parse_timestamp_ms(timestamp) if timestamp else timezone.now()
        
        incoming_message = Message.objects.create(
            session_id=session_id,
            direction='in',
            type=message_type,
            text=stored_text,
            attachments=attachments,
            raw=event,
            ts=message_ts
        )
        logger.info(
            "Saved Facebook incoming message session=%s mid=%s type=%s attachments=%s",
            session_id,
            mid or 'N/A',
            message_type,
            len(attachments),
        )
        
        # Broadcast to WebSocket
        try:
            websocket_message = {
                'id': str(incoming_message.id),
                'session_id': session_id,
                'direction': 'in',
                'type': message_type,
                'text': stored_text,
                'attachments': attachments,
                'raw': event,
                'ts': message_ts.isoformat(),
                'created_at': incoming_message.created_at.isoformat(),
            }
            sync_broadcast_message_to_websocket(session_id, websocket_message)
        except Exception:
            pass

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

        if conversation.mode == 'bot' and attachments:
            if _enqueue_facebook_image_batch(conversation, incoming_message):
                return

        if conversation.mode == 'bot' and text and not attachments and _has_active_pending_image_batch(conversation):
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
                'channel': 'facebook',
                'user_id': user_psid,
                'mode': 'bot',
                'metadata': {
                    'page_id': page.page_id,
                    'page_name': page.page_name,
                }
            }
        )
        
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
                'is_echo': True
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
        except Exception:
            pass
        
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


def get_flowise_response(question, session_id, customer_context=None, message_time=None, page=None):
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
        flowise_url = (
            page_flowise_config.get('api_base')
            or getattr(settings, 'FLOWISE_API_BASE', '')
        )
        flow_id = (
            page_flowise_config.get('flow_id')
            or getattr(settings, 'FLOWISE_FLOW_ID', '')
        )
        api_token = (
            page_flowise_config.get('api_token')
            or getattr(settings, 'FLOWISE_API_TOKEN', '')
        )
        flowise_timeout = getattr(settings, 'FLOWISE_REQUEST_TIMEOUT', None)
        if page_flowise_config.get('request_timeout') is not None:
            flowise_timeout = page_flowise_config.get('request_timeout')

        allowed_hosts = page_flowise_config.get('allowed_hosts')
        if allowed_hosts is None:
            allowed_hosts = getattr(settings, 'FLOWISE_ALLOWED_HOSTS', [])

        allow_private_hosts = page_flowise_config.get('allow_private_hosts')
        if allow_private_hosts is None:
            allow_private_hosts = getattr(settings, 'FLOWISE_ALLOW_PRIVATE_HOSTS', False)

        if not flowise_url or not flow_id:
            logger.error("Missing Flowise configuration: FLOWISE_API_BASE/FLOWISE_FLOW_ID")
            return None

        url = build_flowise_prediction_url(flowise_url, flow_id)
        ok_url, reason = validate_outbound_url(
            url,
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

        payload = {
            'question': final_question,
            'overrideConfig': {
                'sessionId': session_id
            }
        }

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
                    
                    # ðŸ“ LÆ°u log vÃ o database (giá»‘ng nhÆ° Zalo)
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
                    
                # LÆ°u log lá»—i vÃ o database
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
                
                # LÆ°u log lá»—i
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
