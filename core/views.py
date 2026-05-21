"""
Views for chatdash core app
"""
import json
import logging
import re
import time
from collections import Counter
from datetime import datetime, timedelta, timezone as dt_timezone
from urllib.parse import urlencode
from django.shortcuts import render, get_object_or_404, redirect
from django.http import JsonResponse, HttpResponse, StreamingHttpResponse
from django.views.decorators.http import require_http_methods
from django.views.decorators.csrf import csrf_protect, csrf_exempt
from django.core.paginator import Paginator
from django.conf import settings
from django.core.cache import cache
from django.db import connection
from django.db.models import Q, Count, OuterRef, Subquery, IntegerField, Value, Exists, Sum
from django.db.models.functions import Coalesce, TruncDate
from django.contrib.auth import authenticate, login as auth_login, logout as auth_logout
from django.contrib.auth.decorators import login_required
from django.contrib import messages
from django.utils import timezone
from django.db import transaction
from django.urls import reverse
from .models import (
    AIUsageCost,
    Conversation,
    ConversationKPIEvent,
    Message,
    Label,
    BotConfig,
    BotDocument,
    Customer,
    ApiToken,
)
from .sales_models import SalesCustomer, SalesLead

from .decorators import require_bearer_token
from .integrations import send_message_by_channel
from .flowise_intent_utils import save_flowise_intent_record
from .kpi import (
    QUALIFIED_LEAD_STATUSES,
    find_latest_open_lead_for_conversation,
    mark_address_collected,
    mark_conversation_escalated,
    mark_first_human_followup,
    mark_full_db_if_ready,
    mark_lead_created,
    mark_lead_qualified,
    mark_need_collected,
    mark_phone_collected,
)
from .utils import (
    exclude_hidden_duplicate_messages,
    filter_redundant_facebook_outbound_messages,
    now_utc,
    parse_iso,
    parse_timestamp_ms,
    to_iso,
)
from channels.layers import get_channel_layer
from asyncio import run

# Import for Excel export
try:
    import openpyxl
    from openpyxl.styles import Font, Alignment, PatternFill
    EXCEL_AVAILABLE = True
except ImportError:
    EXCEL_AVAILABLE = False

logger = logging.getLogger(__name__)

BOT_OUTBOUND_SOURCES = {
    'flowise-bot',
    'stop-bot-handoff',
    'fallback-bot',
    'flowise_webhook',
    'flowise_webhook_fallback',
}


# ========== WEBSOCKET UTILITIES ==========


@csrf_exempt
@require_http_methods(["GET", "HEAD", "OPTIONS"])
def healthz(request):
    return JsonResponse(
        {
            'ok': True,
            'status': 'healthy',
            'service': 'chatdash',
            'timestamp': timezone.now().isoformat(),
        },
        json_dumps_params={"ensure_ascii": False}
    )


@csrf_exempt
@require_http_methods(["GET", "HEAD", "OPTIONS"])
def readyz(request):
    checks = {}
    errors = {}

    try:
        connection.ensure_connection()
        checks['database'] = True
    except Exception as exc:
        checks['database'] = False
        errors['database'] = str(exc)

    if getattr(settings, 'READINESS_CHECK_CACHE', True):
        try:
            cache_key = 'readyz:cache'
            cache.set(cache_key, 'ok', timeout=5)
            checks['cache'] = cache.get(cache_key) == 'ok'
            if not checks['cache']:
                errors['cache'] = 'Cache read-after-write failed'
        except Exception as exc:
            checks['cache'] = False
            errors['cache'] = str(exc)

    if getattr(settings, 'READINESS_CHECK_REDIS', False) and not getattr(settings, 'READINESS_CHECK_CACHE', True):
        checks['redis'] = bool(getattr(settings, 'REDIS_URL', ''))

    if getattr(settings, 'READINESS_CHECK_CELERY', False):
        checks['celery'] = True

    ok = all(checks.values()) if checks else True
    payload = {
        'ok': ok,
        'status': 'ready' if ok else 'not_ready',
        'service': 'chatdash',
        'timestamp': timezone.now().isoformat(),
        'checks': checks,
    }
    if errors:
        payload['errors'] = errors

    return JsonResponse(payload, status=200 if ok else 503, json_dumps_params={"ensure_ascii": False})

async def broadcast_message_to_websocket(session_id, message_data):
    """
    Broadcast message to WebSocket clients
    """
    try:
        channel_layer = get_channel_layer()
        # Sanitize session_id for group name (same as in consumer)
        safe_session_id = session_id.replace(':', '_').replace('/', '_').replace(' ', '_')
        room_group_name = f'conversation_{safe_session_id}'
        
        # Send to conversation group
        await channel_layer.group_send(
            room_group_name,
            {
                'type': 'message_update',
                'message': message_data
            }
        )
        
        # Also broadcast to dashboard for real-time updates
        await channel_layer.group_send(
            'dashboard_updates',
            {
                'type': 'new_message',
                'message': message_data
            }
        )
        
        print(f"âœ… Broadcasted message to WebSocket: {session_id}")
    except Exception as e:
        print(f"âŒ Error broadcasting to WebSocket: {e}")

def sync_broadcast_message_to_websocket(session_id, message_data):
    """
    Synchronous wrapper for WebSocket broadcasting
    """
    try:
        run(broadcast_message_to_websocket(session_id, message_data))
    except Exception as e:
        print(f"âŒ Error in sync WebSocket broadcast: {e}")

async def broadcast_conversation_update_to_dashboard(conversation_data):
    """
    Broadcast conversation update to dashboard
    """
    try:
        channel_layer = get_channel_layer()
        
        await channel_layer.group_send(
            'dashboard_updates',
            {
                'type': 'conversation_update',
                'conversation': conversation_data
            }
        )
        print(f"âœ… Broadcasted conversation update to dashboard")
    except Exception as e:
        print(f"âŒ Error broadcasting conversation update: {e}")

def sync_broadcast_conversation_update_to_dashboard(conversation_data):
    """
    Synchronous wrapper for conversation update broadcasting
    """
    try:
        run(broadcast_conversation_update_to_dashboard(conversation_data))
    except Exception as e:
        print(f"âŒ Error in sync conversation broadcast: {e}")
async def broadcast_new_conversation_to_dashboard(conversation_data):
    """
    Broadcast new conversation to dashboard when a new user messages
    """
    try:
        channel_layer = get_channel_layer()
        
        await channel_layer.group_send(
            'dashboard_updates',
            {
                'type': 'new_conversation',
                'conversation': conversation_data
            }
        )
        print(f"âœ… Broadcasted new conversation to dashboard: {conversation_data.get('session_id')}")
    except Exception as e:
        print(f"âŒ Error broadcasting new conversation: {e}")

def sync_broadcast_new_conversation_to_dashboard(conversation_data):
    """
    Synchronous wrapper for new conversation broadcasting
    """
    try:
        run(broadcast_new_conversation_to_dashboard(conversation_data))
    except Exception as e:
        print(f"âŒ Error in sync new conversation broadcast: {e}")


def _parse_flowise_stop_bot_flag(value):
    """
    Normalize stop_bot flag from Flowise payload.
    Accepts bool, number, or common string forms.
    """
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    if isinstance(value, str):
        normalized = value.strip().lower()
        if normalized in {'true', '1', 'yes', 'y', 'on'}:
            return True
        if normalized in {'false', '0', 'no', 'n', 'off'}:
            return False
    return None


def _apply_flowise_control_flags(conversation, metadata, payload):
    """
    Handle Flowise control flags (e.g., stop_bot) and return update_fields.
    """
    update_fields = []
    stop_bot_value = _parse_flowise_stop_bot_flag(payload.get('stop_bot'))

    if stop_bot_value is None:
        return update_fields

    metadata['stop_bot'] = stop_bot_value
    metadata['stop_bot_updated_at'] = timezone.now().isoformat()
    update_fields.append('metadata')

    # KhÃ´ng chuyá»ƒn conversation sang human.
    # Chá»‰ lÆ°u cá» metadata Ä‘á»ƒ cÃ¡c channel handler tá»± quyáº¿t Ä‘á»‹nh cÃ¡ch reply.
    #
    # Backward-compatible: náº¿u trÆ°á»›c Ä‘Ã¢y Ä‘Ã£ bá»‹ auto-set sang human bá»Ÿi Flowise
    # (assignee='flowise'), thÃ¬ Ä‘Æ°a vá» bot Ä‘á»ƒ trÃ¡nh khÃ³a luá»“ng auto-reply.
    if conversation.mode == 'human' and conversation.assignee == 'flowise':
        conversation.mode = 'bot'
        update_fields.append('mode')
        conversation.assignee = None
        update_fields.append('assignee')
        print(
            f"ðŸ”„ Flowise control: restored conversation {conversation.session_id} to mode=bot "
            f"(stop_bot={stop_bot_value})"
        )

    return update_fields




# ========== AUTHENTICATION VIEWS ==========

@csrf_protect
def login_view(request):
    """
    Login view - handles both GET (show form) and POST (process login)
    Náº¿u Ä‘Ã£ Ä‘Äƒng nháº­p, tá»± Ä‘á»™ng redirect theo loáº¡i user
    """
    # Náº¿u Ä‘Ã£ Ä‘Äƒng nháº­p, redirect theo loáº¡i user
    if request.user.is_authenticated:
        if request.user.is_superuser:
            return redirect('/admin-console/')
        else:
            from core.admin_models import get_user_company
            company = get_user_company(request.user)
            if company and company.slug:
                return redirect(f'/{company.slug}/')
            else:
                # User khÃ´ng cÃ³ cÃ´ng ty - hiá»ƒn thá»‹ thÃ´ng bÃ¡o nhÆ°ng váº«n á»Ÿ trang login
                messages.warning(request, 'Tài khoản của bạn chưa được gán vào công ty nào. Vui lòng liên hệ quản trị viên.')
                # Render trang login vá»›i thÃ´ng bÃ¡o
                return render(request, 'core/login.html')
    
    if request.method == 'POST':
        username = request.POST.get('username')
        password = request.POST.get('password')
        
        user = authenticate(request, username=username, password=password)
        
        if user is not None:
            auth_login(request, user)
            messages.success(request, f'ChÃ o má»«ng trá»Ÿ láº¡i, {user.username}!')
            
            # Redirect theo loáº¡i user
            if user.is_superuser:
                return redirect('/admin-console/')
            else:
                from core.admin_models import get_user_company
                company = get_user_company(user)
                if company and company.slug:
                    return redirect(f'/{company.slug}/')
                else:
                    # User khÃ´ng cÃ³ cÃ´ng ty - hiá»ƒn thá»‹ thÃ´ng bÃ¡o vÃ  á»Ÿ láº¡i trang login
                    messages.warning(request, 'TÃ i khoáº£n cá»§a báº¡n chÆ°a Ä‘Æ°á»£c gÃ¡n vÃ o cÃ´ng ty nÃ o. Vui lÃ²ng liÃªn há»‡ quáº£n trá»‹ viÃªn.')
                    # Render láº¡i trang login vá»›i thÃ´ng bÃ¡o
                    return render(request, 'core/login.html')
        else:
            messages.error(request, 'TÃªn Ä‘Äƒng nháº­p hoáº·c máº­t kháº©u khÃ´ng Ä‘Ãºng!')
            return redirect('login')
    
    # GET: Hiá»ƒn thá»‹ trang Ä‘Äƒng nháº­p
    return render(request, 'core/login.html')


def logout_view(request):
    """
    Logout view
    """
    auth_logout(request)
    messages.success(request, 'ÄÃ£ Ä‘Äƒng xuáº¥t thÃ nh cÃ´ng!')
    return redirect('login')


# ========== PAGE VIEWS ==========

def solution_landing(request):
    """Landing page giới thiệu giải pháp ChatDash — public, không cần đăng nhập."""
    return render(request, 'core/solution_landing.html')


def _filter_redundant_facebook_echo_messages(messages, window_seconds=60):
    """
    Backward-compatible wrapper.
    Hide redundant outbound copies imported from Facebook webhook / Graph API
    when the original outbound row already exists.
    """
    return filter_redundant_facebook_outbound_messages(messages, window_seconds=window_seconds)


def _get_outbound_sender_kind(raw):
    """
    Classify outbound messages for dashboard display.
    Business rule:
    - Automated replies from Flowise / server-side bot sources => bot
    - Other outbound sources => human
    - Legacy rows without source stay as bot
    """
    source = raw.get('source') if isinstance(raw, dict) else ''
    if not source:
        return 'bot'
    return 'bot' if source in BOT_OUTBOUND_SOURCES else 'human'


def _get_facebook_messaging_window_error(conversation):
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
    if age <= timedelta(hours=24):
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

def dashboard(request):
    """
    Main dashboard - redirect Ä‘áº¿n trang phÃ¹ há»£p
    - Náº¿u chÆ°a Ä‘Äƒng nháº­p â†’ redirect Ä‘áº¿n trang Ä‘Äƒng nháº­p
    - Náº¿u lÃ  superuser â†’ redirect Ä‘áº¿n admin console
    - Náº¿u lÃ  user cÃ´ng ty â†’ redirect Ä‘áº¿n company dashboard
    """
    # Náº¿u chÆ°a Ä‘Äƒng nháº­p, redirect Ä‘áº¿n trang Ä‘Äƒng nháº­p
    if not request.user.is_authenticated:
        return redirect('login')
    
    # Náº¿u Ä‘Ã£ Ä‘Äƒng nháº­p, redirect theo loáº¡i user
    if request.user.is_superuser:
        return redirect('/admin-console/')
    else:
        from core.admin_models import get_user_company
        company = get_user_company(request.user)
        if company and company.slug:
            return redirect(f'/{company.slug}/')
        else:
            messages.warning(request, 'TÃ i khoáº£n cá»§a báº¡n chÆ°a Ä‘Æ°á»£c gÃ¡n vÃ o cÃ´ng ty nÃ o')
            return redirect('login')


def conversation_detail(request, session_id):
    """
    Conversation detail page showing messages and input
    Requires authentication
    """
    # Check if user is authenticated
    if not request.user.is_authenticated:
        messages.error(request, 'Vui lÃ²ng Ä‘Äƒng nháº­p Ä‘á»ƒ xem chi tiáº¿t há»™i thoáº¡i')
        return redirect('/')
    
    conversation = get_object_or_404(Conversation, session_id=session_id)
    conversation_messages_qs = exclude_hidden_duplicate_messages(
        Message.objects.filter(session_id=session_id)
    ).order_by('ts')
    conversation_messages = _filter_redundant_facebook_echo_messages(list(conversation_messages_qs))
    for msg in conversation_messages:
        raw = msg.raw if isinstance(msg.raw, dict) else {}
        msg.outbound_sender_kind = _get_outbound_sender_kind(raw) if msg.direction == 'out' else ''
    conversation.last_seen_at = timezone.now()
    conversation.save(update_fields=['last_seen_at'])

    def _clean_text(value):
        if value is None:
            return ''
        text = str(value).strip()
        if not text:
            return ''
        if text.lower() in ('null', 'none', 'undefined', 'n/a', 'na'):
            return ''
        return text


    # Láº¥y danh sÃ¡ch há»™i thoáº¡i gáº§n Ä‘Ã¢y Ä‘á»ƒ hiá»ƒn thá»‹ á»Ÿ panel bÃªn trÃ¡i (giá»‘ng Zalo/Facebook)
    # âœ… Lá»c theo cÃ¹ng kÃªnh vá»›i conversation hiá»‡n táº¡i
    recent_conversations = list(
        Conversation.objects.filter(channel=conversation.channel).order_by('-last_message_at')[:25]
    )
    session_ids = [conv.session_id for conv in recent_conversations]

    if conversation.session_id not in session_ids:
        recent_conversations.insert(0, conversation)
        session_ids.insert(0, conversation.session_id)

    epoch = datetime(1970, 1, 1, tzinfo=dt_timezone.utc)
    unread_subquery = Message.objects.filter(
        session_id=OuterRef('session_id'),
        direction='in',
        ts__gt=Coalesce(OuterRef('last_seen_at'), Value(epoch)),
    ).values('session_id').annotate(cnt=Count('id')).values('cnt')
    unread_rows = Conversation.objects.filter(session_id__in=session_ids).annotate(
        unread_count=Coalesce(Subquery(unread_subquery, output_field=IntegerField()), Value(0))
    ).values('session_id', 'unread_count')
    unread_map = {row['session_id']: row['unread_count'] for row in unread_rows}

    # Map message cuá»‘i cÃ¹ng cho tá»«ng há»™i thoáº¡i
    last_messages = (
        Message.objects.filter(session_id__in=session_ids)
        .order_by('-ts')
    )
    last_message_map = {}
    for msg in last_messages:
        if msg.session_id not in last_message_map:
            last_message_map[msg.session_id] = msg

    # Chuáº©n bá»‹ dá»¯ liá»‡u hiá»ƒn thá»‹ cho tá»«ng há»™i thoáº¡i
    for conv in recent_conversations:
        metadata = conv.metadata or {}
        display_name = (
            _clean_text(metadata.get('user_name'))
            or _clean_text(metadata.get('customer_name'))
            or (f"User {conv.user_id[:8]}" if conv.user_id else conv.session_id)
        )
        conv.display_name = display_name
        conv.initials = ''.join(part[0] for part in display_name.split()[:2]).upper() if display_name else 'U'
        conv.last_message = last_message_map.get(conv.session_id)
        conv.unread_count = unread_map.get(conv.session_id, 0)

    metadata = conversation.metadata or {}
    tags = conversation.tags or []

    def _choose(*values):
        for val in values:
            cleaned = _clean_text(val)
            if cleaned:
                return cleaned
        return ''

    customer_name = _choose(
        metadata.get('user_name'),
        metadata.get('customer_name'),
        metadata.get('display_name'),
        metadata.get('name'),
        f"User {conversation.user_id[:8]}" if conversation.user_id else ''
    )
    customer_phone = _choose(
        metadata.get('customer_phone'),
        metadata.get('phone'),
        metadata.get('phone_number'),
        metadata.get('mobile')
    )
    # Náº¿u khÃ´ng tÃ¬m tháº¥y trong metadata, thá»­ extract tá»« tin nháº¯n
    if not customer_phone:
        customer_phone = _extract_phone_from_messages(conversation_messages)

    total_messages = len(conversation_messages)
    inbound_messages = [msg for msg in conversation_messages if msg.direction == 'in' and msg.text]
    outbound_agent_messages = [
        msg for msg in reversed(conversation_messages)
        if msg.direction == 'out' and msg.text and getattr(msg, 'outbound_sender_kind', '') == 'human'
    ]
    outbound_bot_messages = [
        msg for msg in reversed(conversation_messages)
        if msg.direction == 'out' and msg.text and getattr(msg, 'outbound_sender_kind', '') == 'bot'
    ]

    first_message_ts = conversation_messages[0].ts if conversation_messages else conversation.created_at
    last_message_ts = conversation_messages[-1].ts if conversation_messages else conversation.last_message_at
    first_seen = timezone.localtime(first_message_ts) if first_message_ts else None
    last_seen = timezone.localtime(last_message_ts) if last_message_ts else None

    recent_questions = [msg.text for msg in inbound_messages[-3:]] if inbound_messages else []
    recent_questions = list(reversed(recent_questions))

    last_agent_reply = outbound_agent_messages[0].text if outbound_agent_messages else ''
    last_bot_reply = outbound_bot_messages[0].text if outbound_bot_messages else ''

    highlight_topics = []
    for topic in (tags + [metadata.get('customer_needs'), metadata.get('intent'), metadata.get('product_name')]):
        if topic and topic not in highlight_topics:
            highlight_topics.append(topic)

    # Láº¥y nhu cáº§u khÃ¡ch hÃ ng tá»« metadata
    customer_needs = ''
    customer_needs_list = []
    if metadata:
        # Láº¥y list nhu cáº§u Ä‘áº§y Ä‘á»§
        customer_needs_list = _normalize_customer_needs_list(metadata.get('nhu_cau_khach_hang_list', []))
        if not customer_needs_list:
            # Fallback: láº¥y tá»« cÃ¡c trÆ°á»ng cÅ©
            single_need = (
                metadata.get('nhu_cau_khach_hang') or
                metadata.get('intent_khang_hang') or
                metadata.get('intent') or
                metadata.get('customer_intent')
            )
            if single_need and single_need != 'null' and single_need != 'ChÆ°a cung cáº¥p':
                customer_needs_list = [single_need]
        
        # Láº¥y nhu cáº§u má»›i nháº¥t Ä‘á»ƒ hiá»ƒn thá»‹ ngáº¯n gá»n
        if customer_needs_list:
            customer_needs = customer_needs_list[-1]  # Nhu cáº§u má»›i nháº¥t
        else:
            # Fallback: extract tá»« messages náº¿u khÃ´ng cÃ³ trong metadata
            customer_needs = _extract_customer_needs(conversation_messages)
            if customer_needs:
                customer_needs_list = [customer_needs]
    else:
        # Náº¿u khÃ´ng cÃ³ metadata, extract tá»« messages
        customer_needs = _extract_customer_needs(conversation_messages)
        if customer_needs:
            customer_needs_list = [customer_needs]
    
    customer_profile = {
        'name': customer_name,
        'phone': customer_phone,
        'channel': conversation.get_channel_display(),
        'session_id': conversation.session_id,
        'mode': conversation.get_mode_display(),
        'total_messages': total_messages,
        'inbound_count': len(inbound_messages),
        'outbound_count': total_messages - len(inbound_messages),
        'first_seen': first_seen,
        'last_seen': last_seen,
        'topics': highlight_topics,
        'customer_needs': customer_needs,  # Nhu cáº§u má»›i nháº¥t (ngáº¯n gá»n)
        'customer_needs_list': customer_needs_list,  # List Ä‘áº§y Ä‘á»§ nhu cáº§u
    }

    conversation_highlights = {
        'recent_questions': recent_questions,
        'last_agent_reply': last_agent_reply,
        'last_bot_reply': last_bot_reply if not last_agent_reply else '',
        'summary_note': _choose(metadata.get('last_outcome'), metadata.get('status_note'), metadata.get('customer_needs')),
    }

    context = {
        'conversation': conversation,
        'messages': conversation_messages,
        'recent_conversations': recent_conversations,
        'customer_profile': customer_profile,
        'conversation_highlights': conversation_highlights,
        'api_bearer_token': ApiToken.get_active_token_value(),
    }

    return render(request, 'core/conversation_detail.html', context)


# ========== REST API VIEWS ==========

@require_bearer_token
@require_http_methods(["GET"])
def api_info(request):
    """
    API info endpoint - returns basic API information
    """
    return JsonResponse({
        'ok': True,
        'api': 'Mobile City Chat Dashboard API',
        'version': '1.0.0',
        'endpoints': {
            'inbound': '/api_dashboard/inbound/',
            'send': '/api_dashboard/send/',
            'mode': '/api/mode/',
            'conversations': '/api_dashboard/conversations/',
            'messages': '/api_dashboard/messages/',
            'conversation': '/api_dashboard/conversation/',
            'customers': '/api_dashboard/customers/'
        },
        'status': 'active'
    })


@require_bearer_token
@require_http_methods(["POST"])
def api_inbound(request):
    """
    Webhook endpoint to receive inbound messages
    
    POST /api/inbound
    Body: {
        "channel": "facebook | zalo",
        "user_id": "string",
        "session_id": "facebook:1234567890",
        "message": {
            "type": "text|image|file|postback",
            "text": "Xin chÃ o",
            "attachments": []
        },
        "timestamp": 1731234567000,
        "raw": {}
    }
    """
    try:
        data = json.loads(request.body)
    except json.JSONDecodeError:
        return JsonResponse({'ok': False, 'error': 'Invalid JSON'}, status=400)
    
    # Validate required fields
    required_fields = ['channel', 'user_id', 'session_id', 'message']
    for field in required_fields:
        if field not in data:
            return JsonResponse({
                'ok': False,
                'error': f'Missing required field: {field}'
            }, status=400)
    
    channel = data['channel']
    user_id = data['user_id']
    session_id = data['session_id']
    message = data['message']
    timestamp = data.get('timestamp')
    raw = data.get('raw', {})
    
    try:
        print(f"ðŸ” api_inbound called: session_id={session_id}, user_id={user_id}, channel={channel}")

        # Get or create conversation
        conversation, created = Conversation.objects.get_or_create(
            session_id=session_id,
            defaults={
                'channel': channel,
                'user_id': user_id,
            }
        )
        print(f"âœ… Conversation {'created' if created else 'found'}: {conversation.id}")

        # Update customer info from raw data if available
        if raw and ('customer_name' in raw or 'customer_phone' in raw):
            metadata = conversation.metadata or {}
            if raw.get('customer_name'):
                metadata['customer_name'] = raw['customer_name']
            if raw.get('customer_phone'):
                metadata['customer_phone'] = raw['customer_phone']
            conversation.metadata = metadata
            conversation.save(update_fields=['metadata'])
            print(f"âœ… Updated customer info: {metadata}")

        # Parse timestamp
        if timestamp:
            ts = parse_timestamp_ms(timestamp)
        else:
            ts = now_utc()

        # Determine message direction based on user_id
        # If user_id is 'bot', it's an outgoing message from bot
        # Otherwise, it's an incoming message from user
        direction = 'out' if user_id == 'bot' else 'in'

        # Create message
        print(f"ðŸ“ Creating message: direction={direction}, text={message.get('text', '')[:50]}...")
        msg = Message.objects.create(
            session_id=session_id,
            direction=direction,
            type=message.get('type', 'text'),
            text=message.get('text'),
            attachments=message.get('attachments', []),
            raw=raw,
            ts=ts,
        )
        print(f"âœ… Message created: {msg.id}")

        # Update conversation last_message_at
        conversation.last_message_at = ts
        conversation.save(update_fields=['last_message_at'])
        
        # âœ… Broadcast new message to WebSocket clients
        message_data = {
            'id': str(msg.id),
            'session_id': session_id,
            'direction': direction,
            'type': message.get('type', 'text'),
            'text': message.get('text'),
            'attachments': message.get('attachments', []),
            'raw': raw,
            'ts': ts.isoformat(),
            'created_at': msg.created_at.isoformat(),
        }
        sync_broadcast_message_to_websocket(session_id, message_data)
        
        response_data = {
            'ok': True,
            'session_id': session_id,
            'message_id': str(msg.id),  # âœ… Return message_id for WebSocket tracking
            'created': created,
        }
        print(f"ðŸ“¤ Returning response: {response_data}")
        return JsonResponse(response_data)
        
    except Exception as e:
        # Catch any unexpected errors
        import traceback
        print(f"âŒ Error in api_inbound: {e}")
        print(traceback.format_exc())
        return JsonResponse({
            'ok': False,
            'error': f'Internal server error: {str(e)}'
        }, status=500)


@require_bearer_token
@require_http_methods(["POST"])
def api_send(request):
    """
    Send message from agent to user
    
    POST /api/send
    Body: {
        "session_id": "facebook:123",
        "text": "Hello from agent"
    }
    """
    try:
        data = json.loads(request.body)
    except json.JSONDecodeError:
        return JsonResponse({'ok': False, 'error': 'Invalid JSON'}, status=400)
    
    session_id = data.get('session_id')
    text = data.get('text')
    
    # Enhanced validation
    if not session_id or not text:
        return JsonResponse({
            'ok': False,
            'error': 'Missing session_id or text'
        }, status=400)
    
    # Validate session_id format (basic validation)
    if not re.match(r'^[a-zA-Z0-9:_-]+$', session_id):
        return JsonResponse({
            'ok': False,
            'error': 'Invalid session_id format'
        }, status=400)
    
    # Validate text length
    if len(text.strip()) == 0:
        return JsonResponse({
            'ok': False,
            'error': 'Message text cannot be empty'
        }, status=400)
    
    if len(text) > 4000:  # Reasonable limit
        return JsonResponse({
            'ok': False,
            'error': 'Message text too long (max 4000 characters)'
        }, status=400)
    
    # Get conversation
    try:
        conversation = Conversation.objects.get(session_id=session_id)
    except Conversation.DoesNotExist:
        return JsonResponse({
            'ok': False,
            'error': 'Conversation not found'
        }, status=404)

    if conversation.mode != 'human':
        return JsonResponse({
            'ok': False,
            'error': 'Conversation is in bot mode. Please click takeover before sending.'
        }, status=409)

    facebook_window_error = _get_facebook_messaging_window_error(conversation)
    if facebook_window_error:
        return JsonResponse({
            'ok': False,
            'error': facebook_window_error['error'],
            'details': facebook_window_error,
        }, status=400)
    
    try:
        # âœ… Prevent duplicate immediate resends from dashboard (within 5 seconds)
        recent_message = Message.objects.filter(
            session_id=session_id,
            direction='out',
            text=text,
            ts__gte=timezone.now() - timezone.timedelta(seconds=5)
        ).first()
        if recent_message:
            return JsonResponse({
                'ok': False,
                'error': 'Duplicate message detected',
                'message_id': str(recent_message.id),
            }, status=400)

        # Send to channel first
        ts = now_utc()
        # Láº¥y user tá»« request náº¿u Ä‘Ã£ Ä‘Äƒng nháº­p
        user = request.user if request.user.is_authenticated else None
        success, response_data = send_message_by_channel(
            conversation.channel,
            conversation.user_id,
            text,
            conversation=conversation,  # Pass conversation to get OA info for Zalo
            user=user  # Pass user to filter Pages/OAs
        )
        
        if success:
            # Use transaction to ensure data consistency
            with transaction.atomic():
                # Create single outgoing message record with agent source
                # âœ… Create message with direction='agent' so frontend can display it
                raw_with_source = response_data.copy() if response_data else {}
                raw_with_source['source'] = 'agent'
                raw_with_source['agent_id'] = 'current_agent'  # In real app, get from authenticated user
                raw_with_source['sent_at'] = ts.isoformat()
                
                # LÆ°u fb_message_id vÃ o raw Ä‘á»ƒ echo message cÃ³ thá»ƒ match duplicate
                if response_data and 'message_id' in response_data:
                    raw_with_source['fb_message_id'] = response_data.get('message_id')
                # Náº¿u message_id náº±m trong nested object (facebook_response)
                elif response_data and isinstance(response_data.get('facebook_response'), dict):
                    fb_response = response_data.get('facebook_response', {})
                    if 'message_id' in fb_response:
                        raw_with_source['fb_message_id'] = fb_response.get('message_id')

                agent_msg = Message.objects.create(
                    session_id=session_id,
                    direction='out',  # âœ… Use 'out' direction to match bot messages
                    type='text',
                    text=text,
                    raw=raw_with_source,
                    ts=ts,
                )
                
                # Update conversation
                conversation.last_message_at = ts
                conversation.last_agent_reply_at = ts
                conversation.save(update_fields=['last_message_at', 'last_agent_reply_at'])

                lead = find_latest_open_lead_for_conversation(conversation)
                if lead:
                    mark_first_human_followup(
                        lead,
                        source='api_send',
                        actor_type='human',
                        metadata={'message_id': str(agent_msg.id)},
                    )
                
                # âœ… Broadcast agent message to WebSocket clients
                message_data = {
                    'id': str(agent_msg.id),
                    'session_id': session_id,
                    'direction': 'out',  # âœ… Use 'out' direction to match bot messages
                    'type': 'text',
                    'text': text,
                    'raw': raw_with_source,
                    'ts': ts.isoformat(),
                    'created_at': agent_msg.created_at.isoformat(),
                }
                sync_broadcast_message_to_websocket(session_id, message_data)
            
            return JsonResponse({
                'ok': True,
                'message_id': str(agent_msg.id),
                'sent': True,
                'timestamp': ts.isoformat(),
            })
        else:
            return JsonResponse({
                'ok': False,
                'error': response_data.get('error', 'Failed to send message to channel'),
                'details': response_data,
            }, status=500)
    
    except Exception as e:
        # Catch any unexpected errors
        import traceback
        print(f"âŒ Error in api_send: {e}")
        print(traceback.format_exc())
        return JsonResponse({
            'ok': False,
            'error': f'Internal server error: {str(e)}'
        }, status=500)


@require_bearer_token
@require_http_methods(["POST"])
def api_mode(request):
    """
    Change conversation mode (bot <-> human)
    
    POST /api/mode
    Body: {
        "session_id": "facebook:123",
        "mode": "bot | human"
    }
    """
    try:
        data = json.loads(request.body)
    except json.JSONDecodeError:
        return JsonResponse({'ok': False, 'error': 'Invalid JSON'}, status=400)
    
    session_id = data.get('session_id')
    mode = data.get('mode')
    
    if not session_id or mode not in ['bot', 'human']:
        return JsonResponse({
            'ok': False,
            'error': 'Invalid session_id or mode'
        }, status=400)
    
    try:
        conversation = Conversation.objects.get(session_id=session_id)
        old_mode = conversation.mode
        conversation.mode = mode
        
        # Set assignee if switching to human mode
        if mode == 'human' and not conversation.assignee:
            # In real app, get from authenticated user
            conversation.assignee = 'agent'
        
        conversation.save()

        if mode == 'human' and old_mode != 'human':
            mark_conversation_escalated(
                conversation,
                reason=data.get('reason') or 'manual_mode_switch',
                source=data.get('source') or 'api_mode',
                actor_type='human',
                metadata={'old_mode': old_mode, 'new_mode': mode},
            )
        
        # Broadcast conversation update to dashboard
        conversation_data = {
            'session_id': conversation.session_id,
            'mode': conversation.mode,
            'assignee': conversation.assignee,
            'last_message_at': conversation.last_message_at.isoformat() if conversation.last_message_at else None
        }
        sync_broadcast_conversation_update_to_dashboard(conversation_data)
        
        return JsonResponse({
            'ok': True,
            'session_id': session_id,
            'mode': mode,
        })
    except Conversation.DoesNotExist:
        return JsonResponse({
            'ok': False,
            'error': 'Conversation not found'
        }, status=404)


@require_bearer_token
@require_http_methods(["GET"])
def api_conversations(request):
    """
    Get list of conversations
    
    GET /api/conversations?q=search&page=1
    """
    query = request.GET.get('q', '').strip()
    page_num = request.GET.get('page', 1)
    
    conversations = Conversation.objects.all()
    
    if query:
        conversations = conversations.filter(
            Q(session_id__icontains=query) |
            Q(user_id__icontains=query)
        )
    
    paginator = Paginator(conversations, 100)
    page_obj = paginator.get_page(page_num)
    
    data = {
        'ok': True,
        'conversations': [
            {
                'session_id': c.session_id,
                'channel': c.channel,
                'user_id': c.user_id,
                'mode': c.mode,
                'assignee': c.assignee,
                'last_message_at': to_iso(c.last_message_at),
                'created_at': to_iso(c.created_at),
                'closed_at': to_iso(c.closed_at),
            }
            for c in page_obj
        ],
        'page': page_obj.number,
        'total_pages': paginator.num_pages,
        'total_count': paginator.count,
    }
    
    return JsonResponse(data)


@require_bearer_token
@require_http_methods(["GET"])
def api_customers(request):
    """
    Get list of customers

    GET /api_dashboard/customers/?q=search&page=1
    """
    query = request.GET.get('q', '').strip()
    page_num = request.GET.get('page', 1)

    customers = Customer.objects.all()

    if query:
        customers = customers.filter(
            Q(name__icontains=query) |
            Q(phone__icontains=query) |
            Q(store__icontains=query) |
            Q(chat_id__icontains=query)
        )

    customers = customers.prefetch_related(
        'product_interests__product',
        'product_interests__config_interested'
    )

    paginator = Paginator(customers, 100)
    page_obj = paginator.get_page(page_num)

    data = {
        'ok': True,
        'customers': [customer.to_api_dict() for customer in page_obj],
        'page': page_obj.number,
        'total_pages': paginator.num_pages,
        'total_count': paginator.count,
    }

    return JsonResponse(data)


@require_bearer_token
@require_http_methods(["GET"])
def api_messages(request):
    """
    Get messages for a conversation
    
    GET /api/messages?session_id=facebook:123&since=2024-01-01T00:00:00Z
    GET /api/messages?session_id=facebook:123&before=2024-01-01T00:00:00Z&limit=20
    """
    session_id = request.GET.get('session_id')
    since = request.GET.get('since')
    before = request.GET.get('before')  # âœ… New parameter for lazy loading
    limit = request.GET.get('limit', 100)  # âœ… Default 100, max 100
    
    if not session_id:
        return JsonResponse({
            'ok': False,
            'error': 'Missing session_id'
        }, status=400)
    
    # âœ… Validate limit
    try:
        limit = int(limit)
        if limit < 1 or limit > 100:
            limit = 100
    except (ValueError, TypeError):
        limit = 100
    
    messages = exclude_hidden_duplicate_messages(Message.objects.filter(session_id=session_id))
    
    # Filter by since if provided (for new messages)
    if since:
        since_dt = parse_iso(since)
        if since_dt:
            messages = messages.filter(ts__gt=since_dt)
    
    # âœ… Filter by before if provided (for loading older messages)
    if before:
        before_dt = parse_iso(before)
        if before_dt:
            messages = messages.filter(ts__lt=before_dt)
            # Order by descending for "before" queries to get most recent older messages
            messages = messages.order_by('-ts')[:limit]
            # Reverse to return in chronological order
            messages = list(reversed(messages))
        else:
            messages = list(messages.order_by('ts')[:limit])
    else:
        messages = list(messages.order_by('ts')[:limit])

    messages = filter_redundant_facebook_outbound_messages(messages)

    data = {
        'ok': True,
        'session_id': session_id,
        'messages': [
            {
                'id': str(m.id),
                'direction': m.direction,
                'type': m.type,
                'text': m.text,
                'attachments': m.attachments,
                'raw': m.raw,  # âœ… Include raw field for source detection
                'ts': to_iso(m.ts),
            }
            for m in messages
        ],
        'count': len(messages),  # âœ… Return count for pagination
    }
    
    return JsonResponse(data)


@require_bearer_token
@require_http_methods(["GET"])
def api_conversation(request):
    """
    Get conversation metadata
    
    GET /api/conversation?session_id=facebook:123
    """
    session_id = request.GET.get('session_id')
    
    if not session_id:
        return JsonResponse({
            'ok': False,
            'error': 'Missing session_id'
        }, status=400)
    
    try:
        conversation = Conversation.objects.get(session_id=session_id)
        
        data = {
            'ok': True,
            'conversation': {
                'session_id': conversation.session_id,
                'channel': conversation.channel,
                'user_id': conversation.user_id,
                'mode': conversation.mode,
                'assignee': conversation.assignee,
                'last_message_at': to_iso(conversation.last_message_at),
                'created_at': to_iso(conversation.created_at),
                'closed_at': to_iso(conversation.closed_at),
                'tags': conversation.tags or [],
                'metadata': conversation.metadata or {},
            }
        }
        
        return JsonResponse(data)
    except Conversation.DoesNotExist:
        return JsonResponse({
            'ok': False,
            'error': 'Conversation not found'
        }, status=404)


@login_required
@require_http_methods(["POST"])
def api_conversation_label(request):
    """
    GÃ¡n label cho conversation
    
    POST /api_dashboard/conversation/label/
    Body: {
        "session_id": "facebook:123",
        "labels": ["mua hÃ ng", "sá»­a chá»¯a"]  # hoáº·c string Ä‘Æ¡n
    }
    """
    try:
        data = json.loads(request.body)
    except json.JSONDecodeError:
        return JsonResponse({
            'ok': False,
            'error': 'Invalid JSON'
        }, status=400)
    
    session_id = data.get('session_id')
    labels = data.get('labels', [])
    
    if not session_id:
        return JsonResponse({
            'ok': False,
            'error': 'Missing session_id'
        }, status=400)
    
    # Chuyá»ƒn labels thÃ nh list náº¿u lÃ  string
    if isinstance(labels, str):
        # Náº¿u lÃ  string, tÃ¡ch báº±ng dáº¥u pháº©y hoáº·c giá»¯ nguyÃªn
        if ',' in labels:
            labels = [l.strip() for l in labels.split(',') if l.strip()]
        else:
            labels = [labels] if labels else []
    elif not isinstance(labels, list):
        labels = []
    
    try:
        conversation = Conversation.objects.get(session_id=session_id)
        
        # Cáº­p nháº­t tags
        conversation.tags = labels
        conversation.save(update_fields=['tags'])
        
        return JsonResponse({
            'ok': True,
            'session_id': session_id,
            'labels': labels,
            'message': 'Labels Ä‘Ã£ Ä‘Æ°á»£c cáº­p nháº­t thÃ nh cÃ´ng'
        })
    except Conversation.DoesNotExist:
        return JsonResponse({
            'ok': False,
            'error': 'Conversation not found'
        }, status=404)


def template_message(request):
    """
    Template message page with proper headers to avoid COOP warnings
    """
    response = render(request, 'core/test-dashboard-simple.html')
    
    # Add headers to avoid Cross-Origin-Opener-Policy warnings
    response['Cross-Origin-Opener-Policy'] = 'same-origin'
    response['Cross-Origin-Embedder-Policy'] = 'unsafe-none'
    response['X-Frame-Options'] = 'SAMEORIGIN'
    
    return response


# ========== STATISTICS & EXPORT VIEWS ==========

def statistics_legacy(request):
    """
    Statistics page showing analytics and insights
    """
    # Check authentication
    if not request.user.is_authenticated:
        messages.info(request, 'Vui lÃ²ng Ä‘Äƒng nháº­p Ä‘á»ƒ xem thá»‘ng kÃª')
        return redirect('/')
    
    # Get date range from query params
    days = int(request.GET.get('days', 7))
    start_date = timezone.now() - timedelta(days=days)
    
    # Get date range filter if provided
    date_from = request.GET.get('date_from', '').strip()
    date_to = request.GET.get('date_to', '').strip()
    filter_date_start = None
    filter_date_end = None
    
    if date_from:
        try:
            date_from_obj = datetime.strptime(date_from, '%Y-%m-%d').date()
            # Create datetime at start of day in local timezone (Vietnam)
            local_tz = timezone.get_current_timezone()
            naive_dt = datetime.combine(date_from_obj, datetime.min.time())
            filter_date_start = timezone.make_aware(naive_dt, local_tz)
        except (ValueError, TypeError) as e:
            print(f"Error parsing date_from: {e}")
            date_from = ''
    
    if date_to:
        try:
            date_to_obj = datetime.strptime(date_to, '%Y-%m-%d').date()
            # Create datetime at end of day in local timezone (Vietnam)
            local_tz = timezone.get_current_timezone()
            naive_dt = datetime.combine(date_to_obj, datetime.max.time())
            filter_date_end = timezone.make_aware(naive_dt, local_tz)
        except (ValueError, TypeError) as e:
            print(f"Error parsing date_to: {e}")
            date_to = ''
    
    # Total conversations
    total_conversations = Conversation.objects.count()
    new_conversations = Conversation.objects.filter(created_at__gte=start_date).count()
    
    # Conversations by channel
    channel_stats = {
        'facebook': Conversation.objects.filter(channel='facebook').count(),
        'zalo': Conversation.objects.filter(channel='zalo').count(),
        'web': Conversation.objects.filter(channel='web').count(),
    }

    customer_channel_queryset = Customer.objects.all()
    if filter_date_start or filter_date_end:
        if filter_date_start:
            customer_channel_queryset = customer_channel_queryset.filter(
                conversation__last_message_at__gte=filter_date_start
            )
        if filter_date_end:
            customer_channel_queryset = customer_channel_queryset.filter(
                conversation__last_message_at__lte=filter_date_end
            )
    else:
        customer_channel_queryset = customer_channel_queryset.filter(
            conversation__last_message_at__gte=start_date
        )

    customer_channel_stats = {
        'facebook': customer_channel_queryset.filter(conversation__channel='facebook').count(),
        'zalo': customer_channel_queryset.filter(conversation__channel='zalo').count(),
        'web': customer_channel_queryset.filter(conversation__channel='web').count(),
    }
    total_customers_in_period = customer_channel_queryset.count()

    latest_lead_status_subquery = (
        SalesLead.objects
        .filter(conversation=OuterRef('pk'))
        .order_by('-updated_at')
        .values('status')[:1]
    )
    sales_lead_status_labels = dict(SalesLead.STATUS_CHOICES)
    
    # Conversations by mode
    mode_stats = {
        'bot': Conversation.objects.filter(mode='bot').count(),
        'human': Conversation.objects.filter(mode='human').count(),
    }
    
    # Total messages
    total_messages = Message.objects.count()
    new_messages = Message.objects.filter(ts__gte=start_date).count()
    
    # Messages by direction
    message_stats = {
        'in': Message.objects.filter(direction='in').count(),
        'out': Message.objects.filter(direction='out').count(),
        'agent': Message.objects.filter(direction='agent').count(),
    }
    
    # Active conversations (messages in last 24h)
    active_conversations = Conversation.objects.filter(
        last_message_at__gte=timezone.now() - timedelta(hours=24)
    ).count()
    
    # Daily statistics for chart (last N days)
    daily_stats = []
    for i in range(days - 1, -1, -1):
        date = timezone.now() - timedelta(days=i)
        start = date.replace(hour=0, minute=0, second=0, microsecond=0)
        end = start + timedelta(days=1)
        
        conv_count = Conversation.objects.filter(
            created_at__gte=start,
            created_at__lt=end
        ).count()
        
        msg_count = Message.objects.filter(
            ts__gte=start,
            ts__lt=end
        ).count()
        
        # Count messages by channel for this day
        # Join Message with Conversation via session_id to get channel info
        messages_by_channel = {'facebook': 0, 'zalo': 0, 'web': 0}
        
        # Get unique session_ids that have messages in this day
        day_session_ids = Message.objects.filter(
            ts__gte=start,
            ts__lt=end
        ).values_list('session_id', flat=True).distinct()
        
        # For each channel, count messages from conversations of that channel
        for channel in ['facebook', 'zalo', 'web']:
            # Get session_ids for this channel that have messages today
            channel_session_ids = Conversation.objects.filter(
                channel=channel,
                session_id__in=day_session_ids
            ).values_list('session_id', flat=True)
            
            # Count messages for these sessions on this day
            if channel_session_ids:
                channel_msg_count = Message.objects.filter(
                    session_id__in=channel_session_ids,
                    ts__gte=start,
                    ts__lt=end
                ).count()
                messages_by_channel[channel] = channel_msg_count
        
        # Calculate percentages for stacked bar chart
        total_channel_messages = sum(messages_by_channel.values())
        channel_percentages = {}
        if total_channel_messages > 0:
            for channel in ['facebook', 'zalo', 'web']:
                channel_percentages[channel] = (messages_by_channel[channel] / total_channel_messages) * 100
        else:
            channel_percentages = {'facebook': 0, 'zalo': 0, 'web': 0}
        
        # Calculate bar height for stacked chart (based on total channel messages)
        # Use total_channel_messages if available, otherwise use msg_count
        stacked_bar_height = max(total_channel_messages + 10, 10) if total_channel_messages > 0 else 10
        
        daily_stats.append({
            'date': start.strftime('%d/%m'),
            'conversations': conv_count,
            'messages': msg_count,
            'bar_height': max(msg_count + 10, 10),
            'stacked_bar_height': stacked_bar_height,
            'messages_by_channel': messages_by_channel,
            'channel_percentages': channel_percentages,
        })
    
    # Top assignees
    top_assignees = (
        Conversation.objects
        .exclude(assignee__isnull=True)
        .exclude(assignee='')
        .values('assignee')
        .annotate(count=Count('id'))
        .order_by('-count')[:5]
    )
    
    def _clean_text(value):
        if value is None:
            return ''
        text = str(value).strip()
        if not text:
            return ''
        if text.lower() in ('null', 'none', 'undefined', 'n/a', 'na'):
            return ''
        return text

    def _pick_clean(*values):
        for val in values:
            cleaned = _clean_text(val)
            if cleaned:
                return cleaned
        return ''

    def _get_customer_name(conv, session_messages=None):
        metadata = conv.metadata or {}
        session_messages = session_messages or []
        customer_name = ''

        if conv.channel == 'zalo':
            customer_name = _pick_clean(
                metadata.get('user_name', ''),
                metadata.get('display_name', ''),
                metadata.get('customer_name', ''),
                metadata.get('name', '')
            )
        elif conv.channel == 'facebook':
            customer_name = _pick_clean(
                metadata.get('customer_name', ''),
                metadata.get('name', ''),
                metadata.get('user_name', ''),
                metadata.get('from_name', '')
            )
            if not customer_name:
                for msg in session_messages[:10]:
                    if msg.raw and isinstance(msg.raw, dict):
                        sender = msg.raw.get('sender', {})
                        from_data = msg.raw.get('from', {})
                        if sender and isinstance(sender, dict):
                            customer_name = _clean_text(sender.get('name', '') or sender.get('first_name', ''))
                            if customer_name:
                                break
                        if not customer_name and from_data and isinstance(from_data, dict):
                            customer_name = _clean_text(from_data.get('name', '') or from_data.get('first_name', ''))
                            if customer_name:
                                break
            if not customer_name:
                customer_name = 'FB Khách'
        else:
            customer_name = _pick_clean(
                metadata.get('customer_name', ''),
                metadata.get('name', ''),
                metadata.get('user_name', '')
            ) or 'Khách'

        return _clean_text(customer_name)

    def _get_customer_phone(conv, session_messages=None):
        metadata = conv.metadata or {}
        customer_phone = _pick_clean(
            metadata.get('customer_phone', ''),
            metadata.get('phone', ''),
            metadata.get('phone_number', ''),
            metadata.get('mobile', '')
        )
        if not customer_phone:
            customer_phone = _clean_text(_extract_phone_from_messages(session_messages or []))
        return customer_phone

    def _classify_phone_status(customer_phone, latest_lead_status):
        if customer_phone:
            return 'has_phone', 'Đã có SĐT'
        if latest_lead_status in ('lost', 'dormant'):
            return 'cannot_get_phone', 'Không xin được'
        return 'pending_phone', 'Chưa xin được'

    def _build_period_label():
        if date_from and date_to:
            if date_from == date_to:
                return f'Ngày {date_from}'
            return f'Từ {date_from} đến {date_to}'
        if date_from:
            return f'Từ {date_from}'
        if date_to:
            return f'Đến {date_to}'
        return f'{days} ngày gần nhất'

    period_conversations_query = Conversation.objects.annotate(
        latest_lead_status=Subquery(latest_lead_status_subquery)
    )

    if filter_date_start or filter_date_end:
        period_message_filter = {}
        if filter_date_start:
            period_message_filter['ts__gte'] = filter_date_start
        if filter_date_end:
            period_message_filter['ts__lte'] = filter_date_end

        period_session_ids = list(
            Message.objects.filter(**period_message_filter)
            .values_list('session_id', flat=True)
            .distinct()
        )
        if period_session_ids:
            period_conversations_query = period_conversations_query.filter(session_id__in=period_session_ids)
        else:
            period_conversations_query = period_conversations_query.none()
    else:
        period_conversations_query = period_conversations_query.filter(last_message_at__gte=start_date)

    period_conversations = list(period_conversations_query.order_by('-last_message_at'))
    period_messages_by_session = {}
    if period_conversations:
        period_session_ids = [
            conv.session_id for conv in period_conversations
            if not _pick_clean(
                (conv.metadata or {}).get('customer_phone', ''),
                (conv.metadata or {}).get('phone', ''),
                (conv.metadata or {}).get('phone_number', ''),
                (conv.metadata or {}).get('mobile', '')
            ) or not _get_customer_name(conv)
        ]
        if period_session_ids:
            for msg in Message.objects.filter(session_id__in=period_session_ids).order_by('session_id', 'ts'):
                period_messages_by_session.setdefault(msg.session_id, []).append(msg)

    period_people_with_phone = []
    period_people_pending_phone = []
    period_people_cannot_get_phone = []

    for conv in period_conversations:
        session_messages = period_messages_by_session.get(conv.session_id, [])
        customer_name = _get_customer_name(conv, session_messages) or conv.user_id or conv.session_id
        customer_phone = _get_customer_phone(conv, session_messages)
        phone_status_code, phone_status_label = _classify_phone_status(
            customer_phone,
            getattr(conv, 'latest_lead_status', '')
        )

        summary_item = {
            'name': customer_name,
            'phone': customer_phone,
            'chat_link': request.build_absolute_uri(reverse('conversation_detail', args=[conv.session_id])),
            'channel': conv.get_channel_display(),
            'channel_code': conv.channel,
            'phone_status_code': phone_status_code,
            'phone_status_label': phone_status_label,
            'lead_status_label': sales_lead_status_labels.get(getattr(conv, 'latest_lead_status', ''), ''),
        }

        if phone_status_code == 'has_phone':
            period_people_with_phone.append(summary_item)
        elif phone_status_code == 'cannot_get_phone':
            period_people_cannot_get_phone.append(summary_item)
        else:
            period_people_pending_phone.append(summary_item)

    contact_summary = {
        'period_label': _build_period_label(),
        'total_contacted': len(period_conversations),
        'with_phone_count': len(period_people_with_phone),
        'pending_phone_count': len(period_people_pending_phone),
        'cannot_get_phone_count': len(period_people_cannot_get_phone),
        'without_phone_count': len(period_people_pending_phone) + len(period_people_cannot_get_phone),
        'pending_phone_people': period_people_pending_phone,
        'cannot_get_phone_people': period_people_cannot_get_phone,
    }

    # Recent conversations for table (paginated)
    # If date range filter is provided, filter by date range
    recent_conversations_query = Conversation.objects.annotate(
        latest_lead_status=Subquery(latest_lead_status_subquery)
    )
    
    # If date filter is provided, filter by messages in that date range
    # This ensures we get conversations that actually have messages in the date range
    if filter_date_start or filter_date_end:
        # Get session_ids that have messages in the date range
        message_filter = {}
        if filter_date_start:
            message_filter['ts__gte'] = filter_date_start
        if filter_date_end:
            message_filter['ts__lte'] = filter_date_end
        
        # Get unique session_ids from messages in date range
        session_ids_in_range = list(Message.objects.filter(**message_filter).values_list('session_id', flat=True).distinct())
        
        # Filter conversations by these session_ids
        if session_ids_in_range:
            recent_conversations_query = recent_conversations_query.filter(session_id__in=session_ids_in_range)
        else:
            # If no messages found in date range, return empty list
            recent_conversations_query = recent_conversations_query.none()
    
    has_phone = request.GET.get('has_phone', '')

    if has_phone in ('yes', 'no'):
        # Filter in Python because phone extraction is complex (regex in messages + JSON metadata)
        all_convs = list(recent_conversations_query.order_by('-last_message_at'))
        filtered_convs = []
        
        all_session_ids = [c.session_id for c in all_convs]
        all_msgs = Message.objects.filter(session_id__in=all_session_ids)
        msgs_by_session = {}
        for m in all_msgs:
            msgs_by_session.setdefault(m.session_id, []).append(m)
            
        for conv in all_convs:
            session_msgs = msgs_by_session.get(conv.session_id, [])
            c_phone = _pick_clean(
                (conv.metadata or {}).get('customer_phone', ''),
                (conv.metadata or {}).get('phone', ''),
                (conv.metadata or {}).get('phone_number', ''),
                (conv.metadata or {}).get('mobile', '')
            )
            if not c_phone:
                c_phone = _clean_text(_extract_phone_from_messages(session_msgs))
            
            if has_phone == 'yes' and c_phone:
                filtered_convs.append(conv)
            elif has_phone == 'no' and not c_phone:
                filtered_convs.append(conv)
                
        paginator = Paginator(filtered_convs, 20)
    else:
        paginator = Paginator(recent_conversations_query.order_by('-last_message_at'), 20)
        
    page_num = request.GET.get('page', 1)
    page_obj = paginator.get_page(page_num)
    recent_conversations = list(page_obj)
    
    # Prepare recent conversations data for table
    recent_conversations_data = []
    
    if recent_conversations:
        # Get messages for recent conversations
        session_ids = [conv.session_id for conv in recent_conversations]
        all_messages = Message.objects.filter(session_id__in=session_ids).order_by('session_id', 'ts')
        
        # Group messages by session_id
        messages_by_session = {}
        for msg in all_messages:
            if msg.session_id not in messages_by_session:
                messages_by_session[msg.session_id] = []
            messages_by_session[msg.session_id].append(msg)
        
        row_number_start = page_obj.start_index() if paginator.count else 0

        for row_number, conv in enumerate(recent_conversations, start=row_number_start):
            # Get messages for this conversation
            session_messages = messages_by_session.get(conv.session_id, [])
            metadata = conv.metadata or {}
            
            customer_name = _get_customer_name(conv, session_messages)
            customer_phone = _get_customer_phone(conv, session_messages)
            phone_status_code, phone_status_label = _classify_phone_status(
                customer_phone,
                getattr(conv, 'latest_lead_status', '')
            )

            # Customer needs - Æ°u tiÃªn láº¥y tá»« metadata
            customer_needs = ''
            customer_needs_list = []
            
            # Láº¥y tá»« metadata trÆ°á»›c (náº¿u cÃ³)
            if metadata:
                # Láº¥y list nhu cáº§u Ä‘áº§y Ä‘á»§
                customer_needs_list = _normalize_customer_needs_list(metadata.get('nhu_cau_khach_hang_list', []))
                if not customer_needs_list:
                    # Fallback: láº¥y tá»« cÃ¡c trÆ°á»ng cÅ©
                    single_need = (
                        metadata.get('nhu_cau_khach_hang') or
                        metadata.get('intent_khang_hang') or
                        metadata.get('intent') or
                        metadata.get('customer_intent')
                    )
                    if single_need and single_need != 'null' and single_need != 'ChÆ°a cung cáº¥p':
                        customer_needs_list = [single_need]
                
                # Láº¥y nhu cáº§u má»›i nháº¥t Ä‘á»ƒ hiá»ƒn thá»‹ ngáº¯n gá»n
                if customer_needs_list:
                    customer_needs = customer_needs_list[-1]  # Nhu cáº§u má»›i nháº¥t
                else:
                    # Fallback: extract tá»« messages náº¿u khÃ´ng cÃ³ trong metadata
                    customer_needs = _extract_customer_needs(session_messages)
            else:
                # Náº¿u khÃ´ng cÃ³ metadata, extract tá»« messages
                customer_needs = _extract_customer_needs(session_messages)
                if customer_needs:
                    customer_needs_list = [customer_needs]
            
            # Store location
            store_location = _extract_store_location(session_messages, metadata)
            store_location = _clean_text(store_location)
            
            # Date
            latest_ts = conv.last_message_at
            if session_messages:
                last_msg = session_messages[-1]
                latest_ts = last_msg.ts or latest_ts
            if not latest_ts:
                latest_ts = conv.created_at
            if latest_ts:
                latest_ts = timezone.localtime(latest_ts)
            date_str = latest_ts.strftime('%Y-%m-%d %H:%M') if latest_ts else ''
            
            # Chat link - use correct URL pattern
            chat_link = request.build_absolute_uri(reverse('conversation_detail', args=[conv.session_id]))
            
            # Tags/Notes
            tags = conv.tags or []
            notes = ', '.join(tags) if tags else ''
            
            recent_conversations_data.append({
                'row_number': row_number,
                'uid': conv.user_id,
                'date': date_str,
                'customer_name': customer_name,
                'customer_phone': customer_phone,
                'phone_status_code': phone_status_code,
                'phone_status_label': phone_status_label,
                'lead_status_label': sales_lead_status_labels.get(getattr(conv, 'latest_lead_status', ''), ''),
                'customer_needs': customer_needs,
                'customer_needs_list': customer_needs_list,
                'customer_needs_list_json': json.dumps(customer_needs_list, ensure_ascii=False) if customer_needs_list else "[]",
                'store_location': store_location,
                'notes': notes,
                'channel': conv.get_channel_display(),
                'channel_code': conv.channel,
                'chat_link': chat_link,
                'session_id': conv.session_id,
            })
    
    context = {
        'days': days,
        'date_from': date_from,
        'date_to': date_to,
        'total_conversations': total_conversations,
        'new_conversations': new_conversations,
        'channel_stats': channel_stats,
        'total_customers_in_period': total_customers_in_period,
        'customer_channel_stats': customer_channel_stats,
        'mode_stats': mode_stats,
        'total_messages': total_messages,
        'new_messages': new_messages,
        'message_stats': message_stats,
        'active_conversations': active_conversations,
        'daily_stats': daily_stats,
        'top_assignees': top_assignees,
        'contact_summary': contact_summary,
        'recent_conversations': recent_conversations_data,
        'has_phone': has_phone,
        'page_obj': page_obj,
        'current_export_query': urlencode({
            'days': days,
            **({'date_from': date_from} if date_from else {}),
            **({'date_to': date_to} if date_to else {}),
            **({'has_phone': has_phone} if has_phone else {}),
        }),
    }
    
    return render(request, 'core/statistics.html', context)


@login_required
def kpi_dashboard(request):
    """
    Standalone KPI dashboard for chatbot, lead quality, handoff, and cost health.
    """
    now = timezone.now()
    raw_days = request.GET.get('days', '30')
    allowed_days = {7, 30, 90, 180}
    if raw_days == 'all':
        days = None
    else:
        try:
            days = int(raw_days)
        except (TypeError, ValueError):
            days = 30
        if days not in allowed_days:
            days = 30

    window_start = None if days is None else now - timedelta(days=days)
    today_start = timezone.localtime(now).replace(hour=0, minute=0, second=0, microsecond=0)

    def in_window(queryset, field_name='created_at'):
        if window_start is None:
            return queryset
        return queryset.filter(**{f'{field_name}__gte': window_start})

    conversations = in_window(Conversation.objects.all())
    customers = Customer.objects.filter(conversation__in=conversations)
    leads = in_window(SalesLead.objects.select_related('customer', 'conversation'))
    events = in_window(ConversationKPIEvent.objects.select_related('conversation', 'lead'))
    costs = in_window(AIUsageCost.objects.all())

    total_conversations = conversations.count()
    today_conversations = Conversation.objects.filter(created_at__gte=today_start).count()
    lead_count = leads.count()
    lead_conversation_count = leads.exclude(conversation_id__isnull=True).values('conversation_id').distinct().count()

    customer_need_q = Q(needs_latest__gt='') | ~Q(needs_list=[])
    lead_need_q = (
        Q(customer_need_detail__gt='')
        | Q(product_interest_text__gt='')
        | (~Q(need_type='') & ~Q(need_type='other'))
    )
    lead_phone_q = ~Q(customer__phone='')
    lead_address_q = ~Q(customer__address='')

    phone_conversations = customers.exclude(phone='').values('conversation_id').distinct().count()
    need_conversations = customers.filter(customer_need_q).values('conversation_id').distinct().count()
    usable_leads = leads.filter(lead_phone_q & lead_need_q).distinct().count()
    full_db_leads = leads.filter(
        Q(full_db_at__isnull=False) | (lead_phone_q & lead_need_q & lead_address_q)
    ).distinct().count()
    qualified_leads = leads.filter(
        Q(qualified_at__isnull=False) | Q(status__in=sorted(QUALIFIED_LEAD_STATUSES))
    ).distinct().count()

    def distinct_event_targets(event_type):
        event_qs = events.filter(event_type=event_type)
        session_count = event_qs.exclude(session_id='').values('session_id').distinct().count()
        conversation_count = (
            event_qs
            .filter(session_id='')
            .exclude(conversation_id__isnull=True)
            .values('conversation_id')
            .distinct()
            .count()
        )
        return session_count + conversation_count

    flagged_conversations = distinct_event_targets('conversation_flagged')
    escalated_conversations = max(
        conversations.exclude(first_escalated_to_human_at__isnull=True).count(),
        distinct_event_targets('conversation_escalated'),
    )
    phone_should_ask = events.filter(event_type__in=['phone_should_ask', 'phone_ask_missed']).count()
    phone_ask_missed = events.filter(event_type='phone_ask_missed').count()
    need_should_ask = events.filter(event_type__in=['need_should_ask', 'need_ask_missed']).count()
    need_ask_missed = events.filter(event_type='need_ask_missed').count()

    total_cost_vnd = costs.aggregate(total=Sum('total_cost_vnd'))['total'] or 0
    total_events = events.count()

    followup_seconds = []
    for created_at, touched_at in leads.exclude(first_human_touch_at__isnull=True).values_list(
        'created_at',
        'first_human_touch_at',
    ):
        delta = touched_at - created_at
        seconds = delta.total_seconds()
        if seconds >= 0:
            followup_seconds.append(seconds)
    avg_followup_seconds = sum(followup_seconds) / len(followup_seconds) if followup_seconds else None

    def pct(numerator, denominator):
        return (float(numerator) / float(denominator) * 100.0) if denominator else 0.0

    def fmt_int(value):
        return f"{int(value or 0):,}".replace(',', '.')

    def fmt_pct(value):
        return f"{value:.1f}%".replace('.', ',')

    def fmt_vnd(value):
        amount = float(value or 0)
        if amount >= 1_000_000:
            return f"{amount / 1_000_000:.1f}tr đ".replace('.', ',')
        if amount >= 1_000:
            return f"{amount / 1_000:.0f}k đ"
        return f"{amount:.0f} đ"

    def fmt_duration(seconds):
        if seconds is None:
            return 'Chưa có'
        if seconds < 3600:
            return f"{round(seconds / 60)} phút"
        if seconds < 86400:
            return f"{seconds / 3600:.1f} giờ".replace('.', ',')
        return f"{seconds / 86400:.1f} ngày".replace('.', ',')

    def rate_state(value, *, good, warn):
        if value >= good:
            return 'good'
        if value >= warn:
            return 'warn'
        return 'bad'

    def inverse_rate_state(value, *, good_max, warn_max):
        if value <= good_max:
            return 'good'
        if value <= warn_max:
            return 'warn'
        return 'bad'

    def followup_state(seconds):
        if seconds is None:
            return 'warn'
        if seconds <= 4 * 3600:
            return 'good'
        if seconds <= 24 * 3600:
            return 'warn'
        return 'bad'

    state_labels = {
        'good': 'Ổn',
        'warn': 'Cần theo dõi',
        'bad': 'Rủi ro',
        'info': 'Theo dõi',
    }

    conversation_to_lead_rate = pct(lead_conversation_count, total_conversations)
    phone_rate = pct(phone_conversations, total_conversations)
    need_rate = pct(need_conversations, total_conversations)
    qualified_rate = pct(qualified_leads, lead_count)
    flag_rate = pct(flagged_conversations, total_conversations)
    escalation_rate = pct(escalated_conversations, total_conversations)
    phone_miss_rate = pct(phone_ask_missed, phone_should_ask)
    need_miss_rate = pct(need_ask_missed, need_should_ask)
    cost_per_lead = (float(total_cost_vnd) / lead_count) if lead_count else 0
    cost_per_full_db_lead = (float(total_cost_vnd) / full_db_leads) if full_db_leads else 0
    max_recent_daily_conversations = max(
        [
            today_conversations,
            *list(
                Conversation.objects
                .filter(created_at__gte=now - timedelta(days=30))
                .annotate(day=TruncDate('created_at'))
                .values('day')
                .annotate(count=Count('id'))
                .values_list('count', flat=True)
            ),
            1,
        ]
    )
    max_cost_per_lead = max(cost_per_lead, cost_per_full_db_lead, 1)

    def chart_payload(percent, label, caption):
        value = max(0, min(100, int(round(float(percent or 0)))))
        return {
            'chart_value': value,
            'chart_percent': f'{value}%',
            'chart_label': label,
            'chart_caption': caption,
        }

    followup_sla_score = 0
    if avg_followup_seconds is not None:
        if avg_followup_seconds <= 4 * 3600:
            followup_sla_score = 100
        elif avg_followup_seconds >= 24 * 3600:
            followup_sla_score = 0
        else:
            followup_sla_score = 100 - ((avg_followup_seconds - 4 * 3600) / (20 * 3600) * 100)

    kpis = [
        {
            'number': 1,
            'title': 'Tổng số hội thoại',
            'value': fmt_int(total_conversations),
            'meta': 'Hội thoại trong kỳ đang xem',
            'state': 'info',
            **chart_payload(100 if total_conversations else 0, 'Volume', 'Base hội thoại'),
        },
        {
            'number': 2,
            'title': 'Hội thoại mới hôm nay',
            'value': fmt_int(today_conversations),
            'meta': 'Tính từ 00:00 hôm nay',
            'state': 'info',
            **chart_payload(pct(today_conversations, max_recent_daily_conversations), 'Today', 'So với ngày cao nhất 30 ngày'),
        },
        {
            'number': 3,
            'title': 'Lead thu được',
            'value': fmt_int(usable_leads),
            'meta': 'Có SĐT và nhu cầu',
            'state': rate_state(pct(usable_leads, lead_count), good=70, warn=35) if lead_count else 'warn',
            **chart_payload(pct(usable_leads, lead_count), 'Lead', 'Tỷ trọng trên tổng lead'),
        },
        {
            'number': 4,
            'title': 'Full DB lead',
            'value': fmt_int(full_db_leads),
            'meta': 'Đủ SĐT, nhu cầu, địa chỉ',
            'state': rate_state(pct(full_db_leads, lead_count), good=50, warn=20) if lead_count else 'warn',
            **chart_payload(pct(full_db_leads, lead_count), 'Full', 'Tỷ trọng full DB lead'),
        },
        {
            'number': 5,
            'title': 'Hội thoại → lead',
            'value': fmt_pct(conversation_to_lead_rate),
            'meta': f"{fmt_int(lead_conversation_count)}/{fmt_int(total_conversations)} hội thoại",
            'state': rate_state(conversation_to_lead_rate, good=20, warn=5),
            **chart_payload(conversation_to_lead_rate, 'CVR', 'Conversion rate'),
        },
        {
            'number': 6,
            'title': 'Lấy được SĐT',
            'value': fmt_pct(phone_rate),
            'meta': f"{fmt_int(phone_conversations)} hội thoại có SĐT",
            'state': rate_state(phone_rate, good=60, warn=30),
            **chart_payload(phone_rate, 'SĐT', 'Coverage hội thoại'),
        },
        {
            'number': 7,
            'title': 'Lấy được nhu cầu',
            'value': fmt_pct(need_rate),
            'meta': f"{fmt_int(need_conversations)} hội thoại có nhu cầu",
            'state': rate_state(need_rate, good=60, warn=30),
            **chart_payload(need_rate, 'Need', 'Coverage hội thoại'),
        },
        {
            'number': 8,
            'title': 'Lead đủ điều kiện',
            'value': fmt_pct(qualified_rate),
            'meta': f"{fmt_int(qualified_leads)}/{fmt_int(lead_count)} lead",
            'state': rate_state(qualified_rate, good=50, warn=15) if lead_count else 'warn',
            **chart_payload(qualified_rate, 'SQL', 'Tỷ lệ qualified lead'),
        },
        {
            'number': 9,
            'title': 'Hội thoại bị flag',
            'value': fmt_pct(flag_rate),
            'meta': f"{fmt_int(flagged_conversations)} hội thoại bị gắn cờ",
            'state': inverse_rate_state(flag_rate, good_max=5, warn_max=15),
            **chart_payload(flag_rate, 'Flag', 'Tỷ lệ lỗi/flag'),
        },
        {
            'number': 10,
            'title': 'Escalation sang người thật',
            'value': fmt_pct(escalation_rate),
            'meta': f"{fmt_int(escalated_conversations)} hội thoại chuyển human",
            'state': inverse_rate_state(escalation_rate, good_max=15, warn_max=35),
            **chart_payload(escalation_rate, 'Human', 'Tỷ lệ chuyển human'),
        },
        {
            'number': 11,
            'title': 'Bot bỏ sót xin SĐT',
            'value': fmt_pct(phone_miss_rate),
            'meta': f"{fmt_int(phone_ask_missed)}/{fmt_int(phone_should_ask)} cơ hội cần hỏi",
            'state': inverse_rate_state(phone_miss_rate, good_max=5, warn_max=20),
            **chart_payload(phone_miss_rate, 'Miss', 'Miss rate SĐT'),
        },
        {
            'number': 12,
            'title': 'Bot bỏ sót xin nhu cầu',
            'value': fmt_pct(need_miss_rate),
            'meta': f"{fmt_int(need_ask_missed)}/{fmt_int(need_should_ask)} cơ hội cần hỏi",
            'state': inverse_rate_state(need_miss_rate, good_max=5, warn_max=20),
            **chart_payload(need_miss_rate, 'Miss', 'Miss rate nhu cầu'),
        },
        {
            'number': 13,
            'title': 'Lead → sale follow-up',
            'value': fmt_duration(avg_followup_seconds),
            'meta': f"{fmt_int(len(followup_seconds))} lead có human touch",
            'state': followup_state(avg_followup_seconds),
            **chart_payload(followup_sla_score, 'SLA', 'Điểm SLA 4 giờ'),
        },
        {
            'number': 14,
            'title': 'Chi phí / lead',
            'value': fmt_vnd(cost_per_lead),
            'meta': f"Tổng chi phí {fmt_vnd(total_cost_vnd)}",
            'state': 'info' if lead_count else 'warn',
            **chart_payload(pct(cost_per_lead, max_cost_per_lead), 'CPL', 'Chi phí tương đối'),
        },
        {
            'number': 15,
            'title': 'Chi phí / full DB lead',
            'value': fmt_vnd(cost_per_full_db_lead),
            'meta': f"{fmt_int(full_db_leads)} full DB lead",
            'state': 'info' if full_db_leads else 'warn',
            **chart_payload(pct(cost_per_full_db_lead, max_cost_per_lead), 'CPFL', 'Chi phí tương đối'),
        },
    ]
    for item in kpis:
        item['state_label'] = state_labels[item['state']]

    chart_days = 30 if days is None else min(days, 30)
    chart_start_date = timezone.localdate(now) - timedelta(days=chart_days - 1)
    chart_start_dt = timezone.make_aware(datetime.combine(chart_start_date, datetime.min.time()))
    chart_conversations = Conversation.objects.filter(created_at__gte=chart_start_dt)
    chart_leads = SalesLead.objects.filter(created_at__gte=chart_start_dt)
    chart_costs = AIUsageCost.objects.filter(created_at__gte=chart_start_dt)

    conversations_by_day = {
        row['day']: row['count']
        for row in chart_conversations.annotate(day=TruncDate('created_at')).values('day').annotate(count=Count('id'))
    }
    leads_by_day = {
        row['day']: row['count']
        for row in chart_leads.annotate(day=TruncDate('created_at')).values('day').annotate(count=Count('id'))
    }
    costs_by_day = {
        row['day']: row['total'] or 0
        for row in chart_costs.annotate(day=TruncDate('created_at')).values('day').annotate(total=Sum('total_cost_vnd'))
    }
    raw_daily_points = []
    for offset in range(chart_days):
        day = chart_start_date + timedelta(days=offset)
        raw_daily_points.append({
            'label': day.strftime('%d/%m'),
            'conversations': conversations_by_day.get(day, 0),
            'leads': leads_by_day.get(day, 0),
            'cost': costs_by_day.get(day, 0),
        })
    max_daily_volume = max(
        [point['conversations'] + point['leads'] for point in raw_daily_points] or [1],
        default=1,
    )
    daily_points = []
    for point in raw_daily_points:
        conversation_height = max(4, int(point['conversations'] / max_daily_volume * 120)) if point['conversations'] else 4
        lead_height = max(4, int(point['leads'] / max_daily_volume * 120)) if point['leads'] else 4
        daily_points.append({
            **point,
            'cost_label': fmt_vnd(point['cost']),
            'conversation_height': conversation_height,
            'lead_height': lead_height,
        })

    event_labels = {
        'phone_collected': 'Thu SĐT',
        'need_collected': 'Thu nhu cầu',
        'address_collected': 'Thu địa chỉ',
        'lead_created': 'Tạo lead',
        'lead_qualified': 'Lead đủ điều kiện',
        'lead_first_human_touch': 'Sale follow-up',
        'conversation_flagged': 'Gắn cờ hội thoại',
        'conversation_escalated': 'Chuyển human',
        'phone_should_ask': 'Cần hỏi SĐT',
        'phone_ask_missed': 'Bỏ sót SĐT',
        'need_should_ask': 'Cần hỏi nhu cầu',
        'need_ask_missed': 'Bỏ sót nhu cầu',
        'ai_usage_cost_recorded': 'Ghi nhận chi phí AI',
        'full_db_lead': 'Full DB lead',
    }

    event_rows = list(
        events.values('event_type')
        .annotate(count=Count('id'))
        .order_by('-count', 'event_type')[:10]
    )
    max_event_count = max([row['count'] for row in event_rows] or [1])
    event_mix = [
        {
            'label': event_labels.get(row['event_type'], row['event_type'].replace('_', ' ')),
            'event_type': row['event_type'],
            'count': fmt_int(row['count']),
            'width': max(4, int(row['count'] / max_event_count * 100)),
        }
        for row in event_rows
    ]

    def summarize_metadata(metadata):
        if not metadata:
            return ''
        parts = []
        for key in ['reason', 'issue_flags', 'field', 'decision', 'source', 'phone', 'need', 'address']:
            value = metadata.get(key)
            if value in (None, '', [], {}):
                continue
            if isinstance(value, list):
                value = ', '.join(str(item) for item in value[:3])
            elif isinstance(value, dict):
                value = json.dumps(value, ensure_ascii=False)[:80]
            parts.append(f"{key}: {value}")
            if len(parts) == 2:
                break
        return ' · '.join(parts)

    recent_events = []
    for event in events.order_by('-created_at')[:24]:
        conversation_url = ''
        if event.session_id and '/' not in event.session_id:
            conversation_url = reverse('conversation_detail', args=[event.session_id])
        recent_events.append({
            'time': timezone.localtime(event.created_at).strftime('%d/%m %H:%M'),
            'label': event_labels.get(event.event_type, event.event_type.replace('_', ' ')),
            'event_type': event.event_type,
            'actor': event.get_actor_type_display(),
            'source': event.source or 'system',
            'target': event.session_id or (str(event.lead_id)[:8] if event.lead_id else 'N/A'),
            'metadata': summarize_metadata(event.metadata),
            'conversation_url': conversation_url,
            'lead_url': reverse('sales_lead_detail', args=[event.lead_id]) if event.lead_id else '',
        })

    def fmt_time(value):
        return timezone.localtime(value).strftime('%d/%m %H:%M') if value else '-'

    def conversation_url_for_session(session_id):
        if session_id and '/' not in session_id:
            return reverse('conversation_detail', args=[session_id])
        return ''

    def metric_item(label, value):
        return {'label': label, 'value': value}

    def evidence_item(label, value='', meta='', url=''):
        return {
            'label': label,
            'value': value,
            'meta': meta,
            'url': url,
        }

    def event_evidence(event_queryset, limit=5):
        rows = []
        for event in event_queryset.order_by('-created_at')[:limit]:
            target = event.session_id or (str(event.lead_id)[:8] if event.lead_id else 'N/A')
            url = conversation_url_for_session(event.session_id)
            if not url and event.lead_id:
                url = reverse('sales_lead_detail', args=[event.lead_id])
            meta = summarize_metadata(event.metadata) or event.source or event.get_actor_type_display()
            rows.append(evidence_item(
                event_labels.get(event.event_type, event.event_type.replace('_', ' ')),
                target,
                f"{fmt_time(event.created_at)} · {meta}",
                url,
            ))
        return rows

    def conversation_evidence(conversation_queryset, limit=5):
        rows = []
        for conversation in conversation_queryset.order_by('-last_message_at')[:limit]:
            rows.append(evidence_item(
                conversation.session_id,
                conversation.get_channel_display(),
                f"Tin cuối {fmt_time(conversation.last_message_at)} · mode {conversation.get_mode_display()}",
                conversation_url_for_session(conversation.session_id),
            ))
        return rows

    def customer_evidence(customer_queryset, value_getter, limit=5):
        rows = []
        for customer in customer_queryset.select_related('conversation').order_by('-updated_at')[:limit]:
            identifier = customer.phone or customer.name or customer.conversation.session_id
            rows.append(evidence_item(
                identifier,
                value_getter(customer),
                f"Cập nhật {fmt_time(customer.updated_at)}",
                conversation_url_for_session(customer.conversation.session_id),
            ))
        return rows

    def lead_evidence(lead_queryset, limit=5):
        rows = []
        for lead in lead_queryset.select_related('customer', 'conversation').order_by('-created_at')[:limit]:
            customer = lead.customer
            identifier = customer.phone or customer.name or str(lead.id)[:8]
            detail = lead.product_interest_text or lead.customer_need_detail or lead.source_intent or 'Chưa có mô tả nhu cầu'
            rows.append(evidence_item(
                identifier,
                lead.get_status_display(),
                f"{fmt_time(lead.created_at)} · {detail[:120]}",
                reverse('sales_lead_detail', args=[lead.id]),
            ))
        return rows

    def cost_evidence(cost_queryset, limit=5):
        rows = []
        for cost in cost_queryset.order_by('-created_at')[:limit]:
            label = cost.model_name or cost.provider or 'AI usage'
            rows.append(evidence_item(
                label,
                fmt_vnd(cost.total_cost_vnd),
                f"{fmt_time(cost.created_at)} · {fmt_int(cost.total_tokens)} tokens · {cost.session_id or 'N/A'}",
                conversation_url_for_session(cost.session_id),
            ))
        return rows

    issue_flag_counts = Counter()
    for metadata in events.filter(event_type='conversation_flagged').values_list('metadata', flat=True):
        flags = metadata.get('issue_flags') if isinstance(metadata, dict) else None
        if isinstance(flags, str):
            flags = [flags]
        if isinstance(flags, list):
            issue_flag_counts.update(str(flag) for flag in flags if flag)
    issue_flag_evidence = [
        evidence_item(flag, fmt_int(count), 'issue_flags trong conversation_flagged')
        for flag, count in issue_flag_counts.most_common(5)
    ]

    qualified_statuses_label = ', '.join(sorted(QUALIFIED_LEAD_STATUSES))
    common_sources = [
        'Conversation, Customer, SalesLead',
        'ConversationKPIEvent event stream',
        'AIUsageCost cho chi phí AI',
    ]
    kpi_details = {
        1: {
            'key': 'total-conversations',
            'definition': 'Tổng số hội thoại được tạo trong khoảng thời gian đang lọc.',
            'formula': 'COUNT(Conversation.created_at trong kỳ).',
            'metrics': [
                metric_item('Hội thoại', fmt_int(total_conversations)),
                metric_item('KPI events', fmt_int(total_events)),
            ],
            'sources': ['core.models.Conversation.created_at', 'core.models.Conversation.session_id'],
            'evidence': conversation_evidence(conversations),
            'recommendation': 'Dùng KPI này làm denominator gốc khi đọc các tỷ lệ theo hội thoại.',
        },
        2: {
            'key': 'today-conversations',
            'definition': 'Số hội thoại mới từ 00:00 hôm nay theo timezone ứng dụng.',
            'formula': 'COUNT(Conversation.created_at >= đầu ngày hiện tại).',
            'metrics': [
                metric_item('Hôm nay', fmt_int(today_conversations)),
                metric_item('Ngày cao nhất 30 ngày', fmt_int(max_recent_daily_conversations)),
            ],
            'sources': ['core.models.Conversation.created_at'],
            'evidence': conversation_evidence(conversations.filter(created_at__gte=today_start)),
            'recommendation': 'So sánh với trend 30 ngày để phát hiện ngày traffic bất thường.',
        },
        3: {
            'key': 'usable-leads',
            'definition': 'Lead có đủ SĐT và nhu cầu, đủ điều kiện để sale xử lý tiếp.',
            'formula': 'COUNT(SalesLead có customer.phone và customer_need_detail/product_interest_text).',
            'metrics': [
                metric_item('Lead usable', fmt_int(usable_leads)),
                metric_item('Tổng lead', fmt_int(lead_count)),
                metric_item('Tỷ trọng', fmt_pct(pct(usable_leads, lead_count))),
            ],
            'sources': ['core.sales_models.SalesLead', 'core.sales_models.SalesCustomer.phone'],
            'evidence': lead_evidence(leads.filter(lead_phone_q & lead_need_q).distinct()),
            'recommendation': 'Nếu tỷ lệ thấp, đọc KPI 6, 7, 11, 12 để biết thiếu SĐT hay thiếu nhu cầu.',
        },
        4: {
            'key': 'full-db-leads',
            'definition': 'Lead đủ SĐT, nhu cầu và địa chỉ.',
            'formula': 'COUNT(Customer.full_db_at hoặc SalesLead.full_db_at trong kỳ).',
            'metrics': [
                metric_item('Full DB lead', fmt_int(full_db_leads)),
                metric_item('Tổng lead', fmt_int(lead_count)),
                metric_item('Tỷ trọng', fmt_pct(pct(full_db_leads, lead_count))),
            ],
            'sources': ['Customer.full_db_at', 'SalesLead.full_db_at', 'ConversationKPIEvent.full_db_lead'],
            'evidence': event_evidence(events.filter(event_type='full_db_lead')) or lead_evidence(leads.filter(
                Q(full_db_at__isnull=False) | (lead_phone_q & lead_need_q & lead_address_q)
            ).distinct()),
            'recommendation': 'Kiểm tra các lead thiếu address nếu KPI này thấp nhưng KPI 3 đã tốt.',
        },
        5: {
            'key': 'conversation-to-lead',
            'definition': 'Tỷ lệ hội thoại tạo được ít nhất một lead.',
            'formula': 'Số hội thoại có lead / tổng hội thoại.',
            'metrics': [
                metric_item('Hội thoại có lead', fmt_int(lead_conversation_count)),
                metric_item('Tổng hội thoại', fmt_int(total_conversations)),
                metric_item('Conversion', fmt_pct(conversation_to_lead_rate)),
            ],
            'sources': ['SalesLead.conversation_id', 'Conversation.id', 'ConversationKPIEvent.lead_created'],
            'evidence': event_evidence(events.filter(event_type='lead_created')) or lead_evidence(leads),
            'recommendation': 'Đối chiếu event lead_created với record SalesLead nếu conversion lệch bất thường.',
        },
        6: {
            'key': 'phone-coverage',
            'definition': 'Tỷ lệ hội thoại đã thu được SĐT khách hàng.',
            'formula': 'Số conversation có Customer.phone / tổng hội thoại.',
            'metrics': [
                metric_item('Có SĐT', fmt_int(phone_conversations)),
                metric_item('Tổng hội thoại', fmt_int(total_conversations)),
                metric_item('Coverage', fmt_pct(phone_rate)),
            ],
            'sources': ['Customer.phone', 'Customer.phone_collected_at', 'ConversationKPIEvent.phone_collected'],
            'evidence': event_evidence(events.filter(event_type='phone_collected')) or customer_evidence(customers.filter(phone__gt=''), lambda customer: customer.phone),
            'recommendation': 'Nếu coverage thấp, kiểm tra KPI 11 để biết bot có bỏ qua cơ hội xin SĐT không.',
        },
        7: {
            'key': 'need-coverage',
            'definition': 'Tỷ lệ hội thoại đã thu được nhu cầu hoặc sản phẩm khách quan tâm.',
            'formula': 'Số conversation có Customer.needs/product interest / tổng hội thoại.',
            'metrics': [
                metric_item('Có nhu cầu', fmt_int(need_conversations)),
                metric_item('Tổng hội thoại', fmt_int(total_conversations)),
                metric_item('Coverage', fmt_pct(need_rate)),
            ],
            'sources': ['Customer.needs_latest', 'Customer.products_latest', 'ConversationKPIEvent.need_collected'],
            'evidence': event_evidence(events.filter(event_type='need_collected')) or customer_evidence(customers.filter(Q(needs_latest__gt='') | Q(products_latest__gt='')), lambda customer: (customer.needs_latest or customer.products_latest)[:120]),
            'recommendation': 'Nếu coverage thấp, kiểm tra KPI 12 và audit trail need_should_ask/need_ask_missed.',
        },
        8: {
            'key': 'qualified-leads',
            'definition': 'Tỷ lệ lead đã vào nhóm trạng thái qualified trở lên.',
            'formula': 'Lead status thuộc nhóm qualified / tổng lead.',
            'metrics': [
                metric_item('Qualified lead', fmt_int(qualified_leads)),
                metric_item('Tổng lead', fmt_int(lead_count)),
                metric_item('Status tính SQL', qualified_statuses_label),
            ],
            'sources': ['SalesLead.status', 'SalesLead.qualified_at', 'ConversationKPIEvent.lead_qualified'],
            'evidence': event_evidence(events.filter(event_type='lead_qualified')) or lead_evidence(leads.filter(
                Q(qualified_at__isnull=False) | Q(status__in=sorted(QUALIFIED_LEAD_STATUSES))
            ).distinct()),
            'recommendation': 'Nếu SQL thấp, kiểm tra UI/API cập nhật status và việc auto-set qualified_at.',
        },
        9: {
            'key': 'flagged-conversations',
            'definition': 'Tỷ lệ hội thoại bị gắn cờ chất lượng hoặc lỗi pipeline.',
            'formula': 'Số hội thoại có conversation_flagged / tổng hội thoại.',
            'metrics': [
                metric_item('Hội thoại bị flag', fmt_int(flagged_conversations)),
                metric_item('Tổng hội thoại', fmt_int(total_conversations)),
                metric_item('Flag rate', fmt_pct(flag_rate)),
            ],
            'sources': ['ConversationKPIEvent.conversation_flagged', 'metadata.issue_flags'],
            'evidence': issue_flag_evidence + event_evidence(events.filter(event_type='conversation_flagged')),
            'recommendation': 'Ưu tiên đọc issue_flags đứng đầu để xác định lỗi Flowise/tool hay lỗi logic KPI.',
        },
        10: {
            'key': 'human-escalation',
            'definition': 'Tỷ lệ hội thoại đã được chuyển sang người thật.',
            'formula': 'Conversation.first_escalated_to_human_at có giá trị / tổng hội thoại.',
            'metrics': [
                metric_item('Đã chuyển human', fmt_int(escalated_conversations)),
                metric_item('Tổng hội thoại', fmt_int(total_conversations)),
                metric_item('Escalation rate', fmt_pct(escalation_rate)),
            ],
            'sources': ['Conversation.first_escalated_to_human_at', 'ConversationKPIEvent.conversation_escalated'],
            'evidence': event_evidence(events.filter(event_type='conversation_escalated')) or conversation_evidence(conversations.filter(first_escalated_to_human_at__isnull=False)),
            'recommendation': 'Đọc reason/source trong evidence để phân biệt escalation chủ động và lỗi bot.',
        },
        11: {
            'key': 'phone-ask-missed',
            'definition': 'Tỷ lệ cơ hội nên hỏi SĐT nhưng không có phone_asked theo sau.',
            'formula': 'phone_ask_missed / (phone_should_ask + phone_ask_missed).',
            'metrics': [
                metric_item('Bỏ sót', fmt_int(phone_ask_missed)),
                metric_item('Cơ hội cần hỏi', fmt_int(phone_should_ask)),
                metric_item('Miss rate', fmt_pct(phone_miss_rate)),
            ],
            'sources': ['ConversationKPIEvent.phone_should_ask', 'ConversationKPIEvent.phone_ask_missed', 'ConversationKPIEvent.phone_asked'],
            'evidence': event_evidence(events.filter(event_type__in=['phone_ask_missed', 'phone_should_ask'])),
            'recommendation': 'Nếu cùng session lặp nhiều lần, kiểm tra cooldown và safety net append câu hỏi SĐT.',
        },
        12: {
            'key': 'need-ask-missed',
            'definition': 'Tỷ lệ cơ hội nên hỏi nhu cầu nhưng không có need_asked theo sau.',
            'formula': 'need_ask_missed / (need_should_ask + need_ask_missed).',
            'metrics': [
                metric_item('Bỏ sót', fmt_int(need_ask_missed)),
                metric_item('Cơ hội cần hỏi', fmt_int(need_should_ask)),
                metric_item('Miss rate', fmt_pct(need_miss_rate)),
            ],
            'sources': ['ConversationKPIEvent.need_should_ask', 'ConversationKPIEvent.need_ask_missed', 'ConversationKPIEvent.need_asked'],
            'evidence': event_evidence(events.filter(event_type__in=['need_ask_missed', 'need_should_ask'])),
            'recommendation': 'Nếu denominator bằng 0, detector need_should_ask chưa chạy hoặc chưa được backfill.',
        },
        13: {
            'key': 'lead-follow-up',
            'definition': 'Thời gian trung bình từ lúc tạo lead đến lần human touch đầu tiên.',
            'formula': 'AVG(SalesLead.first_human_touch_at - SalesLead.created_at).',
            'metrics': [
                metric_item('Lead đã có human touch', fmt_int(len(followup_seconds))),
                metric_item('Tổng lead', fmt_int(lead_count)),
                metric_item('SLA trung bình', fmt_duration(avg_followup_seconds)),
            ],
            'sources': ['SalesLead.created_at', 'SalesLead.first_human_touch_at', 'ConversationKPIEvent.lead_first_human_touch'],
            'evidence': event_evidence(events.filter(event_type='lead_first_human_touch')) or lead_evidence(leads.exclude(first_human_touch_at__isnull=True)),
            'recommendation': 'Nếu SLA cao, kiểm tra task notify lead_created và số lead chưa được sale chạm.',
        },
        14: {
            'key': 'cost-per-lead',
            'definition': 'Chi phí AI trung bình để tạo một lead.',
            'formula': 'SUM(AIUsageCost.total_cost_vnd) / COUNT(SalesLead).',
            'metrics': [
                metric_item('Tổng chi phí AI', fmt_vnd(total_cost_vnd)),
                metric_item('Tổng lead', fmt_int(lead_count)),
                metric_item('Chi phí / lead', fmt_vnd(cost_per_lead)),
            ],
            'sources': ['AIUsageCost.total_cost_vnd', 'SalesLead.created_at', 'ConversationKPIEvent.ai_usage_cost_recorded'],
            'evidence': cost_evidence(costs) or event_evidence(events.filter(event_type__in=['ai_usage_cost_recorded', 'ai_usage_recorded'])),
            'recommendation': 'Nếu chi phí 0đ nhưng có ai_usage events, kiểm tra parser usageMetadata và bảng AIUsageCost.',
        },
        15: {
            'key': 'cost-per-full-db-lead',
            'definition': 'Chi phí AI trung bình để tạo một full DB lead.',
            'formula': 'SUM(AIUsageCost.total_cost_vnd) / COUNT(full DB lead).',
            'metrics': [
                metric_item('Tổng chi phí AI', fmt_vnd(total_cost_vnd)),
                metric_item('Full DB lead', fmt_int(full_db_leads)),
                metric_item('Chi phí / full DB lead', fmt_vnd(cost_per_full_db_lead)),
            ],
            'sources': ['AIUsageCost.total_cost_vnd', 'Customer.full_db_at', 'SalesLead.full_db_at'],
            'evidence': cost_evidence(costs) or event_evidence(events.filter(event_type='full_db_lead')),
            'recommendation': 'Đọc cùng KPI 4 để biết chi phí cao do AI usage hay do tỷ lệ full DB thấp.',
        },
    }

    for item in kpis:
        detail = kpi_details.get(item['number'], {})
        item.update({
            'key': detail.get('key', f"kpi-{item['number']}"),
            'definition': detail.get('definition', ''),
            'formula': detail.get('formula', ''),
            'detail_metrics': detail.get('metrics', []),
            'sources': detail.get('sources', common_sources),
            'evidence': detail.get('evidence', []),
            'recommendation': detail.get('recommendation', ''),
        })

    status_summary = {
        'good': sum(1 for item in kpis if item['state'] == 'good'),
        'warn': sum(1 for item in kpis if item['state'] == 'warn'),
        'bad': sum(1 for item in kpis if item['state'] == 'bad'),
        'info': sum(1 for item in kpis if item['state'] == 'info'),
    }

    context = {
        'days_value': 'all' if days is None else str(days),
        'period_label': 'Toàn bộ dữ liệu' if days is None else f'{days} ngày gần nhất',
        'period_options': [
            {'value': '7', 'label': '7 ngày'},
            {'value': '30', 'label': '30 ngày'},
            {'value': '90', 'label': '90 ngày'},
            {'value': '180', 'label': '180 ngày'},
            {'value': 'all', 'label': 'Toàn bộ'},
        ],
        'kpis': kpis,
        'status_summary': status_summary,
        'daily_points': daily_points,
        'event_mix': event_mix,
        'recent_events': recent_events,
        'totals': {
            'conversations': fmt_int(total_conversations),
            'leads': fmt_int(lead_count),
            'events': fmt_int(total_events),
            'cost': fmt_vnd(total_cost_vnd),
            'full_db_rate': fmt_pct(pct(full_db_leads, lead_count)),
            'miss_rate': fmt_pct(pct(phone_ask_missed + need_ask_missed, phone_should_ask + need_should_ask)),
        },
    }
    return render(request, 'core/kpi_dashboard.html', context)


def statistics(request):
    """
    Statistics page showing analytics and insights
    """
    if not request.user.is_authenticated:
        messages.info(request, 'Vui lòng đăng nhập để xem thống kê')
        return redirect('/')

    filters = _parse_statistics_export_filters(request)
    days = filters['days']
    date_from = filters['date_from']
    date_to = filters['date_to']
    has_phone = filters['has_phone']
    window_start = filters['window_start']
    window_end = filters['window_end']
    period_label = filters['period_label']

    latest_lead_status_subquery = (
        SalesLead.objects
        .filter(conversation=OuterRef('pk'))
        .order_by('-updated_at')
        .values('status')[:1]
    )
    sales_lead_status_labels = dict(SalesLead.STATUS_CHOICES)

    base_conversations_queryset = _build_statistics_filtered_conversations_queryset(
        window_start=window_start,
        window_end=window_end,
    ).annotate(
        latest_lead_status=Subquery(latest_lead_status_subquery)
    )

    filtered_scope_conversations = None
    scope_messages_by_session = {}

    if has_phone in ('yes', 'no'):
        filtered_scope_conversations, scope_messages_by_session = _apply_has_phone_filter_to_conversations(
            base_conversations_queryset,
            has_phone,
        )
        scope_session_ids = [conv.session_id for conv in filtered_scope_conversations]
        channel_stats = {
            'facebook': sum(1 for conv in filtered_scope_conversations if conv.channel == 'facebook'),
            'zalo': sum(1 for conv in filtered_scope_conversations if conv.channel == 'zalo'),
            'web': sum(1 for conv in filtered_scope_conversations if conv.channel == 'web'),
        }
        mode_stats = {
            'bot': sum(1 for conv in filtered_scope_conversations if conv.mode == 'bot'),
            'human': sum(1 for conv in filtered_scope_conversations if conv.mode == 'human'),
        }
        total_conversations = len(filtered_scope_conversations)
        new_conversations = sum(
            1
            for conv in filtered_scope_conversations
            if conv.created_at and window_start <= conv.created_at <= window_end
        )
        active_conversations = sum(
            1
            for conv in filtered_scope_conversations
            if conv.last_message_at and conv.last_message_at >= timezone.now() - timedelta(hours=24)
        )
        customer_channel_queryset = Customer.objects.filter(conversation__session_id__in=scope_session_ids)
        statistics_messages_queryset = _build_statistics_messages_queryset(
            window_start=window_start,
            window_end=window_end,
            session_ids=scope_session_ids,
        )
        channel_map = {conv.session_id: conv.channel for conv in filtered_scope_conversations}
    else:
        scope_session_ids = None
        channel_counts = {
            row['channel']: row['count']
            for row in base_conversations_queryset.order_by().values('channel').annotate(count=Count('id'))
        }
        channel_stats = {
            'facebook': channel_counts.get('facebook', 0),
            'zalo': channel_counts.get('zalo', 0),
            'web': channel_counts.get('web', 0),
        }
        mode_counts = {
            row['mode']: row['count']
            for row in base_conversations_queryset.order_by().values('mode').annotate(count=Count('id'))
        }
        mode_stats = {
            'bot': mode_counts.get('bot', 0),
            'human': mode_counts.get('human', 0),
        }
        total_conversations = base_conversations_queryset.count()
        new_conversations = base_conversations_queryset.filter(
            created_at__gte=window_start,
            created_at__lte=window_end,
        ).count()
        active_conversations = base_conversations_queryset.filter(
            last_message_at__gte=timezone.now() - timedelta(hours=24)
        ).count()
        customer_channel_queryset = Customer.objects.filter(conversation__in=base_conversations_queryset)
        statistics_messages_queryset = _build_statistics_messages_queryset(
            window_start=window_start,
            window_end=window_end,
            session_ids=base_conversations_queryset.order_by().values('session_id'),
        )
        channel_map = dict(base_conversations_queryset.order_by().values_list('session_id', 'channel'))

    customer_channel_counts = {
        row['conversation__channel']: row['count']
        for row in customer_channel_queryset.order_by().values('conversation__channel').annotate(count=Count('id'))
    }
    customer_channel_stats = {
        'facebook': customer_channel_counts.get('facebook', 0),
        'zalo': customer_channel_counts.get('zalo', 0),
        'web': customer_channel_counts.get('web', 0),
    }
    total_customers_in_period = customer_channel_queryset.count()

    message_counts_by_direction = {
        row['direction']: row['count']
        for row in statistics_messages_queryset.order_by().values('direction').annotate(count=Count('id'))
    }
    message_stats = {
        'in': message_counts_by_direction.get('in', 0),
        'out': message_counts_by_direction.get('out', 0),
        'agent': message_counts_by_direction.get('agent', 0),
    }
    total_messages = sum(message_stats.values())

    daily_stats = _build_statistics_daily_stats(
        window_start=window_start,
        window_end=window_end,
        conversations=filtered_scope_conversations if filtered_scope_conversations is not None else base_conversations_queryset,
        messages_queryset=statistics_messages_queryset,
        channel_map=channel_map,
    )

    period_conversations = (
        filtered_scope_conversations
        if filtered_scope_conversations is not None
        else list(base_conversations_queryset.order_by('-last_message_at'))
    )
    period_messages_by_session = dict(scope_messages_by_session)
    if period_conversations:
        missing_identity_session_ids = [
            conv.session_id for conv in period_conversations
            if not _get_statistics_structured_customer_phone(conv)
            or not _get_statistics_structured_customer_name(conv)
        ]
        if missing_identity_session_ids:
            extra_messages = _group_messages_by_session(missing_identity_session_ids)
            for session_id, session_messages in extra_messages.items():
                period_messages_by_session.setdefault(session_id, session_messages)

    period_people_with_phone = []
    period_people_pending_phone = []
    period_people_cannot_get_phone = []

    for conv in period_conversations:
        session_messages = period_messages_by_session.get(conv.session_id, [])
        customer_name = _get_statistics_customer_name(conv, session_messages) or conv.user_id or conv.session_id
        customer_phone = _get_statistics_customer_phone(conv, session_messages)
        phone_status_code, phone_status_label = _classify_conversation_phone_status(
            customer_phone,
            getattr(conv, 'latest_lead_status', ''),
        )

        summary_item = {
            'name': customer_name,
            'phone': customer_phone,
            'chat_link': request.build_absolute_uri(reverse('conversation_detail', args=[conv.session_id])),
            'channel': conv.get_channel_display(),
            'channel_code': conv.channel,
            'phone_status_code': phone_status_code,
            'phone_status_label': phone_status_label,
            'lead_status_label': sales_lead_status_labels.get(getattr(conv, 'latest_lead_status', ''), ''),
        }

        if phone_status_code == 'has_phone':
            period_people_with_phone.append(summary_item)
        elif phone_status_code == 'cannot_get_phone':
            period_people_cannot_get_phone.append(summary_item)
        else:
            period_people_pending_phone.append(summary_item)

    contact_summary = {
        'period_label': period_label,
        'total_contacted': len(period_conversations),
        'with_phone_count': len(period_people_with_phone),
        'pending_phone_count': len(period_people_pending_phone),
        'cannot_get_phone_count': len(period_people_cannot_get_phone),
        'without_phone_count': len(period_people_pending_phone) + len(period_people_cannot_get_phone),
        'pending_phone_people': period_people_pending_phone,
        'cannot_get_phone_people': period_people_cannot_get_phone,
    }

    if filtered_scope_conversations is not None:
        paginator = Paginator(filtered_scope_conversations, 20)
    else:
        paginator = Paginator(base_conversations_queryset.order_by('-last_message_at'), 20)

    page_num = request.GET.get('page', 1)
    page_obj = paginator.get_page(page_num)
    recent_conversations = list(page_obj)
    recent_conversations_data = []

    if recent_conversations:
        session_ids = [conv.session_id for conv in recent_conversations]
        if filtered_scope_conversations is not None:
            messages_by_session = {
                session_id: scope_messages_by_session.get(session_id, [])
                for session_id in session_ids
            }
            missing_page_session_ids = [
                session_id for session_id in session_ids
                if session_id not in scope_messages_by_session
            ]
            if missing_page_session_ids:
                messages_by_session.update(_group_messages_by_session(missing_page_session_ids))
        else:
            messages_by_session = _group_messages_by_session(session_ids)

        row_number_start = page_obj.start_index() if paginator.count else 0

        for row_number, conv in enumerate(recent_conversations, start=row_number_start):
            session_messages = messages_by_session.get(conv.session_id, [])
            metadata = conv.metadata or {}

            customer_name = _get_statistics_customer_name(conv, session_messages)
            customer_phone = _get_statistics_customer_phone(conv, session_messages)
            phone_status_code, phone_status_label = _classify_conversation_phone_status(
                customer_phone,
                getattr(conv, 'latest_lead_status', ''),
            )

            customer_needs = ''
            customer_needs_list = []
            if metadata:
                customer_needs_list = _normalize_customer_needs_list(metadata.get('nhu_cau_khach_hang_list', []))
                if not customer_needs_list:
                    single_need = (
                        metadata.get('nhu_cau_khach_hang')
                        or metadata.get('intent_khang_hang')
                        or metadata.get('intent')
                        or metadata.get('customer_intent')
                    )
                    if single_need and single_need != 'null' and single_need != 'Chưa cung cấp':
                        customer_needs_list = [single_need]

                if customer_needs_list:
                    customer_needs = customer_needs_list[-1]
                else:
                    customer_needs = _extract_customer_needs(session_messages)
            else:
                customer_needs = _extract_customer_needs(session_messages)
                if customer_needs:
                    customer_needs_list = [customer_needs]

            store_location = _clean_conversation_value(_extract_store_location(session_messages, metadata))

            latest_ts = conv.last_message_at
            if session_messages:
                last_msg = session_messages[-1]
                latest_ts = last_msg.ts or latest_ts
            if not latest_ts:
                latest_ts = conv.created_at
            if latest_ts:
                latest_ts = timezone.localtime(latest_ts)
            date_str = latest_ts.strftime('%Y-%m-%d %H:%M') if latest_ts else ''

            tags = conv.tags or []
            if not isinstance(tags, list):
                tags = [tags]
            notes = ', '.join(str(tag) for tag in tags if tag)

            recent_conversations_data.append({
                'row_number': row_number,
                'uid': conv.user_id,
                'date': date_str,
                'customer_name': customer_name,
                'customer_phone': customer_phone,
                'phone_status_code': phone_status_code,
                'phone_status_label': phone_status_label,
                'lead_status_label': sales_lead_status_labels.get(getattr(conv, 'latest_lead_status', ''), ''),
                'customer_needs': customer_needs,
                'customer_needs_list': customer_needs_list,
                'customer_needs_list_json': json.dumps(customer_needs_list, ensure_ascii=False) if customer_needs_list else "[]",
                'store_location': store_location,
                'notes': notes,
                'channel': conv.get_channel_display(),
                'channel_code': conv.channel,
                'chat_link': request.build_absolute_uri(reverse('conversation_detail', args=[conv.session_id])),
                'session_id': conv.session_id,
            })

    context = {
        'days': days,
        'date_from': date_from,
        'date_to': date_to,
        'total_conversations': total_conversations,
        'new_conversations': new_conversations,
        'conversations_secondary_text': f'{new_conversations} tạo mới',
        'channel_stats': channel_stats,
        'total_customers_in_period': total_customers_in_period,
        'customer_channel_stats': customer_channel_stats,
        'mode_stats': mode_stats,
        'total_messages': total_messages,
        'message_stats': message_stats,
        'messages_secondary_text': f"{message_stats['in']} từ khách",
        'active_conversations': active_conversations,
        'daily_stats': daily_stats,
        'contact_summary': contact_summary,
        'recent_conversations': recent_conversations_data,
        'has_phone': has_phone,
        'page_obj': page_obj,
        'current_export_query': urlencode({
            'days': days,
            **({'date_from': date_from} if date_from else {}),
            **({'date_to': date_to} if date_to else {}),
            **({'has_phone': has_phone} if has_phone else {}),
        }),
    }

    return render(request, 'core/statistics.html', context)


def _normalize_customer_needs_list(value):
    if not value:
        return []

    if isinstance(value, str):
        value = value.strip()
        if not value:
            return []
        if value.startswith('['):
            try:
                parsed = json.loads(value)
            except (TypeError, ValueError):
                parsed = None
            if isinstance(parsed, list):
                value = parsed
            elif parsed:
                value = [parsed]
            else:
                return []
        else:
            value = [value]
    elif isinstance(value, (tuple, set)):
        value = list(value)
    elif not isinstance(value, list):
        value = [value]

    normalized = []
    for item in value:
        if item is None:
            continue
        text = str(item).strip()
        if text and text.lower() != 'null':
            normalized.append(text)
    return normalized


def _extract_customer_needs(messages):
    """
    TrÃ­ch xuáº¥t nhu cáº§u khÃ¡ch hÃ ng tá»« tin nháº¯n
    Sá»­ dá»¥ng model Label Ä‘á»ƒ láº¥y tá»« khÃ³a phÃ¢n loáº¡i
    """
    if not messages:
        return ''
    
    # Láº¥y cÃ¡c label Ä‘ang active tá»« database, sáº¯p xáº¿p theo priority
    try:
        labels = Label.objects.filter(is_active=True).order_by('-priority', 'name')
    except:
        # Fallback náº¿u model chÆ°a cÃ³ hoáº·c chÆ°a migrate
        labels = []
    
    # TÃ¬m nhu cáº§u tá»« tin nháº¯n cá»§a khÃ¡ch hÃ ng (direction='in')
    customer_messages = [msg for msg in messages if msg.direction == 'in' and msg.text]
    
    if not customer_messages:
        return ''
    
    # TÃ¬m tá»« khÃ³a trong táº¥t cáº£ tin nháº¯n cá»§a khÃ¡ch hÃ ng (xem 5 tin nháº¯n Ä‘áº§u)
    all_customer_text = ' '.join([msg.text.lower() for msg in customer_messages[:5] if msg.text])
    
    # Náº¿u khÃ´ng cÃ³ label trong database, dÃ¹ng tá»« khÃ³a máº·c Ä‘á»‹nh
    if not labels:
        keywords = {
            'mua hÃ ng': ['mua', 'muá»‘n mua', 'cáº§n mua', 'tÃ¬m mua', 'mua hÃ ng', 'Ä‘áº·t mua', 'muá»‘n Ä‘áº·t'],
            'sá»­a chá»¯a': ['sá»­a', 'sá»­a chá»¯a', 'bá»‹ há»ng', 'hÆ°', 'lá»—i', 'cáº§n sá»­a', 'sá»­a mÃ¡y', 'sá»­a Ä‘iá»‡n thoáº¡i'],
            'báº£o hÃ nh': ['báº£o hÃ nh', 'Ä‘á»•i', 'Ä‘á»•i mÃ¡y', 'warranty', 'Ä‘á»•i hÃ ng', 'báº£o hÃ nh mÃ¡y'],
            'tá»“n kho': ['tá»“n kho', 'cÃ²n hÃ ng', 'cÃ³ hÃ ng khÃ´ng', 'cÃ²n khÃ´ng', 'cÃ³ sáºµn', 'cÃ²n bÃ¡n'],
        }
        
        detected_needs = []
        for need_type, need_keywords in keywords.items():
            for keyword in need_keywords:
                if keyword in all_customer_text:
                    if need_type not in detected_needs:
                        detected_needs.append(need_type)
                    break
    else:
        # Sá»­ dá»¥ng label tá»« database
        detected_needs = []
        for label in labels:
            keywords = label.get_keywords_lower()
            for keyword in keywords:
                if keyword in all_customer_text:
                    if label.name not in detected_needs:
                        detected_needs.append(label.name)
                    break
    
    # Náº¿u cÃ³ tá»« khÃ³a "mua hÃ ng", láº¥y tin nháº¯n Ä‘áº§y Ä‘á»§ chá»©a thÃ´ng tin sáº£n pháº©m
    if 'mua hÃ ng' in detected_needs or any('mua' in need.lower() for need in detected_needs):
        # TÃ¬m tin nháº¯n cÃ³ chá»©a thÃ´ng tin sáº£n pháº©m (cÃ³ tá»« "mua" vÃ  cÃ³ tÃªn sáº£n pháº©m)
        for msg in customer_messages[:5]:
            if msg.text and 'mua' in msg.text.lower():
                need_text = msg.text.strip()
                # Giá»›i háº¡n Ä‘á»™ dÃ i
                if len(need_text) > 250:
                    need_text = need_text[:250] + '...'
                return need_text
    
    # Náº¿u cÃ³ nhiá»u nhu cáº§u, káº¿t há»£p chÃºng
    if len(detected_needs) > 1:
        return ', '.join(detected_needs)
    
    # Náº¿u cÃ³ má»™t nhu cáº§u cá»¥ thá»ƒ, tráº£ vá» nÃ³
    if detected_needs:
        return detected_needs[0]
    
    # Náº¿u khÃ´ng tÃ¬m tháº¥y tá»« khÃ³a cá»¥ thá»ƒ, láº¥y tin nháº¯n Ä‘áº§u tiÃªn (rÃºt gá»n)
    if customer_messages:
        first_msg = customer_messages[0].text.strip()
        if len(first_msg) > 150:
            return first_msg[:150] + '...'
        return first_msg
    
    return ''


def _extract_phone_from_messages(messages):
    """
    TrÃ­ch xuáº¥t sá»‘ Ä‘iá»‡n thoáº¡i tá»« tin nháº¯n
    """
    if not messages:
        return ''
    
    # Pattern Ä‘á»ƒ tÃ¬m sá»‘ Ä‘iá»‡n thoáº¡i Viá»‡t Nam (10 sá»‘, báº¯t Ä‘áº§u báº±ng 0 hoáº·c +84)
    phone_patterns = [
        r'0\d{9}',  # 0xxxxxxxxx
        r'\+84\d{9}',  # +84xxxxxxxxx
        r'84\d{9}',  # 84xxxxxxxxx
    ]
    
    # TÃ¬m trong tin nháº¯n cá»§a khÃ¡ch hÃ ng (direction='in')
    customer_messages = [msg for msg in messages if msg.direction == 'in' and msg.text]
    
    for msg in customer_messages[:10]:  # Xem 10 tin nháº¯n Ä‘áº§u
        if msg.text:
            text = msg.text.strip()
            # Thá»­ cÃ¡c pattern
            for pattern in phone_patterns:
                matches = re.findall(pattern, text)
                if matches:
                    # Láº¥y sá»‘ Ä‘áº§u tiÃªn tÃ¬m Ä‘Æ°á»£c
                    phone = matches[0]
                    # Chuáº©n hÃ³a: náº¿u báº¯t Ä‘áº§u báº±ng +84 hoáº·c 84, chuyá»ƒn vá» 0
                    if phone.startswith('+84'):
                        phone = '0' + phone[3:]
                    elif phone.startswith('84') and len(phone) == 11:
                        phone = '0' + phone[2:]
                    # Kiá»ƒm tra Ä‘á»™ dÃ i há»£p lá»‡ (10 sá»‘)
                    if len(phone) == 10 and phone.startswith('0'):
                        return phone
    
    return ''


def _extract_store_location(messages, metadata):
    """
    TrÃ­ch xuáº¥t cá»­a hÃ ng Ä‘áº·t lá»‹ch tá»« tin nháº¯n hoáº·c metadata
    """
    # Kiá»ƒm tra metadata trÆ°á»›c
    if metadata and isinstance(metadata, dict):
        store = metadata.get('store') or metadata.get('store_location') or metadata.get('cua_hang')
        if store:
            return store
    
    # TÃ¬m trong tin nháº¯n
    if messages:
        store_keywords = ['cáº§u giáº¥y', 'thÃ¡i hÃ ', 'hÃ  ná»™i', 'há»“ chÃ­ minh', 'Ä‘Ã  náºµng', 'cÃ  mau', 'cá»­a hÃ ng']
        for msg in messages:
            if msg.text:
                text_lower = msg.text.lower()
                for keyword in store_keywords:
                    if keyword in text_lower:
                        # TÃ¬m tá»« khÃ³a vÃ  láº¥y context xung quanh
                        idx = text_lower.find(keyword)
                        start = max(0, idx - 20)
                        end = min(len(msg.text), idx + len(keyword) + 20)
                        return msg.text[start:end].strip()
    
    return ''


def _parse_statistics_export_filters(request, default_days=7):
    days_raw = request.GET.get('days', default_days)
    try:
        days = int(days_raw)
    except (TypeError, ValueError):
        days = default_days
    if days <= 0:
        days = default_days

    date_from = request.GET.get('date_from', '').strip()
    date_to = request.GET.get('date_to', '').strip()
    has_phone = request.GET.get('has_phone', '').strip()
    filter_date_start = None
    filter_date_end = None
    local_tz = timezone.get_current_timezone()

    if date_from:
        try:
            date_from_obj = datetime.strptime(date_from, '%Y-%m-%d').date()
            filter_date_start = timezone.make_aware(
                datetime.combine(date_from_obj, datetime.min.time()),
                local_tz,
            )
        except (ValueError, TypeError):
            date_from = ''

    if date_to:
        try:
            date_to_obj = datetime.strptime(date_to, '%Y-%m-%d').date()
            filter_date_end = timezone.make_aware(
                datetime.combine(date_to_obj, datetime.max.time()),
                local_tz,
            )
        except (ValueError, TypeError):
            date_to = ''

    if filter_date_start and filter_date_end and filter_date_start > filter_date_end:
        date_from, date_to = date_to, date_from
        swapped_start_date = filter_date_end.date()
        swapped_end_date = filter_date_start.date()
        filter_date_start = timezone.make_aware(
            datetime.combine(swapped_start_date, datetime.min.time()),
            local_tz,
        )
        filter_date_end = timezone.make_aware(
            datetime.combine(swapped_end_date, datetime.max.time()),
            local_tz,
        )

    today_local = timezone.localtime(timezone.now(), local_tz).date()
    default_window_start = timezone.make_aware(
        datetime.combine(today_local - timedelta(days=days - 1), datetime.min.time()),
        local_tz,
    )
    default_window_end = timezone.make_aware(
        datetime.combine(today_local, datetime.max.time()),
        local_tz,
    )

    if filter_date_start and filter_date_end:
        window_start = filter_date_start
        window_end = filter_date_end
    elif filter_date_start:
        window_start = filter_date_start
        window_end = default_window_end
    elif filter_date_end:
        end_date = timezone.localtime(filter_date_end, local_tz).date()
        window_end = filter_date_end
        window_start = timezone.make_aware(
            datetime.combine(end_date - timedelta(days=days - 1), datetime.min.time()),
            local_tz,
        )
    else:
        window_start = default_window_start
        window_end = default_window_end

    return {
        'days': days,
        'start_date': window_start,
        'date_from': date_from,
        'date_to': date_to,
        'filter_date_start': filter_date_start,
        'filter_date_end': filter_date_end,
        'has_phone': has_phone,
        'window_start': window_start,
        'window_end': window_end,
        'period_label': _build_statistics_period_label(
            days=days,
            date_from=date_from,
            date_to=date_to,
        ),
    }


def _build_statistics_period_label(*, days, date_from='', date_to=''):
    if date_from and date_to:
        if date_from == date_to:
            return f'Ngày {date_from}'
        return f'Từ {date_from} đến {date_to}'
    if date_from:
        return f'Từ {date_from}'
    if date_to:
        return f'Đến {date_to}'
    return f'{days} ngày gần nhất'


def _clean_conversation_value(value):
    if value is None:
        return ''
    text = str(value).strip()
    if not text or text.lower() in ('null', 'none', 'undefined', 'n/a', 'na', '-'):
        return ''
    return text


def _pick_clean_conversation_value(*values):
    for value in values:
        cleaned = _clean_conversation_value(value)
        if cleaned:
            return cleaned
    return ''


def _get_conversation_customer_profile(conv):
    customer_profile = getattr(conv, '_statistics_customer_profile', None)
    if customer_profile is not None:
        return customer_profile

    try:
        customer_profile = conv.customer_profile
    except Customer.DoesNotExist:
        customer_profile = None

    conv._statistics_customer_profile = customer_profile
    return customer_profile


def _get_conversation_structured_customer_name(conv):
    customer_profile = _get_conversation_customer_profile(conv)
    metadata = conv.metadata or {}

    if conv.channel == 'zalo':
        return _pick_clean_conversation_value(
            getattr(customer_profile, 'name', ''),
            metadata.get('user_name', ''),
            metadata.get('display_name', ''),
            metadata.get('customer_name', ''),
            metadata.get('name', ''),
        )

    if conv.channel == 'facebook':
        return _pick_clean_conversation_value(
            getattr(customer_profile, 'name', ''),
            metadata.get('customer_name', ''),
            metadata.get('name', ''),
            metadata.get('user_name', ''),
            metadata.get('from_name', ''),
        )

    return _pick_clean_conversation_value(
        getattr(customer_profile, 'name', ''),
        metadata.get('customer_name', ''),
        metadata.get('name', ''),
        metadata.get('user_name', ''),
    )


def _get_conversation_structured_customer_phone(conv):
    customer_profile = _get_conversation_customer_profile(conv)
    metadata = conv.metadata or {}
    return _pick_clean_conversation_value(
        getattr(customer_profile, 'phone', ''),
        metadata.get('customer_phone', ''),
        metadata.get('phone', ''),
        metadata.get('phone_number', ''),
        metadata.get('mobile', ''),
    )


def _get_conversation_customer_name(conv, session_messages=None):
    metadata = conv.metadata or {}
    session_messages = session_messages or []
    customer_name = ''

    if conv.channel == 'zalo':
        customer_name = _pick_clean_conversation_value(
            metadata.get('user_name', ''),
            metadata.get('display_name', ''),
            metadata.get('customer_name', ''),
            metadata.get('name', ''),
        )
    elif conv.channel == 'facebook':
        customer_name = _pick_clean_conversation_value(
            metadata.get('customer_name', ''),
            metadata.get('name', ''),
            metadata.get('user_name', ''),
            metadata.get('from_name', ''),
        )
        if not customer_name:
            for msg in session_messages[:10]:
                if not msg.raw or not isinstance(msg.raw, dict):
                    continue
                sender = msg.raw.get('sender', {})
                from_data = msg.raw.get('from', {})
                if sender and isinstance(sender, dict):
                    customer_name = _pick_clean_conversation_value(
                        sender.get('name', ''),
                        sender.get('first_name', ''),
                    )
                    if customer_name:
                        break
                if from_data and isinstance(from_data, dict):
                    customer_name = _pick_clean_conversation_value(
                        from_data.get('name', ''),
                        from_data.get('first_name', ''),
                    )
                    if customer_name:
                        break
        if not customer_name:
            customer_name = 'FB Khách'
    else:
        customer_name = _pick_clean_conversation_value(
            metadata.get('customer_name', ''),
            metadata.get('name', ''),
            metadata.get('user_name', ''),
        ) or 'Khách'

    return _clean_conversation_value(customer_name)


def _get_conversation_customer_phone(conv, session_messages=None):
    metadata = conv.metadata or {}
    customer_phone = _pick_clean_conversation_value(
        metadata.get('customer_phone', ''),
        metadata.get('phone', ''),
        metadata.get('phone_number', ''),
        metadata.get('mobile', ''),
    )
    if not customer_phone:
        customer_phone = _clean_conversation_value(_extract_phone_from_messages(session_messages or []))
    return customer_phone


def _get_statistics_customer_profile(conv):
    customer_profile = getattr(conv, '_statistics_customer_profile', None)
    if customer_profile is not None:
        return customer_profile

    try:
        customer_profile = conv.customer_profile
    except Customer.DoesNotExist:
        customer_profile = None

    conv._statistics_customer_profile = customer_profile
    return customer_profile


def _get_statistics_structured_customer_name(conv):
    customer_profile = _get_statistics_customer_profile(conv)
    metadata = conv.metadata or {}

    if conv.channel == 'zalo':
        return _pick_clean_conversation_value(
            getattr(customer_profile, 'name', ''),
            metadata.get('user_name', ''),
            metadata.get('display_name', ''),
            metadata.get('customer_name', ''),
            metadata.get('name', ''),
        )

    if conv.channel == 'facebook':
        return _pick_clean_conversation_value(
            getattr(customer_profile, 'name', ''),
            metadata.get('customer_name', ''),
            metadata.get('name', ''),
            metadata.get('user_name', ''),
            metadata.get('from_name', ''),
        )

    return _pick_clean_conversation_value(
        getattr(customer_profile, 'name', ''),
        metadata.get('customer_name', ''),
        metadata.get('name', ''),
        metadata.get('user_name', ''),
    )


def _get_statistics_structured_customer_phone(conv):
    customer_profile = _get_statistics_customer_profile(conv)
    metadata = conv.metadata or {}
    return _pick_clean_conversation_value(
        getattr(customer_profile, 'phone', ''),
        metadata.get('customer_phone', ''),
        metadata.get('phone', ''),
        metadata.get('phone_number', ''),
        metadata.get('mobile', ''),
    )


def _get_statistics_customer_name(conv, session_messages=None):
    session_messages = session_messages or []
    customer_name = _get_statistics_structured_customer_name(conv)

    if conv.channel == 'facebook':
        if not customer_name:
            for msg in session_messages[:10]:
                if not msg.raw or not isinstance(msg.raw, dict):
                    continue
                sender = msg.raw.get('sender', {})
                from_data = msg.raw.get('from', {})
                if sender and isinstance(sender, dict):
                    customer_name = _pick_clean_conversation_value(
                        sender.get('name', ''),
                        sender.get('first_name', ''),
                    )
                    if customer_name:
                        break
                if from_data and isinstance(from_data, dict):
                    customer_name = _pick_clean_conversation_value(
                        from_data.get('name', ''),
                        from_data.get('first_name', ''),
                    )
                    if customer_name:
                        break
        if not customer_name:
            customer_name = 'FB Khách'
    elif conv.channel == 'zalo' and not customer_name:
        customer_name = 'Khách Zalo'
    elif not customer_name:
        customer_name = 'Khách'

    return _clean_conversation_value(customer_name)


def _get_statistics_customer_phone(conv, session_messages=None):
    customer_phone = _get_statistics_structured_customer_phone(conv)
    if not customer_phone:
        customer_phone = _clean_conversation_value(_extract_phone_from_messages(session_messages or []))
    return customer_phone


def _get_conversation_customer_name(conv, session_messages=None):
    return _get_statistics_customer_name(conv, session_messages)


def _get_conversation_customer_phone(conv, session_messages=None):
    return _get_statistics_customer_phone(conv, session_messages)


def _classify_conversation_phone_status(customer_phone, latest_lead_status):
    if customer_phone:
        return 'has_phone', 'Đã có SĐT'
    if latest_lead_status in ('lost', 'dormant'):
        return 'cannot_get_phone', 'Không xin được'
    return 'pending_phone', 'Chưa xin được'


def _group_messages_by_session(session_ids, message_queryset=None):
    if not session_ids:
        return {}

    queryset = message_queryset or Message.objects.filter(session_id__in=session_ids).order_by('session_id', 'ts')
    grouped = {}
    for msg in queryset:
        grouped.setdefault(msg.session_id, []).append(msg)
    return grouped


def _build_statistics_filtered_conversations_queryset(
    *,
    window_start,
    window_end,
    channel='',
    mode='',
):
    conversations = Conversation.objects.all()
    messages_in_window = Message.objects.filter(
        session_id=OuterRef('session_id'),
        ts__gte=window_start,
        ts__lte=window_end,
    )

    if channel:
        conversations = conversations.filter(channel=channel)
    if mode:
        conversations = conversations.filter(mode=mode)

    conversations = conversations.annotate(
        has_messages_in_window=Exists(messages_in_window)
    ).filter(has_messages_in_window=True)

    return conversations.select_related('customer_profile').order_by('-last_message_at')


def _build_statistics_messages_queryset(*, window_start, window_end, session_ids=None):
    messages_queryset = Message.objects.filter(
        ts__gte=window_start,
        ts__lte=window_end,
    )
    if session_ids is not None:
        if isinstance(session_ids, (list, tuple, set)):
            if not session_ids:
                return Message.objects.none()
            messages_queryset = messages_queryset.filter(session_id__in=list(session_ids))
        else:
            messages_queryset = messages_queryset.filter(session_id__in=session_ids)
    return messages_queryset


def _build_statistics_daily_stats(*, window_start, window_end, conversations, messages_queryset, channel_map):
    local_tz = timezone.get_current_timezone()
    conversation_counts_by_day = {}
    if isinstance(conversations, list):
        for conv in conversations:
            created_at = getattr(conv, 'created_at', None)
            if not created_at or created_at < window_start or created_at > window_end:
                continue
            day_key = timezone.localtime(created_at, local_tz).date()
            conversation_counts_by_day[day_key] = conversation_counts_by_day.get(day_key, 0) + 1
    else:
        for row in (
            conversations.order_by().filter(created_at__gte=window_start, created_at__lte=window_end)
            .annotate(day=TruncDate('created_at', tzinfo=local_tz))
            .values('day')
            .annotate(count=Count('id'))
        ):
            day_key = row['day']
            if day_key is not None:
                conversation_counts_by_day[day_key] = row['count']

    message_counts_by_day = {}
    for row in (
        messages_queryset.order_by()
        .annotate(day=TruncDate('ts', tzinfo=local_tz))
        .values('day')
        .annotate(count=Count('id'))
    ):
        day_key = row['day']
        if day_key is not None:
            message_counts_by_day[day_key] = row['count']

    channel_counts_by_day = {}
    for row in (
        messages_queryset.order_by()
        .annotate(day=TruncDate('ts', tzinfo=local_tz))
        .values('day', 'session_id')
        .annotate(count=Count('id'))
    ):
        day_key = row['day']
        channel = channel_map.get(row['session_id'])
        if day_key is None or channel not in ('facebook', 'zalo', 'web'):
            continue
        day_channels = channel_counts_by_day.setdefault(
            day_key,
            {'facebook': 0, 'zalo': 0, 'web': 0},
        )
        day_channels[channel] += row['count']

    current_day = timezone.localtime(window_start, local_tz).date()
    end_day = timezone.localtime(window_end, local_tz).date()
    daily_stats = []

    while current_day <= end_day:
        messages_by_channel = channel_counts_by_day.get(
            current_day,
            {'facebook': 0, 'zalo': 0, 'web': 0},
        )
        message_count = message_counts_by_day.get(current_day, 0)
        total_channel_messages = sum(messages_by_channel.values())
        if total_channel_messages > 0:
            channel_percentages = {
                channel: (messages_by_channel[channel] / total_channel_messages) * 100
                for channel in ('facebook', 'zalo', 'web')
            }
        else:
            channel_percentages = {'facebook': 0, 'zalo': 0, 'web': 0}

        daily_stats.append({
            'date': current_day.strftime('%d/%m'),
            'conversations': conversation_counts_by_day.get(current_day, 0),
            'messages': message_count,
            'bar_height': max(message_count + 10, 10),
            'stacked_bar_height': max(total_channel_messages + 10, 10) if total_channel_messages > 0 else 10,
            'messages_by_channel': messages_by_channel,
            'channel_percentages': channel_percentages,
        })
        current_day += timedelta(days=1)

    return daily_stats


def _apply_has_phone_filter_to_conversations(conversations, has_phone):
    conv_list = list(conversations)
    if has_phone not in ('yes', 'no'):
        return conv_list, {}

    ambiguous_session_ids = [
        conv.session_id
        for conv in conv_list
        if not _get_statistics_structured_customer_phone(conv)
    ]
    messages_by_session = {}
    if ambiguous_session_ids:
        messages_by_session = _group_messages_by_session(ambiguous_session_ids)
    filtered = []

    for conv in conv_list:
        customer_phone = _get_statistics_customer_phone(
            conv,
            messages_by_session.get(conv.session_id, []),
        )
        if has_phone == 'yes' and customer_phone:
            filtered.append(conv)
        elif has_phone == 'no' and not customer_phone:
            filtered.append(conv)

    return filtered, messages_by_session


def export_conversations(request):
    """
    Export conversations to Excel file
    """
    # Check authentication
    if not request.user.is_authenticated:
        messages.error(request, 'Vui lòng đăng nhập để xuất dữ liệu')
        return redirect('/')
    
    if not EXCEL_AVAILABLE:
        messages.error(request, 'Không thể xuất file Excel. Vui lòng cài đặt openpyxl.')
        return redirect('statistics')
    
    # Get filter params
    channel = request.GET.get('channel', '').strip()
    mode = request.GET.get('mode', '').strip()
    filters = _parse_statistics_export_filters(request)

    # Query conversations using the same filter logic as statistics page
    conversations_queryset = _build_statistics_filtered_conversations_queryset(
        window_start=filters['window_start'],
        window_end=filters['window_end'],
        channel=channel,
        mode=mode,
    )
    conversations, _ = _apply_has_phone_filter_to_conversations(
        conversations_queryset,
        filters['has_phone'],
    )
    
    # Create Excel workbook
    wb = openpyxl.Workbook()
    
    # Sheet 1: Conversations
    ws1 = wb.active
    ws1.title = 'Hội thoại'
    
    # Header style
    header_fill = PatternFill(start_color='4F46E5', end_color='4F46E5', fill_type='solid')
    header_font = Font(color='FFFFFF', bold=True, size=12)
    header_alignment = Alignment(horizontal='center', vertical='center')
    
    # Headers
    headers = ['STT', 'Mã phiên', 'Kênh', 'Chế độ', 'Người xử lý', 'Tin nhắn cuối', 'Ngày tạo']
    for col, header in enumerate(headers, 1):
        cell = ws1.cell(row=1, column=col, value=header)
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = header_alignment
    
    # Data
    for row, conv in enumerate(conversations, 2):
        ws1.cell(row=row, column=1, value=row - 1)
        ws1.cell(row=row, column=2, value=conv.session_id)
        ws1.cell(row=row, column=3, value=conv.get_channel_display())
        ws1.cell(row=row, column=4, value=conv.get_mode_display())
        ws1.cell(row=row, column=5, value=conv.assignee or '-')
        ws1.cell(row=row, column=6, value=conv.last_message_at.strftime('%d/%m/%Y %H:%M') if conv.last_message_at else '-')
        ws1.cell(row=row, column=7, value=conv.created_at.strftime('%d/%m/%Y %H:%M'))
    
    # Adjust column widths
    ws1.column_dimensions['A'].width = 8
    ws1.column_dimensions['B'].width = 30
    ws1.column_dimensions['C'].width = 12
    ws1.column_dimensions['D'].width = 12
    ws1.column_dimensions['E'].width = 20
    ws1.column_dimensions['F'].width = 18
    ws1.column_dimensions['G'].width = 18
    
    # Sheet 2: Messages Summary
    ws2 = wb.create_sheet('Chi tiết tin nhắn')
    
    # Headers
    msg_headers = ['STT', 'Mã phiên', 'Hướng', 'Loại', 'Nội dung', 'Thời gian']
    for col, header in enumerate(msg_headers, 1):
        cell = ws2.cell(row=1, column=col, value=header)
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = header_alignment
    
    # Get messages for filtered conversations
    session_ids = [conv.session_id for conv in conversations[:100]]  # Limit to 100 conversations
    messages = _build_statistics_messages_queryset(
        window_start=filters['window_start'],
        window_end=filters['window_end'],
        session_ids=session_ids,
    ).order_by('session_id', 'ts')
    
    for row, msg in enumerate(messages, 2):
        ws2.cell(row=row, column=1, value=row - 1)
        ws2.cell(row=row, column=2, value=msg.session_id)
        direction_map = {'in': 'Đến', 'out': 'Đi', 'agent': 'Nhân viên'}
        ws2.cell(row=row, column=3, value=direction_map.get(msg.direction, msg.direction))
        ws2.cell(row=row, column=4, value=msg.type)
        ws2.cell(row=row, column=5, value=msg.text or '-')
        ws2.cell(row=row, column=6, value=msg.ts.strftime('%d/%m/%Y %H:%M:%S'))
    
    # Adjust column widths
    ws2.column_dimensions['A'].width = 8
    ws2.column_dimensions['B'].width = 30
    ws2.column_dimensions['C'].width = 12
    ws2.column_dimensions['D'].width = 12
    ws2.column_dimensions['E'].width = 50
    ws2.column_dimensions['F'].width = 20
    
    # Create HTTP response
    response = HttpResponse(
        content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
    )
    filename = f'chatdash_export_{timezone.now().strftime("%Y%m%d_%H%M%S")}.xlsx'
    response['Content-Disposition'] = f'attachment; filename={filename}'
    
    wb.save(response)
    return response


def export_conversations_by_session(request):
    """
    Export conversations to Excel file theo session (theo nguyÃªn Ä‘oáº¡n chat)
    Format: UID, NgÃ y thÃ¡ng, TÃªn KH, Sá»‘ Ä‘iá»‡n thoáº¡i KH, Nhu cáº§u KH, Cá»­a hÃ ng Ä‘áº·t lá»‹ch, Ghi chÃº/Label, Link Ä‘oáº¡n chat
    """
    # Check authentication
    if not request.user.is_authenticated:
        messages.error(request, 'Vui lòng đăng nhập để xuất dữ liệu')
        return redirect('/')
    
    if not EXCEL_AVAILABLE:
        messages.error(request, 'Không thể xuất file Excel. Vui lòng cài đặt openpyxl.')
        return redirect('statistics')
    
    # Get filter params
    channel = request.GET.get('channel', '').strip()
    mode = request.GET.get('mode', '').strip()
    filters = _parse_statistics_export_filters(request)

    # Query conversations using the same filter logic as statistics page
    conversations_queryset = _build_statistics_filtered_conversations_queryset(
        window_start=filters['window_start'],
        window_end=filters['window_end'],
        channel=channel,
        mode=mode,
    )
    conversations, preloaded_messages_by_session = _apply_has_phone_filter_to_conversations(
        conversations_queryset,
        filters['has_phone'],
    )
    
    # Get base URL for chat links
    # Æ¯u tiÃªn láº¥y tá»« request Ä‘á»ƒ cÃ³ domain chÃ­nh xÃ¡c
    base_url = request.build_absolute_uri('/').rstrip('/')
    
    # Náº¿u request khÃ´ng cÃ³ domain Ä‘áº§y Ä‘á»§, thá»­ láº¥y tá»« Site
    if '127.0.0.1' in base_url or 'localhost' in base_url:
        try:
            from django.contrib.sites.models import Site
            current_site = Site.objects.get_current()
            if current_site.domain:
                base_url = f"https://{current_site.domain}"
        except:
            pass
    
    # Create Excel workbook
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = 'Hội thoại theo session'
    
    # Header style
    header_fill = PatternFill(start_color='4F46E5', end_color='4F46E5', fill_type='solid')
    header_font = Font(color='FFFFFF', bold=True, size=12)
    header_alignment = Alignment(horizontal='center', vertical='center')
    
    # Headers theo máº«u
    headers = ['UID', 'Ngày tháng', 'Tên KH', 'Số điện thoại KH', 'Nhu cầu KH', 'Cửa hàng đặt lịch', 'Ghi chú', 'Link đoạn chat']
    for col, header in enumerate(headers, 1):
        cell = ws.cell(row=1, column=col, value=header)
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = header_alignment
    
    # Láº¥y táº¥t cáº£ messages cho cÃ¡c conversations (Ä‘á»ƒ trÃ­ch xuáº¥t nhu cáº§u)
    session_ids = [conv.session_id for conv in conversations]
    messages_by_session = dict(preloaded_messages_by_session)
    missing_session_ids = [session_id for session_id in session_ids if session_id not in messages_by_session]
    if missing_session_ids:
        all_messages = Message.objects.filter(session_id__in=missing_session_ids).order_by('session_id', 'ts')
        messages_by_session.update(_group_messages_by_session(missing_session_ids, all_messages))
    
    # Data rows
    for row, conv in enumerate(conversations, 2):
        # UID (user_id)
        ws.cell(row=row, column=1, value=conv.user_id)
        
        # NgÃ y thÃ¡ng (ngÃ y táº¡o hoáº·c ngÃ y tin nháº¯n cuá»‘i)
        date_value = conv.created_at if conv.created_at else conv.last_message_at
        ws.cell(row=row, column=2, value=date_value.strftime('%Y-%m-%d') if date_value else '')
        
        metadata = conv.metadata or {}
        session_messages = messages_by_session.get(conv.session_id, [])
        customer_name = _get_conversation_customer_name(conv, session_messages) or 'Khách'
        ws.cell(row=row, column=3, value=customer_name)
        
        customer_phone = _get_conversation_customer_phone(conv, session_messages)
        ws.cell(row=row, column=4, value=customer_phone if customer_phone else '')
        
        # Nhu cáº§u KH (trÃ­ch xuáº¥t tá»« tin nháº¯n)
        customer_needs = _extract_customer_needs(session_messages)
        ws.cell(row=row, column=5, value=customer_needs)
        
        # Cá»­a hÃ ng Ä‘áº·t lá»‹ch (tá»« metadata hoáº·c tin nháº¯n)
        store_location = _extract_store_location(session_messages, metadata)
        ws.cell(row=row, column=6, value=store_location)
        
        # Ghi chÃº/Label (tá»« tags hoáº·c metadata)
        labels = conv.tags or []
        if isinstance(labels, list):
            label_text = ', '.join([str(l) for l in labels if l])
        else:
            label_text = str(labels) if labels else ''
        # CÅ©ng kiá»ƒm tra metadata cho label
        if not label_text and metadata:
            label_text = metadata.get('label', '') or metadata.get('labels', '')
        ws.cell(row=row, column=7, value=label_text)
        
        # Link Ä‘oáº¡n chat
        # Format Ä‘Ãºng: {base_url}/c/{session_id}
        # VÃ­ dá»¥: https://chat.mobilecity.vn/c/zalo:4356876101867821613
        chat_link = f"{base_url}/c/{conv.session_id}"
        cell = ws.cell(row=row, column=8, value=chat_link)
        cell.hyperlink = chat_link
        cell.style = "Hyperlink"
    
    # Adjust column widths
    ws.column_dimensions['A'].width = 20  # UID
    ws.column_dimensions['B'].width = 12  # NgÃ y thÃ¡ng
    ws.column_dimensions['C'].width = 25  # TÃªn KH
    ws.column_dimensions['D'].width = 18  # Sá»‘ Ä‘iá»‡n thoáº¡i KH
    ws.column_dimensions['E'].width = 50  # Nhu cáº§u KH
    ws.column_dimensions['F'].width = 25  # Cá»­a hÃ ng Ä‘áº·t lá»‹ch
    ws.column_dimensions['G'].width = 20  # Ghi chÃº
    ws.column_dimensions['H'].width = 60  # Link Ä‘oáº¡n chat
    
    # Create HTTP response
    response = HttpResponse(
        content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
    )
    filename = f'chatdash_export_session_{timezone.now().strftime("%Y%m%d_%H%M%S")}.xlsx'
    response['Content-Disposition'] = f'attachment; filename={filename}'
    
    wb.save(response)
    return response


def chat_test_demo(request):
    """
    Chat test demo page
    """
    return render(request, 'core/chat-test-demo.html')

def test_api_simple(request):
    """
    Test API simple page
    """
    return render(request, 'core/test-api-simple.html')

def chat_test_demo_product(request):
    """
    Chat test demo product page
    """
    return render(request, 'core/chat-test-demo-product.html')

def dashboard_test_standalone(request):
    """
    Dashboard test standalone page
    """
    return render(request, 'core/dashboard-test-standalone.html')

def chat_test_demo_sse(request):
    """
    Chat test demo with SSE (Server-Sent Events) real-time
    """
    return render(request, 'core/chat-test-demo-sse.html')

def websocket_demo(request):
    """
    WebSocket demo page for testing real-time communication
    """
    return render(request, 'core/websocket-demo.html')


@require_bearer_token
@require_http_methods(["GET"])
def api_messages_sse(request):
    """
    Server-Sent Events (SSE) endpoint for real-time message streaming

    GET /api_dashboard/messages/sse/?session_id=web:user123&since=2025-10-25T10:00:00Z

    Returns: Stream of messages as SSE events

    Usage (Frontend):
        const eventSource = new EventSource('/api_dashboard/messages/sse/?session_id=web:user123');
        eventSource.onmessage = (event) => {
            const message = JSON.parse(event.data);
            console.log('New message:', message);
        };
    """
    session_id = request.GET.get('session_id')
    since = request.GET.get('since')

    if not session_id:
        return JsonResponse({'ok': False, 'error': 'Missing session_id'}, status=400)

    # Parse since timestamp
    if since:
        try:
            since_dt = timezone.datetime.fromisoformat(since.replace('Z', '+00:00'))
        except (ValueError, AttributeError):
            since_dt = timezone.now() - timedelta(hours=1)
    else:
        since_dt = timezone.now() - timedelta(hours=1)

    def event_stream():
        """Generator that yields SSE events"""
        last_check = since_dt
        consecutive_empty = 0
        max_consecutive_empty = 120  # Stop after 2 minutes of no messages

        while consecutive_empty < max_consecutive_empty:
            try:
                # Query for new messages
                messages_qs = exclude_hidden_duplicate_messages(Message.objects.filter(
                    session_id=session_id,
                    ts__gt=last_check
                )).order_by('ts')

                if messages_qs.exists():
                    consecutive_empty = 0
                    for msg in messages_qs:
                        # Format message as SSE event
                        message_data = {
                            'id': str(msg.id),
                            'session_id': msg.session_id,
                            'direction': msg.direction,
                            'type': msg.type,
                            'text': msg.text,
                            'attachments': msg.attachments,
                            'ts': msg.ts.isoformat(),
                            'created_at': msg.created_at.isoformat(),
                        }

                        # Send as SSE event
                        yield f"data: {json.dumps(message_data)}\n\n"
                        last_check = msg.ts
                else:
                    consecutive_empty += 1

                # Sleep before next check (1 second)
                time.sleep(1)

            except Exception as e:
                print(f"SSE error: {e}")
                yield f"data: {json.dumps({'error': str(e)})}\n\n"
                break

    # Return streaming response with SSE headers
    response = StreamingHttpResponse(
        event_stream(),
        content_type='text/event-stream'
    )
    response['Cache-Control'] = 'no-cache'
    response['X-Accel-Buffering'] = 'no'
    return response


@require_bearer_token
@require_http_methods(["GET"])
def api_token_status(request):
    """
    Get token status for all Zalo OAs and Facebook Pages
    
    GET /api_dashboard/token-status/
    
    Response:
    {
        "ok": true,
        "zalo_oas": [...],
        "facebook_pages": [...],
        "summary": {
            "total": 5,
            "active": 3,
            "expiring_soon": 1,
            "expired": 1
        }
    }
    """
    from core.zalo_models import ZaloOfficialAccount
    from core.facebook_models import FacebookPage
    from datetime import timedelta
    
    now = timezone.now()
    warning_threshold = now + timedelta(days=7)
    
    # Get Zalo OAs
    zalo_oas = []
    for oa in ZaloOfficialAccount.objects.filter(is_active=True):
        days_left = (oa.token_expires_at - now).days if oa.token_expires_at else 0
        
        # Determine status
        if not oa.token_expires_at:
            status = 'unknown'
        elif oa.token_expires_at <= now:
            status = 'expired'
        elif oa.token_expires_at <= warning_threshold:
            status = 'expiring_soon'
        else:
            status = 'active'
        
        zalo_oas.append({
            'oa_id': oa.oa_id,
            'oa_name': oa.oa_name,
            'status': status,
            'token_expires_at': to_iso(oa.token_expires_at),
            'days_left': days_left,
            'has_refresh_token': bool(oa.refresh_token),
            'can_auto_refresh': bool(oa.refresh_token) and status != 'expired'
        })
    
    # Get Facebook Pages
    facebook_pages = []
    for page in FacebookPage.objects.filter(is_active=True):
        days_left = (page.token_expires_at - now).days if page.token_expires_at else 0
        
        # Determine status
        if not page.token_expires_at:
            status = 'unknown'
        elif page.token_expires_at <= now:
            status = 'expired'
        elif page.token_expires_at <= warning_threshold:
            status = 'expiring_soon'
        else:
            status = 'active'
        
        facebook_pages.append({
            'page_id': page.page_id,
            'page_name': page.page_name,
            'status': status,
            'token_expires_at': to_iso(page.token_expires_at),
            'days_left': days_left,
            'has_user_token': bool(page.user_access_token),
            'can_auto_refresh': bool(page.user_access_token) and status != 'expired'
        })
    
    # Summary
    all_items = zalo_oas + facebook_pages
    summary = {
        'total': len(all_items),
        'active': len([x for x in all_items if x['status'] == 'active']),
        'expiring_soon': len([x for x in all_items if x['status'] == 'expiring_soon']),
        'expired': len([x for x in all_items if x['status'] == 'expired']),
        'unknown': len([x for x in all_items if x['status'] == 'unknown']),
        'need_action': len([x for x in all_items if x['status'] in ['expired', 'expiring_soon']]),
    }
    
    return JsonResponse({
        'ok': True,
        'zalo_oas': zalo_oas,
        'facebook_pages': facebook_pages,
        'summary': summary,
        'checked_at': now.isoformat()
    })


# ========== LABELS API ==========

@login_required
@require_http_methods(["GET"])
def api_labels_list(request):
    """
    Get all available labels
    
    GET /api_dashboard/labels/
    
    Response:
    {
        "ok": true,
        "labels": [
            {
                "id": 1,
                "name": "Mua hÃ ng",
                "description": "KhÃ¡ch hÃ ng muá»‘n mua sáº£n pháº©m",
                "keywords": ["mua", "muá»‘n mua"],
                "priority": 10
            }
        ]
    }
    """
    labels = Label.objects.filter(is_active=True).order_by('-priority', 'name')
    
    labels_data = []
    for label in labels:
        labels_data.append({
            'id': label.id,
            'name': label.name,
            'description': label.description,
            'keywords': label.keywords,
            'priority': label.priority
        })
    
    return JsonResponse({
        'ok': True,
        'labels': labels_data
    })


@login_required
@require_http_methods(["GET", "POST"])
def api_conversation_labels(request):
    """
    Get or update labels for a conversation
    
    GET /api_dashboard/conversation/labels/?session_id=web:user123
    Response: {"ok": true, "session_id": "web:user123", "labels": ["Mua hÃ ng", "TÆ° váº¥n"]}
    
    POST /api_dashboard/conversation/labels/
    Body: {"session_id": "web:user123", "labels": ["Mua hÃ ng", "TÆ° váº¥n"]}
    Response: {"ok": true, "session_id": "web:user123", "labels": ["Mua hÃ ng", "TÆ° váº¥n"]}
    """
    if request.method == 'GET':
        session_id = request.GET.get('session_id')
        if not session_id:
            return JsonResponse({'ok': False, 'error': 'Missing session_id'}, status=400)
        
        try:
            conversation = Conversation.objects.get(session_id=session_id)
            return JsonResponse({
                'ok': True,
                'session_id': session_id,
                'labels': conversation.tags or []
            })
        except Conversation.DoesNotExist:
            return JsonResponse({'ok': False, 'error': 'Conversation not found'}, status=404)
    
    elif request.method == 'POST':
        try:
            data = json.loads(request.body)
        except json.JSONDecodeError:
            return JsonResponse({'ok': False, 'error': 'Invalid JSON'}, status=400)
        
        session_id = data.get('session_id')
        labels = data.get('labels', [])
        
        if not session_id:
            return JsonResponse({'ok': False, 'error': 'Missing session_id'}, status=400)
        
        if not isinstance(labels, list):
            return JsonResponse({'ok': False, 'error': 'labels must be an array'}, status=400)
        
        try:
            conversation = Conversation.objects.get(session_id=session_id)
            conversation.tags = labels
            conversation.save(update_fields=['tags'])
            
            # Broadcast update to WebSocket clients
            conversation_data = {
                'session_id': conversation.session_id,
                'labels': conversation.tags,
                'last_message_at': conversation.last_message_at.isoformat(),
                'mode': conversation.mode
            }
            sync_broadcast_conversation_update_to_dashboard(conversation_data)
            
            return JsonResponse({
                'ok': True,
                'session_id': session_id,
                'labels': conversation.tags
            })
        except Conversation.DoesNotExist:
            return JsonResponse({'ok': False, 'error': 'Conversation not found'}, status=404)


@login_required
@require_http_methods(["POST"])
def api_conversation_label_add(request):
    """
    Add a label to a conversation
    
    POST /api_dashboard/conversation/label/add/
    Body: {"session_id": "web:user123", "label": "Mua hÃ ng"}
    Response: {"ok": true, "session_id": "web:user123", "labels": ["Mua hÃ ng", "TÆ° váº¥n"]}
    """
    try:
        data = json.loads(request.body)
    except json.JSONDecodeError:
        return JsonResponse({'ok': False, 'error': 'Invalid JSON'}, status=400)
    
    session_id = data.get('session_id')
    label = data.get('label')
    
    if not session_id or not label:
        return JsonResponse({'ok': False, 'error': 'Missing session_id or label'}, status=400)
    
    try:
        conversation = Conversation.objects.get(session_id=session_id)
        
        # Initialize tags if None
        if conversation.tags is None:
            conversation.tags = []
        
        # Add label if not already present
        if label not in conversation.tags:
            conversation.tags.append(label)
            conversation.save(update_fields=['tags'])
            
            # Broadcast update
            conversation_data = {
                'session_id': conversation.session_id,
                'labels': conversation.tags,
                'last_message_at': conversation.last_message_at.isoformat(),
                'mode': conversation.mode
            }
            sync_broadcast_conversation_update_to_dashboard(conversation_data)
        
        return JsonResponse({
            'ok': True,
            'session_id': session_id,
            'labels': conversation.tags
        })
    except Conversation.DoesNotExist:
        return JsonResponse({'ok': False, 'error': 'Conversation not found'}, status=404)


@login_required
@require_http_methods(["POST"])
def api_conversation_label_remove(request):
    """
    Remove a label from a conversation
    
    POST /api_dashboard/conversation/label/remove/
    Body: {"session_id": "web:user123", "label": "Mua hÃ ng"}
    Response: {"ok": true, "session_id": "web:user123", "labels": ["TÆ° váº¥n"]}
    """
    try:
        data = json.loads(request.body)
    except json.JSONDecodeError:
        return JsonResponse({'ok': False, 'error': 'Invalid JSON'}, status=400)
    
    session_id = data.get('session_id')
    label = data.get('label')
    
    if not session_id or not label:
        return JsonResponse({'ok': False, 'error': 'Missing session_id or label'}, status=400)
    
    try:
        conversation = Conversation.objects.get(session_id=session_id)
        
        # Remove label if present
        if conversation.tags and label in conversation.tags:
            conversation.tags.remove(label)
            conversation.save(update_fields=['tags'])
            
            # Broadcast update
            conversation_data = {
                'session_id': conversation.session_id,
                'labels': conversation.tags,
                'last_message_at': conversation.last_message_at.isoformat(),
                'mode': conversation.mode
            }
            sync_broadcast_conversation_update_to_dashboard(conversation_data)
        
        return JsonResponse({
            'ok': True,
            'session_id': session_id,
            'labels': conversation.tags or []
        })
    except Conversation.DoesNotExist:
        return JsonResponse({'ok': False, 'error': 'Conversation not found'}, status=404)


# ========== BOT SETTINGS ==========

@login_required
def bot_settings(request):
    """
    Bot settings page - cho phÃ©p cáº¥u hÃ¬nh prompt vÃ  upload documents
    """
    # Get or create default bot config
    bot_config, created = BotConfig.objects.get_or_create(
        name='Default Bot',
        channel='web',
        defaults={'prompt': '', 'is_active': True}
    )
    
    # Get all documents
    documents = BotDocument.objects.filter(bot_config=bot_config).order_by('-created_at')
    
    context = {
        'bot_config': bot_config,
        'documents': documents,
    }
    
    return render(request, 'core/bot_settings.html', context)


@require_http_methods(["POST"])
@login_required
@csrf_protect
def api_bot_save_prompt(request):
    """
    API endpoint Ä‘á»ƒ lÆ°u prompt
    """
    try:
        data = json.loads(request.body)
        prompt = data.get('prompt', '')
        bot_id = data.get('bot_id')
        name = data.get('name', 'Default Bot')
        channel = data.get('channel', 'web')
        
        if bot_id:
            bot_config = BotConfig.objects.get(id=bot_id)
            bot_config.prompt = prompt
            if name:
                bot_config.name = name
            if channel:
                bot_config.channel = channel
            bot_config.save()
        else:
            # Create new or update existing
            bot_config, created = BotConfig.objects.get_or_create(
                name=name,
                channel=channel,
                defaults={'prompt': prompt, 'is_active': True}
            )
            if not created:
                bot_config.prompt = prompt
                bot_config.save()
        
        return JsonResponse({
            'ok': True,
            'bot_id': str(bot_config.id),
            'message': 'ÄÃ£ lÆ°u prompt thÃ nh cÃ´ng'
        })
    except Exception as e:
        return JsonResponse({'ok': False, 'error': str(e)}, status=400)


@require_http_methods(["POST"])
@login_required
@csrf_protect
def api_bot_upload_document(request):
    """
    API endpoint Ä‘á»ƒ upload document/file
    """
    try:
        bot_id = request.POST.get('bot_id')
        name = request.POST.get('name', '')
        description = request.POST.get('description', '')
        file_link = request.POST.get('file_link', '')
        doc_type = request.POST.get('type', 'file')
        
        if not bot_id:
            return JsonResponse({'ok': False, 'error': 'Missing bot_id'}, status=400)
        
        bot_config = BotConfig.objects.get(id=bot_id)
        
        # Check if file is uploaded or link is provided
        uploaded_file = request.FILES.get('file')
        
        if not uploaded_file and not file_link:
            return JsonResponse({'ok': False, 'error': 'Cáº§n upload file hoáº·c cung cáº¥p link'}, status=400)
        
        # Determine document type
        if file_link:
            if 'docs.google.com/spreadsheets' in file_link:
                doc_type = 'google_sheet'
            elif 'docs.google.com/document' in file_link:
                doc_type = 'google_doc'
        elif uploaded_file:
            # Check file type
            file_ext = uploaded_file.name.split('.')[-1].lower()
            if file_ext in ['jpg', 'jpeg', 'png', 'gif', 'webp']:
                doc_type = 'image'
            else:
                doc_type = 'file'
        
        # Create document
        document = BotDocument.objects.create(
            bot_config=bot_config,
            name=name or uploaded_file.name if uploaded_file else 'Document',
            file=uploaded_file,
            file_link=file_link,
            type=doc_type,
            description=description,
            is_active=True
        )
        
        return JsonResponse({
            'ok': True,
            'document': {
                'id': str(document.id),
                'name': document.name,
                'type': document.type,
                'file_url': document.get_file_url(),
                'created_at': document.created_at.isoformat(),
            },
            'message': 'ÄÃ£ thÃªm document thÃ nh cÃ´ng'
        })
    except BotConfig.DoesNotExist:
        return JsonResponse({'ok': False, 'error': 'Bot config not found'}, status=404)
    except Exception as e:
        return JsonResponse({'ok': False, 'error': str(e)}, status=400)


@require_http_methods(["DELETE"])
@login_required
@csrf_protect
def api_bot_delete_document(request, document_id):
    """
    API endpoint Ä‘á»ƒ xÃ³a document
    """
    try:
        document = BotDocument.objects.get(id=document_id)
        document.delete()
        return JsonResponse({'ok': True, 'message': 'ÄÃ£ xÃ³a document thÃ nh cÃ´ng'})
    except BotDocument.DoesNotExist:
        return JsonResponse({'ok': False, 'error': 'Document not found'}, status=404)
    except Exception as e:
        return JsonResponse({'ok': False, 'error': str(e)}, status=400)


@csrf_exempt
@require_http_methods(["POST"])
def flowise_webhook(request):
    """
    Webhook endpoint Ä‘á»ƒ nháº­n dá»¯ liá»‡u tá»« Flowise
    
    POST /flowise/webhook/
    
    Request body tá»« Flowise (format má»›i):
    {
        "chat_id": "df4c07b9-a8af-4038-80d7-905aaf099a1c",
        "ten_khach_hang": "Nguyá»…n VÄƒn A",
        "so_dien_thoai": "0912345678",
        "nhu_cau_khach_hang": "mua_hang",
        "cua_hang": "Cáº§u Giáº¥y"
    }
    
    Hoáº·c format cÅ© (váº«n há»— trá»£):
    {
        "chat_id": "facebook:1234567890",
        "ho_ten": "Nguyá»…n VÄƒn A",
        "sdt": "0912345678",
        "intent_khang_hang": "mua_hang"
    }
    
    LÆ°u Ã½: Nhu cáº§u khÃ¡ch hÃ ng Ä‘Æ°á»£c lÆ°u thÃ nh list trong metadata['nhu_cau_khach_hang_list'].
    Khi cÃ³ nhu cáº§u má»›i, sáº½ Ä‘Æ°á»£c thÃªm vÃ o list (khÃ´ng ghi Ä‘Ã¨, trÃ¡nh duplicate).
    
    Response:
    {
        "ok": true,
        "message": "ÄÃ£ cáº­p nháº­t thÃ´ng tin khÃ¡ch hÃ ng thÃ nh cÃ´ng",
        "conversation_created": true/false,
        "updated_data": {
            "ten_khach_hang": "...",
            "so_dien_thoai": "...",
            "nhu_cau_khach_hang": "mua_hang",  // Nhu cáº§u má»›i nháº¥t
            "nhu_cau_khach_hang_list": ["mua_hang", "sua_chua"],  // Danh sÃ¡ch Ä‘áº§y Ä‘á»§
            "cua_hang": "..."
        }
    }
    """
    try:
        # Parse JSON body
        try:
            data = json.loads(request.body.decode('utf-8'))
            print('ðŸ“¥ Flowise webhook data:', data)
        except json.JSONDecodeError as e:
            return JsonResponse({
                'ok': False,
                'error': 'Invalid JSON format'
            }, status=400)
        
        # Láº¥y cÃ¡c trÆ°á»ng dá»¯ liá»‡u (há»— trá»£ cáº£ format má»›i vÃ  cÅ©)
        def _clean_value(value):
            if value is None:
                return ''
            text = str(value).strip()
            if not text:
                return ''
            lowered = text.lower()
            if lowered in ('null', 'none', 'undefined', 'n/a', 'na'):
                return ''
            if text in ('ChÆ°a cung cáº¥p', 'ChÆ°a xÃ¡c Ä‘á»‹nh'):
                return ''
            return text

        def _normalize_products_list(items):
            if not items:
                return []
            normalized = []
            for item in items:
                if item is None:
                    continue
                if isinstance(item, str):
                    parts = [part.strip() for part in re.split(r"[;,]", item) if part.strip()]
                    if parts:
                        normalized.extend(parts)
                        continue
                text = str(item).strip()
                if text:
                    normalized.append(text)
            deduped = []
            seen = set()
            for item in normalized:
                if item in seen:
                    continue
                seen.add(item)
                deduped.append(item)
            return deduped

        def _append_intent_event_history(metadata_obj, intent_payload, stop_bot_value):
            if not isinstance(intent_payload, dict):
                return metadata_obj, 0

            history = metadata_obj.get('intent_event_history', [])
            if not isinstance(history, list):
                history = [history] if history else []

            try:
                # Keep JSON-safe snapshot and avoid mutating original payload.
                intent_snapshot = json.loads(json.dumps(intent_payload, ensure_ascii=False))
            except Exception:
                intent_snapshot = dict(intent_payload)

            history_item = {
                'recorded_at': timezone.now().isoformat(),
                'event_type': intent_payload.get('event_type'),
                'stop_bot': stop_bot_value if isinstance(stop_bot_value, bool) else None,
                'event': intent_snapshot,
            }
            history.append(history_item)
            metadata_obj['intent_event_history'] = history
            return metadata_obj, len(history)

        chat_id = _clean_value(data.get('chat_id'))
        
        # Format má»›i
        ten_khach_hang = _clean_value(data.get('ten_khach_hang'))
        so_dien_thoai = _clean_value(data.get('so_dien_thoai'))
        nhu_cau_khach_hang = _clean_value(data.get('nhu_cau_khach_hang'))
        cua_hang = _clean_value(data.get('cua_hang'))
        dia_chi = (
            _clean_value(data.get('dia_chi'))
            or _clean_value(data.get('dia_chi_khach_hang'))
            or _clean_value(data.get('customer_address'))
            or _clean_value(data.get('address'))
        )

        # === 5 FIELD MỚI TỪ FLOWISE ===
        san_pham_quan_tam_raw = data.get('san_pham_quan_tam') or []
        if isinstance(san_pham_quan_tam_raw, str):
            san_pham_quan_tam_raw = [san_pham_quan_tam_raw]
        san_pham_quan_tam = _normalize_products_list(san_pham_quan_tam_raw)
        cau_hinh_mong_muon = _clean_value(data.get('cau_hinh_mong_muon'))
        ngan_sach = _clean_value(data.get('ngan_sach'))
        ngan_sach_min_raw = data.get('ngan_sach_min')
        ngan_sach_max_raw = data.get('ngan_sach_max')

        def _parse_budget(val):
            if val is None:
                return None
            if isinstance(val, (int, float)):
                return int(val)
            text = str(val).strip().replace(',', '').replace('.', '')
            budget_match = re.match(r'^(\d+)\s*(tr|trieu|triệu)?$', text, re.IGNORECASE)
            if budget_match:
                num = int(budget_match.group(1))
                if budget_match.group(2):
                    return num * 1_000_000
                return num
            return None

        ngan_sach_min = _parse_budget(ngan_sach_min_raw)
        ngan_sach_max = _parse_budget(ngan_sach_max_raw)
        if ngan_sach and not ngan_sach_max:
            parsed_budget = _parse_budget(ngan_sach)
            if parsed_budget:
                ngan_sach_max = parsed_budget

        customer_name_payload = _clean_value(data.get('customer_name'))
        user_name_payload = _clean_value(data.get('user_name'))
        intent_event = data.get('intent_event')
        if intent_event is not None and not isinstance(intent_event, dict):
            intent_event = None
        flowise_intent = _clean_value(data.get('intent'))
        flowise_intent_detail_user = _clean_value(data.get('intent_detail_user'))
        flowise_intent_detail_bot = _clean_value(data.get('intent_detail_bot'))
        flowise_intent_detail = _clean_value(data.get('intent_detail')) or flowise_intent_detail_user
        flowise_intent_detail_key = flowise_intent_detail.lower()
        fallback_intent_event_map = {
            'payment': 'PAYMENT_INTENT',
            'repair': 'REPAIR_INTENT',
        }
        fallback_event_type = fallback_intent_event_map.get(flowise_intent_detail_key)
        if not intent_event and fallback_event_type:
            # Fallback for payloads that only send intent/intent_detail without intent_event.
            intent_event = {
                'event_type': fallback_event_type,
                'event_text': flowise_intent_detail,
                'entities': {},
                'confidence': 0.8,
                'source': 'flowise_webhook_fallback',
                'intent': flowise_intent,
                'intent_detail': flowise_intent_detail,
            }
        products_in_event = []
        if isinstance(intent_event, dict):
            entities = intent_event.get('entities')
            if isinstance(entities, dict):
                products_in_event = entities.get('products') or []
        if isinstance(products_in_event, str):
            products_in_event = [products_in_event]
        elif not isinstance(products_in_event, list):
            products_in_event = []
        products_in_event = [product for product in products_in_event if product]
        # Merge san_pham_quan_tam vào products_in_event
        for sp in san_pham_quan_tam:
            if sp and sp not in products_in_event:
                products_in_event.append(sp)
        products_in_event = _normalize_products_list(products_in_event)

        stop_bot_raw = data.get('stop_bot')
        stop_bot_parsed = _parse_flowise_stop_bot_flag(stop_bot_raw)
        intent_type = intent_event.get('event_type') if isinstance(intent_event, dict) else None
        parsed_intent = intent_type or flowise_intent_detail or flowise_intent
        print(
            f"ðŸ§  Flowise webhook intent parsed: chat_id={chat_id or 'N/A'}, "
            f"intent={parsed_intent or 'N/A'}, stop_bot={stop_bot_parsed if stop_bot_parsed is not None else stop_bot_raw}"
        )
        if stop_bot_parsed is True and parsed_intent:
            print(
                f"ðŸ§­ Template mode ON: chat_id={chat_id}, intent={parsed_intent}, stop_bot=True"
            )
        
        # Format cÅ© (fallback)
        ho_ten = _clean_value(data.get('ho_ten')) or ten_khach_hang or customer_name_payload
        sdt = _clean_value(data.get('sdt')) or so_dien_thoai
        intent_khang_hang = _clean_value(data.get('intent_khang_hang')) or nhu_cau_khach_hang
        
        # Validate chat_id (báº¯t buá»™c)
        if not chat_id:
            return JsonResponse({
                'ok': False,
                'error': 'Missing required field: chat_id'
            }, status=400)
        
        # TÃ¬m Conversation theo chat_id
        # chat_id cÃ³ thá»ƒ lÃ : session_id, user_id, hoáº·c chat_id trong metadata
        conversation = None
        conversation_created = False
        
        # 1. Thá»­ tÃ¬m theo session_id trÆ°á»›c
        try:
            conversation = Conversation.objects.get(session_id=chat_id)
        except Conversation.DoesNotExist:
            pass
        
        # 2. Náº¿u khÃ´ng tÃ¬m tháº¥y, thá»­ tÃ¬m theo user_id trong cÃ¡c channel
        if not conversation:
            for channel in ['facebook', 'zalo', 'web']:
                try:
                    conversation = Conversation.objects.get(
                        channel=channel,
                        user_id=chat_id
                    )
                    break
                except Conversation.DoesNotExist:
                    continue
        
        # 3. Náº¿u váº«n khÃ´ng tÃ¬m tháº¥y, thá»­ tÃ¬m trong metadata (chat_id tá»« Flowise)
        if not conversation:
            conversations = Conversation.objects.filter(
                metadata__chat_id=chat_id
            )
            if conversations.exists():
                conversation = conversations.first()
        
        # 4. Náº¿u váº«n khÃ´ng tÃ¬m tháº¥y, Táº O Má»šI conversation
        if not conversation:
            # Detect channel tá»« chat_id format
            channel = 'web'  # Máº·c Ä‘á»‹nh
            user_id = chat_id
            
            # Náº¿u chat_id cÃ³ format "channel:user_id", extract channel
            if ':' in chat_id:
                parts = chat_id.split(':', 1)
                if parts[0] in ['facebook', 'zalo', 'web']:
                    channel = parts[0]
                    user_id = parts[1] if len(parts) > 1 else chat_id
            
            # Táº¡o conversation má»›i
            conversation = Conversation.objects.create(
                session_id=chat_id,
                channel=channel,
                user_id=user_id,
                mode='bot'
            )
            conversation_created = True
            print(f"âœ… ÄÃ£ táº¡o conversation má»›i: {conversation.session_id} (channel: {channel})")
        
        # Cáº­p nháº­t metadata cá»§a Conversation
        metadata = conversation.metadata or {}
        
        # Cáº­p nháº­t thÃ´ng tin khÃ¡ch hÃ ng (há»— trá»£ cáº£ format má»›i vÃ  cÅ©)
        # TÃªn khÃ¡ch hÃ ng
        incoming_name = ho_ten
        if incoming_name:
            metadata['ho_ten'] = incoming_name
            metadata['customer_name'] = incoming_name
            metadata['ten_khach_hang'] = incoming_name  # Format má»›i
        
        # Sá»‘ Ä‘iá»‡n thoáº¡i
        if sdt:
            metadata['sdt'] = sdt
            metadata['phone'] = sdt
            metadata['phone_number'] = sdt
            metadata['so_dien_thoai'] = sdt  # Format má»›i
        
        # Nhu cáº§u/Intent - LÆ°u thÃ nh list Ä‘á»ƒ cÃ³ thá»ƒ thÃªm nhiá»u nhu cáº§u
        if intent_khang_hang:
            # Khá»Ÿi táº¡o list nhu cáº§u náº¿u chÆ°a cÃ³
            if 'nhu_cau_khach_hang_list' not in metadata:
                metadata['nhu_cau_khach_hang_list'] = []
            
            # Chuyá»ƒn Ä‘á»•i tá»« string sang list náº¿u Ä‘Ã£ cÃ³ dá»¯ liá»‡u cÅ© (backward compatible)
            if not isinstance(metadata['nhu_cau_khach_hang_list'], list):
                old_value = metadata['nhu_cau_khach_hang_list']
                metadata['nhu_cau_khach_hang_list'] = [old_value] if old_value else []
            
            # ThÃªm nhu cáº§u má»›i vÃ o list náº¿u chÆ°a cÃ³ (trÃ¡nh duplicate)
            if intent_khang_hang not in metadata['nhu_cau_khach_hang_list']:
                metadata['nhu_cau_khach_hang_list'].append(intent_khang_hang)
            
            # Giá»¯ cÃ¡c trÆ°á»ng cÅ© Ä‘á»ƒ backward compatible (láº¥y nhu cáº§u má»›i nháº¥t)
            metadata['intent_khang_hang'] = intent_khang_hang
            metadata['intent'] = intent_khang_hang
            metadata['customer_intent'] = intent_khang_hang
            metadata['nhu_cau_khach_hang'] = intent_khang_hang  # Format má»›i (nhu cáº§u má»›i nháº¥t)
        
        # Cá»­a hÃ ng
        if cua_hang:
            metadata['cua_hang'] = cua_hang
            metadata['store'] = cua_hang
            metadata['store_location'] = cua_hang

        if dia_chi:
            metadata['dia_chi'] = dia_chi
            metadata['address'] = dia_chi
            metadata['customer_address'] = dia_chi

        # === LƯU 5 FIELD MỚI VÀO METADATA ===
        if san_pham_quan_tam:
            existing_sp = metadata.get('san_pham_quan_tam', [])
            if not isinstance(existing_sp, list):
                existing_sp = [existing_sp] if existing_sp else []
            for sp in san_pham_quan_tam:
                if sp and sp not in existing_sp:
                    existing_sp.append(sp)
            metadata['san_pham_quan_tam'] = existing_sp
        if cau_hinh_mong_muon:
            metadata['cau_hinh_mong_muon'] = cau_hinh_mong_muon
        if ngan_sach:
            metadata['ngan_sach'] = ngan_sach
        if ngan_sach_min is not None:
            metadata['ngan_sach_min'] = ngan_sach_min
        if ngan_sach_max is not None:
            metadata['ngan_sach_max'] = ngan_sach_max

        if flowise_intent:
            metadata['flowise_intent'] = flowise_intent
            # Append vào list lịch sử (không đè)
            fi_list = metadata.get('flowise_intent_list', [])
            if not isinstance(fi_list, list):
                fi_list = [fi_list] if fi_list else []
            if flowise_intent not in fi_list:
                fi_list.append(flowise_intent)
            metadata['flowise_intent_list'] = fi_list
        if flowise_intent_detail:
            metadata['flowise_intent_detail'] = flowise_intent_detail
            metadata['intent_detail'] = flowise_intent_detail
            # Append vào list lịch sử (không đè)
            fid_list = metadata.get('intent_detail_list', [])
            if not isinstance(fid_list, list):
                fid_list = [fid_list] if fid_list else []
            if flowise_intent_detail not in fid_list:
                fid_list.append(flowise_intent_detail)
            metadata['intent_detail_list'] = fid_list
        if flowise_intent_detail_user:
            metadata['flowise_intent_detail_user'] = flowise_intent_detail_user
        if flowise_intent_detail_bot:
            metadata['flowise_intent_detail_bot'] = flowise_intent_detail_bot

        if intent_event:
            metadata['intent_event'] = intent_event
            metadata, history_count = _append_intent_event_history(metadata, intent_event, stop_bot_parsed)
            print(
                f"ðŸ§¾ Intent history appended: chat_id={chat_id}, "
                f"event_type={intent_event.get('event_type')}, total={history_count}"
            )

        if user_name_payload:
            metadata['user_name'] = user_name_payload
        
        # LÆ°u chat_id trong metadata Ä‘á»ƒ dá»… tÃ¬m sau nÃ y
        metadata['chat_id'] = chat_id
        
        # ThÃªm thÃ´ng tin vá» nguá»“n vÃ  thá»i gian cáº­p nháº­t
        metadata['flowise_webhook_updated_at'] = timezone.now().isoformat()
        metadata['flowise_webhook_source'] = 'flowise_callback'

        # âœ… Control flags tá»« Flowise (vd: stop_bot=true -> dÃ¹ng handoff logic á»Ÿ channel handlers)
        conversation.metadata = metadata
        conversation_update_fields = _apply_flowise_control_flags(conversation, metadata, data)
        if 'metadata' not in conversation_update_fields:
            conversation_update_fields.append('metadata')
        conversation.save(update_fields=conversation_update_fields)

        if 'mode' in conversation_update_fields:
            conversation_data = {
                'session_id': conversation.session_id,
                'mode': conversation.mode,
                'assignee': conversation.assignee,
                'last_message_at': conversation.last_message_at.isoformat() if conversation.last_message_at else None
            }
            sync_broadcast_conversation_update_to_dashboard(conversation_data)

        explicit_name = (
            _clean_value(metadata.get('customer_name'))
            or _clean_value(metadata.get('ten_khach_hang'))
            or _clean_value(metadata.get('ho_ten'))
        )
        fallback_name = _clean_value(metadata.get('user_name'))
        customer_name = explicit_name or fallback_name or ''
        customer_phone = (
            metadata.get('phone')
            or metadata.get('customer_phone')
            or metadata.get('phone_number')
            or metadata.get('so_dien_thoai')
            or ''
        )
        customer_needs_list = metadata.get('nhu_cau_khach_hang_list', [])
        if not isinstance(customer_needs_list, list):
            customer_needs_list = [customer_needs_list] if customer_needs_list else []
        customer_needs_latest = metadata.get('nhu_cau_khach_hang') or ''
        customer_store = metadata.get('cua_hang') or metadata.get('store') or ''
        customer_address = metadata.get('dia_chi') or metadata.get('address') or metadata.get('customer_address') or ''
        customer_products_list = products_in_event
        customer_product_latest = products_in_event[-1] if products_in_event else ''

        customer_defaults = {
            'name': customer_name,
            'phone': customer_phone,
            'address': customer_address,
            'store': customer_store,
            'preferred_store': customer_store,
            'needs_latest': customer_needs_latest,
            'needs_list': customer_needs_list,
            'products_latest': customer_product_latest,
            'products_list': customer_products_list,
            'intent_event': intent_event or {},
            'chat_id': chat_id or '',
            'source': 'flowise_webhook',
        }
        customer, customer_created = Customer.objects.get_or_create(
            conversation=conversation,
            defaults=customer_defaults
        )
        if not customer_created:
            update_fields = []
            if chat_id and customer.chat_id != chat_id:
                customer.chat_id = chat_id
                update_fields.append('chat_id')
            if explicit_name:
                if customer.name != explicit_name:
                    customer.name = explicit_name
                    update_fields.append('name')
            elif not customer.name and fallback_name:
                customer.name = fallback_name
                update_fields.append('name')
            if customer_phone and customer.phone != customer_phone:
                customer.phone = customer_phone
                update_fields.append('phone')
            if customer_address and customer.address != customer_address:
                customer.address = customer_address
                update_fields.append('address')
            if customer_store and customer.store != customer_store:
                customer.store = customer_store
                update_fields.append('store')
            if customer_store and customer.preferred_store != customer_store:
                customer.preferred_store = customer_store
                update_fields.append('preferred_store')
            if customer_needs_latest and customer.needs_latest != customer_needs_latest:
                customer.needs_latest = customer_needs_latest
                update_fields.append('needs_latest')
            if customer_needs_list:
                existing_needs = customer.needs_list if isinstance(customer.needs_list, list) else []
                merged_needs = list(existing_needs)
                for need in customer_needs_list:
                    if need and need not in merged_needs:
                        merged_needs.append(need)
                if merged_needs != existing_needs:
                    customer.needs_list = merged_needs
                    update_fields.append('needs_list')
            if customer_products_list:
                existing_products = (
                    customer.products_list if isinstance(customer.products_list, list) else []
                )
                merged_products = list(existing_products)
                for product in customer_products_list:
                    if product and product not in merged_products:
                        merged_products.append(product)
                if merged_products != existing_products:
                    customer.products_list = merged_products
                    update_fields.append('products_list')
                if customer_product_latest and customer.products_latest != customer_product_latest:
                    customer.products_latest = customer_product_latest
                    update_fields.append('products_latest')
            if intent_event:
                customer.intent_event = intent_event
                update_fields.append('intent_event')
            if update_fields:
                if customer.source != 'flowise_webhook':
                    customer.source = 'flowise_webhook'
                    update_fields.append('source')
                if 'updated_at' not in update_fields:
                    update_fields.append('updated_at')
                customer.save(update_fields=update_fields)
        should_sync_products = bool(customer_products_list)
        if should_sync_products:
            try:
                customer.sync_products_list(force_update=False)
            except Exception as e:
                print(f"âš ï¸ Failed to sync products for customer {customer.id}: {e}")
        if customer_phone:
            mark_phone_collected(
                conversation=conversation,
                customer=customer,
                phone=customer_phone,
                source='flowise_webhook',
                actor_type='flowise',
            )
        if customer_needs_latest or customer_needs_list:
            mark_need_collected(
                conversation=conversation,
                customer=customer,
                need=customer_needs_latest or ','.join(customer_needs_list),
                source='flowise_webhook',
                actor_type='flowise',
            )
        if customer_address:
            mark_address_collected(
                conversation=conversation,
                customer=customer,
                address=customer_address,
                source='flowise_webhook',
                actor_type='flowise',
            )
        mark_full_db_if_ready(
            conversation=conversation,
            customer=customer,
            source='flowise_webhook',
        )
        if not customer_phone and getattr(customer, 'phone', ''):
            customer_phone = customer.phone
        # ============================================================
        # === UPSERT SalesCustomer + SalesLead (nếu có SĐT) ===
        # ============================================================
        sales_customer = None
        sales_phone = _clean_value(sdt) or _clean_value(customer_phone)
        if sales_phone:
            try:
                sales_source = conversation.channel if conversation.channel in ['facebook', 'zalo', 'web'] else 'other'

                normalized_store = SalesCustomer.normalize_store(customer_store)
                sc_defaults = {
                    'name': customer_name or '',
                    'address': customer_address or '',
                    'source': sales_source,
                    'preferred_store': normalized_store,
                    'product_interest_latest': customer_product_latest or (san_pham_quan_tam[0] if san_pham_quan_tam else ''),
                    'product_interest_list': products_in_event or san_pham_quan_tam or [],
                    'preferred_config': cau_hinh_mong_muon or '',
                    'budget_min': ngan_sach_min,
                    'budget_max': ngan_sach_max,
                    'need_type_latest': SalesCustomer.normalize_need(intent_khang_hang or nhu_cau_khach_hang or ''),
                    'need_type_list': [SalesCustomer.normalize_need(n) for n in customer_needs_list] if customer_needs_list else ([SalesCustomer.normalize_need(intent_khang_hang)] if intent_khang_hang else []),
                    'intent_latest': flowise_intent or '',
                    'intent_detail_latest': flowise_intent_detail or '',
                    'intent_list': [flowise_intent] if flowise_intent else [],
                    'intent_detail_list': [flowise_intent_detail] if flowise_intent_detail else [],
                    'last_contact_at': timezone.now(),
                    'social_ids': {},
                }
                if conversation.channel == 'facebook':
                    sc_defaults['social_ids'] = {'facebook_psid': conversation.user_id}
                elif conversation.channel == 'zalo':
                    sc_defaults['social_ids'] = {'zalo_user_id': conversation.user_id}

                sales_customer, sc_created = SalesCustomer.objects.get_or_create(
                    phone=sales_phone,
                    defaults=sc_defaults,
                )

                if not sc_created:
                    sc_update = []
                    if customer_name and not sales_customer.name:
                        sales_customer.name = customer_name
                        sc_update.append('name')
                    if customer_address and sales_customer.address != customer_address:
                        sales_customer.address = customer_address
                        sc_update.append('address')
                    if customer_store:
                        norm_store = SalesCustomer.normalize_store(customer_store)
                        if norm_store and sales_customer.preferred_store != norm_store:
                            sales_customer.preferred_store = norm_store
                            sc_update.append('preferred_store')

                    sp_latest = customer_product_latest or (san_pham_quan_tam[0] if san_pham_quan_tam else '')
                    if sp_latest:
                        sales_customer.product_interest_latest = sp_latest
                        sc_update.append('product_interest_latest')
                    all_sp = products_in_event or san_pham_quan_tam
                    if all_sp:
                        existing_list = sales_customer.product_interest_list or []
                        if not isinstance(existing_list, list):
                            existing_list = []
                        for sp in all_sp:
                            if sp and sp not in existing_list:
                                existing_list.append(sp)
                        sales_customer.product_interest_list = existing_list
                        sc_update.append('product_interest_list')

                    if cau_hinh_mong_muon:
                        sales_customer.preferred_config = cau_hinh_mong_muon
                        sc_update.append('preferred_config')
                    if ngan_sach_min is not None:
                        sales_customer.budget_min = ngan_sach_min
                        sc_update.append('budget_min')
                    if ngan_sach_max is not None:
                        sales_customer.budget_max = ngan_sach_max
                        sc_update.append('budget_max')

                    need_raw = intent_khang_hang or nhu_cau_khach_hang
                    if need_raw:
                        need_latest = SalesCustomer.normalize_need(need_raw)
                        sales_customer.need_type_latest = need_latest
                        sc_update.append('need_type_latest')
                        existing_needs = sales_customer.need_type_list or []
                        if not isinstance(existing_needs, list):
                            existing_needs = []
                        if need_latest not in existing_needs:
                            existing_needs.append(need_latest)
                            sales_customer.need_type_list = existing_needs
                            sc_update.append('need_type_list')

                    if flowise_intent:
                        sales_customer.intent_latest = flowise_intent
                        sc_update.append('intent_latest')
                        # Append vào list lịch sử
                        sc_intent_list = sales_customer.intent_list or []
                        if not isinstance(sc_intent_list, list):
                            sc_intent_list = [sc_intent_list] if sc_intent_list else []
                        if flowise_intent not in sc_intent_list:
                            sc_intent_list.append(flowise_intent)
                            sales_customer.intent_list = sc_intent_list
                            sc_update.append('intent_list')
                    if flowise_intent_detail:
                        sales_customer.intent_detail_latest = flowise_intent_detail
                        sc_update.append('intent_detail_latest')
                        # Append vào list lịch sử
                        sc_detail_list = sales_customer.intent_detail_list or []
                        if not isinstance(sc_detail_list, list):
                            sc_detail_list = [sc_detail_list] if sc_detail_list else []
                        if flowise_intent_detail not in sc_detail_list:
                            sc_detail_list.append(flowise_intent_detail)
                            sales_customer.intent_detail_list = sc_detail_list
                            sc_update.append('intent_detail_list')

                    current_social = sales_customer.social_ids or {}
                    if conversation.channel == 'facebook' and 'facebook_psid' not in current_social:
                        current_social['facebook_psid'] = conversation.user_id
                        sales_customer.social_ids = current_social
                        sc_update.append('social_ids')
                    elif conversation.channel == 'zalo' and 'zalo_user_id' not in current_social:
                        current_social['zalo_user_id'] = conversation.user_id
                        sales_customer.social_ids = current_social
                        sc_update.append('social_ids')

                    sales_customer.last_contact_at = timezone.now()
                    sc_update.append('last_contact_at')
                    sc_update.append('updated_at')

                    if sc_update:
                        sales_customer.save(update_fields=list(set(sc_update)))

                print(
                    f"\U0001f464 SalesCustomer {'tạo mới' if sc_created else 'cập nhật'}: "
                    f"phone={sales_phone}, name={sales_customer.name or 'N/A'}"
                )
                if sales_phone:
                    mark_phone_collected(
                        conversation=conversation,
                        customer=customer,
                        sales_customer=sales_customer,
                        phone=sales_phone,
                        source='flowise_webhook',
                        actor_type='flowise',
                    )
                if sales_customer.need_type_latest or sales_customer.need_type_list:
                    mark_need_collected(
                        conversation=conversation,
                        customer=customer,
                        sales_customer=sales_customer,
                        need=sales_customer.need_type_latest,
                        source='flowise_webhook',
                        actor_type='flowise',
                    )
                if sales_customer.address:
                    mark_address_collected(
                        conversation=conversation,
                        customer=customer,
                        sales_customer=sales_customer,
                        address=sales_customer.address,
                        source='flowise_webhook',
                        actor_type='flowise',
                    )
                mark_full_db_if_ready(
                    conversation=conversation,
                    customer=customer,
                    sales_customer=sales_customer,
                    source='flowise_webhook',
                )

                # === TẠO SalesLead nếu có nhu cầu hoặc SP quan tâm ===
                need_type_map = {
                    'mua_hang': 'buy_new', 'mua hang': 'buy_new',
                    'sua_chua': 'repair', 'sua chua': 'repair',
                    'bao_hanh': 'repair', 'bao hanh': 'repair',
                    'hoi_gia': 'inquiry', 'hoi gia': 'inquiry',
                    'tu_van': 'inquiry', 'tu van': 'inquiry',
                    'dat_coc': 'buy_new', 'tra_gop': 'installment',
                    'tra gop': 'installment', 'phu_kien': 'accessory',
                    'len_doi': 'upgrade', 'thu_cu': 'trade_in',
                }
                lead_need = intent_khang_hang or nhu_cau_khach_hang or ''
                lead_need_type = need_type_map.get(lead_need.lower(), 'inquiry') if lead_need else 'inquiry'
                lead_product_text = customer_product_latest or (san_pham_quan_tam[0] if san_pham_quan_tam else '')

                if lead_need or lead_product_text:
                    from datetime import timedelta as _td
                    recent_cutoff = timezone.now() - _td(hours=24)
                    existing_lead = SalesLead.objects.filter(
                        customer=sales_customer,
                        created_at__gte=recent_cutoff,
                    ).exclude(
                        status__in=('won', 'lost', 'dormant')
                    ).order_by('-created_at').first()

                    if existing_lead:
                        lead_update = []
                        if lead_product_text and existing_lead.product_interest_text != lead_product_text:
                            existing_lead.product_interest_text = lead_product_text
                            lead_update.append('product_interest_text')
                        if flowise_intent_detail:
                            # Append thay vì ghi đè - giữ lại lịch sử
                            existing_detail = (existing_lead.customer_need_detail or '').strip()
                            if existing_detail:
                                if flowise_intent_detail not in existing_detail:
                                    existing_lead.customer_need_detail = existing_detail + '\n' + flowise_intent_detail
                                    lead_update.append('customer_need_detail')
                            else:
                                existing_lead.customer_need_detail = flowise_intent_detail
                                lead_update.append('customer_need_detail')
                        if cau_hinh_mong_muon and existing_lead.preferred_config != cau_hinh_mong_muon:
                            existing_lead.preferred_config = cau_hinh_mong_muon
                            lead_update.append('preferred_config')
                        if ngan_sach_min is not None:
                            existing_lead.budget_min = ngan_sach_min
                            lead_update.append('budget_min')
                        if ngan_sach_max is not None:
                            existing_lead.budget_max = ngan_sach_max
                            lead_update.append('budget_max')
                        if lead_update:
                            existing_lead.save(update_fields=lead_update)
                            print(f"\U0001f4cb SalesLead cập nhật: {existing_lead.id}")
                        mark_full_db_if_ready(
                            conversation=conversation,
                            customer=customer,
                            sales_customer=sales_customer,
                            lead=existing_lead,
                            source='flowise_webhook',
                        )
                    else:
                        new_lead = SalesLead.objects.create(
                            customer=sales_customer,
                            conversation=conversation,
                            need_type=lead_need_type,
                            product_interest_text=lead_product_text,
                            customer_need_detail=flowise_intent_detail or '',
                            preferred_config=cau_hinh_mong_muon or '',
                            budget_min=ngan_sach_min,
                            budget_max=ngan_sach_max,
                            store=customer_store or '',
                            source_channel=sales_source,
                            source_intent=flowise_intent or '',
                            status='new',
                            priority='medium',
                        )
                        print(f"\U0001f4cb SalesLead tạo mới: {new_lead.id}, need={lead_need_type}, product={lead_product_text}")
                        mark_lead_created(
                            new_lead,
                            source='flowise_webhook',
                            metadata={'need_type': lead_need_type, 'product': lead_product_text},
                        )
                        mark_full_db_if_ready(
                            conversation=conversation,
                            customer=customer,
                            sales_customer=sales_customer,
                            lead=new_lead,
                            source='flowise_webhook',
                        )

            except Exception as e:
                import traceback
                print(f"\u26a0\ufe0f Failed to upsert SalesCustomer/Lead: {e}")
                print(traceback.format_exc())

        
        # Log thÃ´ng tin
        intent_record = save_flowise_intent_record(
            conversation=conversation,
            payload=data if isinstance(data, dict) else {},
            parsed_intent=parsed_intent or '',
            stop_bot=stop_bot_parsed,
            user_question='',
            fallback_response_from_messages=False,
        )
        if intent_record:
            print(
                f"Flowise intent record saved: id={intent_record.id}, "
                f"session={conversation.session_id}, intent={intent_record.intent or 'N/A'}"
            )

        nhu_cau_list = metadata.get('nhu_cau_khach_hang_list', [])
        nhu_cau_display = ', '.join(nhu_cau_list) if nhu_cau_list else (intent_khang_hang or nhu_cau_khach_hang or 'ChÆ°a cÃ³')
        
        print(f"âœ… Flowise webhook: ÄÃ£ {'táº¡o má»›i' if conversation_created else 'cáº­p nháº­t'} conversation {conversation.session_id}")
        # print(f"   - Há» tÃªn: {ho_ten or ten_khach_hang}")  # Táº M áº¨N
        # print(f"   - SÄT: {sdt or so_dien_thoai}")  # Táº M áº¨N
        # print(f"   - Nhu cáº§u (má»›i): {intent_khang_hang or nhu_cau_khach_hang}")  # Táº M áº¨N
        # print(f"   - Danh sÃ¡ch nhu cáº§u: {nhu_cau_list}")  # Táº M áº¨N
        # print(f"   - Cá»­a hÃ ng: {cua_hang}")  # Táº M áº¨N
        
        return JsonResponse({
            'ok': True,
            'message': f'ÄÃ£ {"táº¡o má»›i" if conversation_created else "cáº­p nháº­t"} thÃ´ng tin khÃ¡ch hÃ ng thÃ nh cÃ´ng',
            'conversation_id': str(conversation.id),
            'session_id': conversation.session_id,
            'conversation_created': conversation_created,
            'updated_data': {
                'ten_khach_hang': ho_ten or ten_khach_hang,
                'so_dien_thoai': sales_phone,
                'nhu_cau_khach_hang': intent_khang_hang or nhu_cau_khach_hang,  # Nhu cáº§u má»›i nháº¥t
                'nhu_cau_khach_hang_list': nhu_cau_list,  # Danh sÃ¡ch Ä‘áº§y Ä‘á»§
                'dia_chi': customer_address,
                'cua_hang': cua_hang
            }
        })
        
    except Exception as e:
        import traceback
        error_msg = f"Error processing Flowise webhook: {str(e)}"
        print(f"âŒ {error_msg}")
        print(traceback.format_exc())
        return JsonResponse({
            'ok': False,
            'error': error_msg
        }, status=500)


# ========== PRODUCT NAMES API ==========

from pathlib import Path as _Path

_PRICE_REFERENCE_FILE = _Path(__file__).resolve().parent.parent / "price_reference.json"


def _load_product_names() -> list[str]:
    """
    Äá»c price_reference.json vÃ  tráº£ vá» danh sÃ¡ch tÃªn sáº£n pháº©m duy nháº¥t
    (giá»¯ nguyÃªn thá»© tá»± xuáº¥t hiá»‡n Ä‘áº§u tiÃªn, loáº¡i bá» trÃ¹ng láº·p).
    """
    try:
        with _PRICE_REFERENCE_FILE.open("r", encoding="utf-8") as f:
            items = json.load(f)
    except FileNotFoundError:
        return []
    except json.JSONDecodeError:
        return []

    names = [item.get("product_name", "").strip() for item in items]
    names = [name for name in names if name]
    # Loáº¡i bá» trÃ¹ng láº·p, giá»¯ thá»© tá»±
    return list(dict.fromkeys(names))


@csrf_exempt
@require_http_methods(["GET", "OPTIONS"])
def api_product_names(request):
    """
    API tráº£ vá» danh sÃ¡ch tÃªn sáº£n pháº©m tá»« price_reference.json

    GET /api_dashboard/product-names/
    GET /api_dashboard/product-names/?q=iphone

    Query params:
        q  (optional): Lá»c tÃªn sáº£n pháº©m chá»©a chuá»—i tÃ¬m kiáº¿m (case-insensitive)

    Response: {
        "ok": true,
        "total": 150,
        "query": "iphone",          // chá»‰ xuáº¥t hiá»‡n khi cÃ³ ?q=
        "product_names": ["iPhone 15 Pro Max", ...]
    }
    """
    all_names = _load_product_names()

    query = request.GET.get("q", "").strip()

    if query:
        query_lower = query.lower()
        filtered = [name for name in all_names if query_lower in name.lower()]
    else:
        filtered = all_names

    payload = {
        "ok": True,
        "total": len(filtered),
        "product_names": filtered,
    }
    if query:
        payload["query"] = query

    return JsonResponse(payload, json_dumps_params={"ensure_ascii": False})


def _extract_session_model_name(item):
    if item is None:
        return ''
    if isinstance(item, str):
        return item.strip()
    if isinstance(item, dict):
        for key in (
            'name',
            'product_name',
            'ten_may',
            'ten_san_pham',
            'title',
            'model',
            'base_model',
            'product',
        ):
            value = item.get(key)
            if value:
                return str(value).strip()
        return ''
    return str(item).strip()


def _normalize_session_model_names(items):
    if items is None:
        return []
    if isinstance(items, (str, dict)):
        raw_items = [items]
    elif isinstance(items, (list, tuple, set)):
        raw_items = list(items)
    else:
        return []

    normalized = []
    seen = set()
    for item in raw_items:
        name = _extract_session_model_name(item)
        if not name:
            continue
        key = name.casefold()
        if key in seen:
            continue
        seen.add(key)
        normalized.append(name)
    return normalized


def _first_present_mapping_value(mapping, keys):
    if not isinstance(mapping, dict):
        return None
    for key in keys:
        value = mapping.get(key)
        if value is not None:
            return value
    return None


def _build_session_candidate_groups(metadata, customer_products=None):
    metadata = metadata or {}

    raw_candidates = _normalize_session_model_names(metadata.get('session_candidates'))
    suggested_models = _normalize_session_model_names(
        metadata.get('session_suggested_models')
    ) or list(raw_candidates)
    raw_candidates = raw_candidates or list(suggested_models)

    asked_sources = []
    asked_sources.extend(_normalize_session_model_names(metadata.get('session_asked_models')))
    asked_sources.extend(_normalize_session_model_names(customer_products))
    asked_sources.extend(_normalize_session_model_names(metadata.get('session_base_model')))
    asked_models = _normalize_session_model_names(asked_sources)

    asked_keys = {name.casefold() for name in asked_models}
    suggested_only = [
        name for name in suggested_models
        if name.casefold() not in asked_keys
    ]

    return {
        'candidates': raw_candidates,
        'asked_models': asked_models,
        'suggested_models': suggested_only,
    }


@csrf_exempt
@require_http_methods(["GET", "OPTIONS"])
def api_session_candidates(request):
    """
    API láº¥y danh sÃ¡ch candidates Ä‘Ã£ lÆ°u theo session_id.
    Giá»¯ `candidates` cho backward compatibility vÃ  bá»• sung:
    - `asked_models`: mÃ¡y khÃ¡ch há»i
    - `suggested_models`: mÃ¡y Ä‘á» xuáº¥t

    GET /api_dashboard/session-candidates/?session_id=web:user123
    """
    requested_session_id = (request.GET.get('session_id') or '').strip()
    requested_chat_id = (request.GET.get('chat_id') or '').strip()
    query_id = requested_session_id or requested_chat_id
    if not query_id:
        return JsonResponse({
            'ok': False,
            'error': 'Missing session_id'
        }, status=400)

    lookup_ids = []

    def _push_lookup(value):
        value = (str(value).strip() if value is not None else '')
        if not value:
            return
        if value in lookup_ids:
            return
        lookup_ids.append(value)

    _push_lookup(requested_session_id)
    _push_lookup(requested_chat_id)
    _push_lookup(query_id)

    if ':' in query_id:
        _push_lookup(query_id.split(':', 1)[1])
    else:
        for prefix in ('web', 'zalo', 'facebook'):
            _push_lookup(f'{prefix}:{query_id}')

    logger.info(
        "api_session_candidates requested: query_id=%s lookup_ids=%s",
        query_id,
        lookup_ids
    )

    conversation = None
    matched_by = None

    for lookup_id in lookup_ids:
        conversation = Conversation.objects.filter(session_id=lookup_id).first()
        if conversation:
            matched_by = f'session_id:{lookup_id}'
            break

        conversation = Conversation.objects.filter(metadata__chat_id=lookup_id).first()
        if conversation:
            matched_by = f'metadata.chat_id:{lookup_id}'
            break

    if not conversation:
        logger.info("api_session_candidates not found: lookup_ids=%s", lookup_ids)
        return JsonResponse({
            'ok': True,
            'session_id': query_id,
            'candidates': [],
            'asked_models': [],
            'asked_count': 0,
            'suggested_models': [],
            'suggested_count': 0,
            'grouped_candidates': {
                'customer_asked': [],
                'suggested': [],
            },
            'found': False,
            'matched_by': None
        }, json_dumps_params={"ensure_ascii": False})

    metadata = conversation.metadata or {}
    customer = Customer.objects.filter(conversation=conversation).only('products_list').first()
    grouped_candidates = _build_session_candidate_groups(
        metadata,
        customer_products=(customer.products_list if customer else None)
    )
    candidates = grouped_candidates['candidates']
    asked_models = grouped_candidates['asked_models']
    suggested_models = grouped_candidates['suggested_models']

    payload = {
        'ok': True,
        'found': True,
        'session_id': conversation.session_id,
        'candidates': candidates,
        'count': len(candidates),
        'asked_models': asked_models,
        'asked_count': len(asked_models),
        'suggested_models': suggested_models,
        'suggested_count': len(suggested_models),
        'grouped_candidates': {
            'customer_asked': asked_models,
            'suggested': suggested_models,
        },
        'matched_by': matched_by,
        'chat_id': metadata.get('chat_id'),
        'session_aliases': metadata.get('session_aliases', []),
        'intent': metadata.get('session_intent'),
        'base_model': metadata.get('session_base_model'),
        'base_price': metadata.get('session_base_price'),
        'updated_at': metadata.get('session_candidates_updated_at'),
    }
    logger.info(
        "api_session_candidates success: session_id=%s count=%s",
        conversation.session_id,
        len(candidates)
    )
    return JsonResponse(payload, json_dumps_params={"ensure_ascii": False})


@csrf_exempt
@require_http_methods(["POST"])
def ReceiveFlowiseWebhook(request):
    """
    API nháº­n candidates tá»« JS vÃ  lÆ°u theo session.

    POST body há»— trá»£ 4 dáº¡ng:
    1) {"session_id":"web:abc", "intent":"...", "base_model":"iPhone 11", "asked_models":[...], "candidates":[...], ...}
    2) {"session_id":"web:abc", "posts":[...], ...}
    3) {"session_id":"web:abc", "grouped_candidates":{"asked_models":[...], "suggested_models":[...]}, ...}
    4) [...]  (fallback, chá»‰ nháº­n posts - khÃ´ng lÆ°u session náº¿u thiáº¿u session_id)
    """

    logger.info(
        "ReceiveFlowiseWebhook request received: method=%s content_type=%s body_bytes=%s",
        request.method,
        request.META.get('CONTENT_TYPE'),
        len(request.body or b'')
    )

    try:
        data = json.loads(request.body.decode('utf-8'))
    except json.JSONDecodeError:
        body_preview = (request.body or b'')[:500].decode('utf-8', errors='replace')
        logger.warning("ReceiveFlowiseWebhook invalid JSON body_preview=%s", body_preview)
        return JsonResponse({
            'ok': False,
            'error': 'Invalid JSON format'
        }, status=400)

    session_id = None
    incoming_session_id = None
    incoming_chat_id = None
    intent = None
    base_model = None
    base_price = None
    raw_api_response = None
    asked_models = []

    if isinstance(data, list):
        posts = data
        logger.info("ReceiveFlowiseWebhook payload_type=list list_len=%s", len(data))
    elif isinstance(data, dict):
        logger.info(
            "ReceiveFlowiseWebhook payload_type=dict keys=%s",
            sorted(list(data.keys()))
        )
        incoming_session_id = data.get('session_id') or data.get('sessionId')
        incoming_chat_id = data.get('chat_id') or data.get('chatId')
        # Æ¯u tiÃªn chat_id náº¿u cÃ³ Ä‘á»ƒ Ä‘á»“ng bá»™ vá»›i flowise_webhook
        session_id = incoming_chat_id or incoming_session_id
        intent = data.get('intent') or data.get('nhu_cau_khach_hang')
        base_model = data.get('base_model')
        base_price = data.get('base_price')
        raw_api_response = data.get('raw_api_response')
        grouped_candidates_payload = None
        for key in ('grouped_candidates', 'candidates_grouped', 'candidate_groups', 'model_groups'):
            payload_value = data.get(key)
            if isinstance(payload_value, dict):
                grouped_candidates_payload = payload_value
                break

        raw_candidates = data.get('candidates')
        raw_posts = data.get('posts')
        if grouped_candidates_payload is None:
            if isinstance(raw_candidates, dict):
                grouped_candidates_payload = raw_candidates
            elif isinstance(raw_posts, dict):
                grouped_candidates_payload = raw_posts

        asked_source = _first_present_mapping_value(
            data,
            (
                'asked_models',
                'customer_asked_models',
                'requested_models',
                'query_models',
                'queried_models',
                'asked_model',
                'customer_asked_model',
                'requested_model',
            )
        )
        if asked_source is None:
            asked_source = _first_present_mapping_value(
                grouped_candidates_payload,
                (
                    'asked_models',
                    'customer_asked_models',
                    'asked',
                    'customer_asked',
                    'khach_hoi',
                    'requested_models',
                    'query_models',
                    'queried_models',
                )
            )
        asked_models = _normalize_session_model_names(asked_source)

        posts = raw_candidates
        if posts is None:
            posts = raw_posts
        if posts is None and grouped_candidates_payload:
            posts = _first_present_mapping_value(
                grouped_candidates_payload,
                (
                    'suggested_models',
                    'recommended_models',
                    'suggested',
                    'recommended',
                    'candidates',
                    'posts',
                    'de_xuat',
                )
            )
        elif isinstance(posts, dict):
            extracted_posts = _first_present_mapping_value(
                posts,
                (
                    'suggested_models',
                    'recommended_models',
                    'suggested',
                    'recommended',
                    'candidates',
                    'posts',
                    'de_xuat',
                )
            )
            if extracted_posts is not None:
                posts = extracted_posts
    else:
        posts = None

    if posts is None and not asked_models and not base_model:
        logger.warning("ReceiveFlowiseWebhook missing candidates/posts field")
        return JsonResponse({
            'ok': False,
            'error': 'Missing required field: candidates/posts'
        }, status=400)

    if posts is not None and not isinstance(posts, (list, tuple, set, str, dict)):
        logger.warning("ReceiveFlowiseWebhook candidates/posts invalid type=%s", type(posts).__name__)
        return JsonResponse({
            'ok': False,
            'error': 'candidates/posts must be an array, object, or string'
        }, status=400)

    candidates = _normalize_session_model_names(posts)
    if base_model:
        asked_models = _normalize_session_model_names(asked_models + [base_model])
    logger.info(
        "ReceiveFlowiseWebhook normalized candidates: raw_count=%s normalized_count=%s asked_count=%s preview=%s",
        len(posts) if isinstance(posts, (list, tuple, set)) else (1 if posts else 0),
        len(candidates),
        len(asked_models),
        candidates[:5]
    )

    if not session_id:
        logger.warning("ReceiveFlowiseWebhook missing session_id")
        return JsonResponse({
            'ok': False,
            'error': 'Missing required field: session_id'
        }, status=400)

    session_id = str(session_id).strip()
    incoming_session_id = str(incoming_session_id).strip() if incoming_session_id else ''
    incoming_chat_id = str(incoming_chat_id).strip() if incoming_chat_id else ''
    if not session_id:
        logger.warning("ReceiveFlowiseWebhook invalid session_id after strip")
        return JsonResponse({
            'ok': False,
            'error': 'Invalid session_id'
        }, status=400)

    lookup_ids = []

    def _push_lookup(value):
        value = (str(value).strip() if value is not None else '')
        if not value:
            return
        if value in lookup_ids:
            return
        lookup_ids.append(value)

    _push_lookup(incoming_chat_id)
    _push_lookup(incoming_session_id)
    _push_lookup(session_id)

    logger.info(
        "ReceiveFlowiseWebhook saving: incoming_session_id=%s incoming_chat_id=%s canonical_session_id=%s lookup_ids=%s intent=%s",
        incoming_session_id,
        incoming_chat_id,
        session_id,
        lookup_ids,
        intent
    )

    try:
        conversation = None
        created = False
        resolved_by = None

        for lookup_id in lookup_ids:
            conversation = Conversation.objects.filter(session_id=lookup_id).first()
            if conversation:
                resolved_by = f'session_id:{lookup_id}'
                break

            conversation = Conversation.objects.filter(metadata__chat_id=lookup_id).first()
            if conversation:
                resolved_by = f'metadata.chat_id:{lookup_id}'
                break

        if not conversation:
            channel = 'web'
            user_id = session_id
            if ':' in session_id:
                parts = session_id.split(':', 1)
                if parts[0] in ['facebook', 'zalo', 'web']:
                    channel = parts[0]
                    user_id = parts[1] if len(parts) > 1 else session_id

            conversation = Conversation.objects.create(
                session_id=session_id,
                channel=channel,
                user_id=user_id,
                mode='bot'
            )
            created = True
            resolved_by = 'created'

        metadata = conversation.metadata or {}
        existing_chat_id = str(metadata.get('chat_id')).strip() if metadata.get('chat_id') else ''
        final_chat_id = incoming_chat_id or existing_chat_id or conversation.session_id
        metadata['chat_id'] = final_chat_id

        existing_aliases = metadata.get('session_aliases', [])
        if not isinstance(existing_aliases, list):
            existing_aliases = [existing_aliases] if existing_aliases else []
        normalized_aliases = []
        normalized_alias_keys = set()
        for alias in existing_aliases + [conversation.session_id, incoming_session_id, incoming_chat_id, session_id]:
            alias_text = (str(alias).strip() if alias is not None else '')
            if not alias_text:
                continue
            alias_key = alias_text.lower()
            if alias_key in normalized_alias_keys:
                continue
            normalized_alias_keys.add(alias_key)
            normalized_aliases.append(alias_text)

        metadata['session_aliases'] = normalized_aliases
        metadata['session_primary_id'] = conversation.session_id
        metadata['session_candidates'] = candidates
        metadata['session_suggested_models'] = candidates
        metadata['session_asked_models'] = asked_models
        metadata['session_candidates_count'] = len(candidates)
        metadata['session_suggested_models_count'] = len(candidates)
        metadata['session_asked_models_count'] = len(asked_models)
        metadata['session_candidates_updated_at'] = timezone.now().isoformat()
        metadata['session_candidates_source'] = 'receive_flowise_webhook'
        if intent:
            metadata['session_intent'] = str(intent).strip()
        if base_model:
            metadata['session_base_model'] = str(base_model).strip()
        if isinstance(base_price, (int, float)):
            metadata['session_base_price'] = base_price
        if raw_api_response is not None:
            metadata['session_raw_api_response'] = raw_api_response

        conversation.metadata = metadata
        conversation.save(update_fields=['metadata'])
    except Exception:
        logger.exception(
            "ReceiveFlowiseWebhook failed to persist incoming_session_id=%s incoming_chat_id=%s canonical_session_id=%s",
            incoming_session_id,
            incoming_chat_id,
            session_id
        )
        return JsonResponse({
            'ok': False,
            'error': 'Failed to save session candidates'
        }, status=500)

    logger.info(
        "ReceiveFlowiseWebhook saved successfully: conversation_session_id=%s conversation_id=%s created=%s resolved_by=%s chat_id=%s aliases=%s saved_candidates=%s",
        conversation.session_id,
        conversation.id,
        created,
        resolved_by,
        metadata.get('chat_id'),
        metadata.get('session_aliases', []),
        len(candidates)
    )

    return JsonResponse({
        'ok': True,
        'message': 'Session candidates saved successfully',
        'session_id': conversation.session_id,
        'conversation_id': str(conversation.id),
        'conversation_created': created,
        'resolved_by': resolved_by,
        'saved': {
            'intent': metadata.get('session_intent'),
            'base_model': metadata.get('session_base_model'),
            'base_price': metadata.get('session_base_price'),
            'chat_id': metadata.get('chat_id'),
            'session_aliases': metadata.get('session_aliases', []),
            'total_candidates': len(candidates),
            'asked_models': asked_models,
            'asked_count': len(asked_models),
            'suggested_models': candidates,
            'suggested_count': len(candidates),
            'candidates': candidates
        }
    }, json_dumps_params={'ensure_ascii': False})
