"""
Views for chatdash core app
"""
import json
import re
import time
from datetime import datetime, timedelta
from django.shortcuts import render, get_object_or_404, redirect
from django.http import JsonResponse, HttpResponse, StreamingHttpResponse
from django.views.decorators.http import require_http_methods
from django.views.decorators.csrf import csrf_protect, csrf_exempt
from django.core.paginator import Paginator
from django.db.models import Q, Count
from django.contrib.auth import authenticate, login as auth_login, logout as auth_logout
from django.contrib.auth.decorators import login_required
from django.contrib import messages
from django.utils import timezone
from django.db import transaction
from django.urls import reverse
from .models import Conversation, Message, Label, BotConfig, BotDocument
from .decorators import require_bearer_token
from .integrations import send_message_by_channel
from .utils import now_utc, parse_iso, to_iso, parse_timestamp_ms
from channels.layers import get_channel_layer
from asyncio import run

# Import for Excel export
try:
    import openpyxl
    from openpyxl.styles import Font, Alignment, PatternFill
    EXCEL_AVAILABLE = True
except ImportError:
    EXCEL_AVAILABLE = False


# ========== WEBSOCKET UTILITIES ==========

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
        
        print(f"✅ Broadcasted message to WebSocket: {session_id}")
    except Exception as e:
        print(f"❌ Error broadcasting to WebSocket: {e}")

def sync_broadcast_message_to_websocket(session_id, message_data):
    """
    Synchronous wrapper for WebSocket broadcasting
    """
    try:
        run(broadcast_message_to_websocket(session_id, message_data))
    except Exception as e:
        print(f"❌ Error in sync WebSocket broadcast: {e}")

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
        print(f"✅ Broadcasted conversation update to dashboard")
    except Exception as e:
        print(f"❌ Error broadcasting conversation update: {e}")

def sync_broadcast_conversation_update_to_dashboard(conversation_data):
    """
    Synchronous wrapper for conversation update broadcasting
    """
    try:
        run(broadcast_conversation_update_to_dashboard(conversation_data))
    except Exception as e:
        print(f"❌ Error in sync conversation broadcast: {e}")


# ========== AUTHENTICATION VIEWS ==========

@csrf_protect
def login_view(request):
    """
    Login view - handles both GET (show form) and POST (process login)
    Nếu đã đăng nhập, tự động redirect theo loại user
    """
    # Nếu đã đăng nhập, redirect theo loại user
    if request.user.is_authenticated:
        if request.user.is_superuser:
            return redirect('/admin-console/')
        else:
            from core.admin_models import get_user_company
            company = get_user_company(request.user)
            if company and company.slug:
                return redirect(f'/{company.slug}/')
            else:
                # User không có công ty - hiển thị thông báo nhưng vẫn ở trang login
                messages.warning(request, 'Tài khoản của bạn chưa được gán vào công ty nào. Vui lòng liên hệ quản trị viên.')
                # Render trang login với thông báo
                return render(request, 'core/login.html')
    
    if request.method == 'POST':
        username = request.POST.get('username')
        password = request.POST.get('password')
        
        user = authenticate(request, username=username, password=password)
        
        if user is not None:
            auth_login(request, user)
            messages.success(request, f'Chào mừng trở lại, {user.username}!')
            
            # Redirect theo loại user
            if user.is_superuser:
                return redirect('/admin-console/')
            else:
                from core.admin_models import get_user_company
                company = get_user_company(user)
                if company and company.slug:
                    return redirect(f'/{company.slug}/')
                else:
                    # User không có công ty - hiển thị thông báo và ở lại trang login
                    messages.warning(request, 'Tài khoản của bạn chưa được gán vào công ty nào. Vui lòng liên hệ quản trị viên.')
                    # Render lại trang login với thông báo
                    return render(request, 'core/login.html')
        else:
            messages.error(request, 'Tên đăng nhập hoặc mật khẩu không đúng!')
            return redirect('login')
    
    # GET: Hiển thị trang đăng nhập
    return render(request, 'core/login.html')


def logout_view(request):
    """
    Logout view
    """
    auth_logout(request)
    messages.success(request, 'Đã đăng xuất thành công!')
    return redirect('login')


# ========== PAGE VIEWS ==========

def dashboard(request):
    """
    Main dashboard - redirect đến trang phù hợp
    - Nếu chưa đăng nhập → redirect đến trang đăng nhập
    - Nếu là superuser → redirect đến admin console
    - Nếu là user công ty → redirect đến company dashboard
    """
    # Nếu chưa đăng nhập, redirect đến trang đăng nhập
    if not request.user.is_authenticated:
        return redirect('login')
    
    # Nếu đã đăng nhập, redirect theo loại user
    if request.user.is_superuser:
        return redirect('/admin-console/')
    else:
        from core.admin_models import get_user_company
        company = get_user_company(request.user)
        if company and company.slug:
            return redirect(f'/{company.slug}/')
        else:
            messages.warning(request, 'Tài khoản của bạn chưa được gán vào công ty nào')
            return redirect('login')


def conversation_detail(request, session_id):
    """
    Conversation detail page showing messages and input
    Requires authentication
    """
    # Check if user is authenticated
    if not request.user.is_authenticated:
        messages.error(request, 'Vui lòng đăng nhập để xem chi tiết hội thoại')
        return redirect('/')
    
    conversation = get_object_or_404(Conversation, session_id=session_id)
    conversation_messages_qs = Message.objects.filter(session_id=session_id).order_by('ts')
    conversation_messages = list(conversation_messages_qs)

    # Lấy danh sách hội thoại gần đây để hiển thị ở panel bên trái (giống Zalo/Facebook)
    # ✅ Lọc theo cùng kênh với conversation hiện tại
    recent_conversations = list(
        Conversation.objects.filter(channel=conversation.channel).order_by('-last_message_at')[:25]
    )
    session_ids = [conv.session_id for conv in recent_conversations]

    if conversation.session_id not in session_ids:
        recent_conversations.insert(0, conversation)
        session_ids.insert(0, conversation.session_id)

    # Map message cuối cùng cho từng hội thoại
    last_messages = (
        Message.objects.filter(session_id__in=session_ids)
        .order_by('-ts')
    )
    last_message_map = {}
    for msg in last_messages:
        if msg.session_id not in last_message_map:
            last_message_map[msg.session_id] = msg

    # Chuẩn bị dữ liệu hiển thị cho từng hội thoại
    for conv in recent_conversations:
        metadata = conv.metadata or {}
        display_name = (
            metadata.get('user_name')
            or metadata.get('customer_name')
            or (f"User {conv.user_id[:8]}" if conv.user_id else conv.session_id)
        )
        conv.display_name = display_name
        conv.initials = ''.join(part[0] for part in display_name.split()[:2]).upper() if display_name else 'U'
        conv.last_message = last_message_map.get(conv.session_id)

    metadata = conversation.metadata or {}
    tags = conversation.tags or []

    def _choose(*values):
        for val in values:
            if val:
                return val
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
    # Nếu không tìm thấy trong metadata, thử extract từ tin nhắn
    if not customer_phone:
        customer_phone = _extract_phone_from_messages(conversation_messages)

    total_messages = len(conversation_messages)
    inbound_messages = [msg for msg in conversation_messages if msg.direction == 'in' and msg.text]
    outbound_agent_messages = [
        msg for msg in reversed(conversation_messages)
        if msg.direction == 'out' and msg.text and isinstance(msg.raw, dict) and msg.raw.get('source') in ['agent', 'agent_reply', 'human']
    ]
    outbound_bot_messages = [
        msg for msg in reversed(conversation_messages)
        if msg.direction == 'out' and msg.text and (
            not msg.raw or (isinstance(msg.raw, dict) and msg.raw.get('source') not in ['agent', 'agent_reply', 'human'])
        )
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
            'conversation': '/api_dashboard/conversation/'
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
            "text": "Xin chào",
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
        print(f"🔍 api_inbound called: session_id={session_id}, user_id={user_id}, channel={channel}")

        # Get or create conversation
        conversation, created = Conversation.objects.get_or_create(
            session_id=session_id,
            defaults={
                'channel': channel,
                'user_id': user_id,
            }
        )
        print(f"✅ Conversation {'created' if created else 'found'}: {conversation.id}")

        # Update customer info from raw data if available
        if raw and ('customer_name' in raw or 'customer_phone' in raw):
            metadata = conversation.metadata or {}
            if raw.get('customer_name'):
                metadata['customer_name'] = raw['customer_name']
            if raw.get('customer_phone'):
                metadata['customer_phone'] = raw['customer_phone']
            conversation.metadata = metadata
            conversation.save(update_fields=['metadata'])
            print(f"✅ Updated customer info: {metadata}")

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
        print(f"📝 Creating message: direction={direction}, text={message.get('text', '')[:50]}...")
        msg = Message.objects.create(
            session_id=session_id,
            direction=direction,
            type=message.get('type', 'text'),
            text=message.get('text'),
            attachments=message.get('attachments', []),
            raw=raw,
            ts=ts,
        )
        print(f"✅ Message created: {msg.id}")

        # Update conversation last_message_at
        conversation.last_message_at = ts
        conversation.save(update_fields=['last_message_at'])
        
        # ✅ Broadcast new message to WebSocket clients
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
            'message_id': str(msg.id),  # ✅ Return message_id for WebSocket tracking
            'created': created,
        }
        print(f"📤 Returning response: {response_data}")
        return JsonResponse(response_data)
        
    except Exception as e:
        # Catch any unexpected errors
        import traceback
        print(f"❌ Error in api_inbound: {e}")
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
    
    try:
        # ✅ Prevent duplicate immediate resends from dashboard (within 5 seconds)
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
        # Lấy user từ request nếu đã đăng nhập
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
                # ✅ Create message with direction='agent' so frontend can display it
                raw_with_source = response_data.copy() if response_data else {}
                raw_with_source['source'] = 'agent'
                raw_with_source['agent_id'] = 'current_agent'  # In real app, get from authenticated user
                raw_with_source['sent_at'] = ts.isoformat()
                
                # Lưu fb_message_id vào raw để echo message có thể match duplicate
                if response_data and 'message_id' in response_data:
                    raw_with_source['fb_message_id'] = response_data.get('message_id')
                # Nếu message_id nằm trong nested object (facebook_response)
                elif response_data and isinstance(response_data.get('facebook_response'), dict):
                    fb_response = response_data.get('facebook_response', {})
                    if 'message_id' in fb_response:
                        raw_with_source['fb_message_id'] = fb_response.get('message_id')

                agent_msg = Message.objects.create(
                    session_id=session_id,
                    direction='out',  # ✅ Use 'out' direction to match bot messages
                    type='text',
                    text=text,
                    raw=raw_with_source,
                    ts=ts,
                )
                
                # Update conversation
                conversation.last_message_at = ts
                conversation.save(update_fields=['last_message_at'])
                
                # ✅ Broadcast agent message to WebSocket clients
                message_data = {
                    'id': str(agent_msg.id),
                    'session_id': session_id,
                    'direction': 'out',  # ✅ Use 'out' direction to match bot messages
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
                'error': 'Failed to send message to channel',
                'details': response_data,
            }, status=500)
    
    except Exception as e:
        # Catch any unexpected errors
        import traceback
        print(f"❌ Error in api_send: {e}")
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
        conversation.mode = mode
        
        # Set assignee if switching to human mode
        if mode == 'human' and not conversation.assignee:
            # In real app, get from authenticated user
            conversation.assignee = 'agent'
        
        conversation.save()
        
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
def api_messages(request):
    """
    Get messages for a conversation
    
    GET /api/messages?session_id=facebook:123&since=2024-01-01T00:00:00Z
    GET /api/messages?session_id=facebook:123&before=2024-01-01T00:00:00Z&limit=20
    """
    session_id = request.GET.get('session_id')
    since = request.GET.get('since')
    before = request.GET.get('before')  # ✅ New parameter for lazy loading
    limit = request.GET.get('limit', 100)  # ✅ Default 100, max 100
    
    if not session_id:
        return JsonResponse({
            'ok': False,
            'error': 'Missing session_id'
        }, status=400)
    
    # ✅ Validate limit
    try:
        limit = int(limit)
        if limit < 1 or limit > 100:
            limit = 100
    except (ValueError, TypeError):
        limit = 100
    
    messages = Message.objects.filter(session_id=session_id)
    
    # Filter by since if provided (for new messages)
    if since:
        since_dt = parse_iso(since)
        if since_dt:
            messages = messages.filter(ts__gt=since_dt)
    
    # ✅ Filter by before if provided (for loading older messages)
    if before:
        before_dt = parse_iso(before)
        if before_dt:
            messages = messages.filter(ts__lt=before_dt)
            # Order by descending for "before" queries to get most recent older messages
            messages = messages.order_by('-ts')[:limit]
            # Reverse to return in chronological order
            messages = list(reversed(messages))
        else:
            messages = messages.order_by('ts')[:limit]
    else:
        messages = messages.order_by('ts')[:limit]
    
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
                'raw': m.raw,  # ✅ Include raw field for source detection
                'ts': to_iso(m.ts),
            }
            for m in messages
        ],
        'count': len(messages),  # ✅ Return count for pagination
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
    Gán label cho conversation
    
    POST /api_dashboard/conversation/label/
    Body: {
        "session_id": "facebook:123",
        "labels": ["mua hàng", "sửa chữa"]  # hoặc string đơn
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
    
    # Chuyển labels thành list nếu là string
    if isinstance(labels, str):
        # Nếu là string, tách bằng dấu phẩy hoặc giữ nguyên
        if ',' in labels:
            labels = [l.strip() for l in labels.split(',') if l.strip()]
        else:
            labels = [labels] if labels else []
    elif not isinstance(labels, list):
        labels = []
    
    try:
        conversation = Conversation.objects.get(session_id=session_id)
        
        # Cập nhật tags
        conversation.tags = labels
        conversation.save(update_fields=['tags'])
        
        return JsonResponse({
            'ok': True,
            'session_id': session_id,
            'labels': labels,
            'message': 'Labels đã được cập nhật thành công'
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

def statistics(request):
    """
    Statistics page showing analytics and insights
    """
    # Check authentication
    if not request.user.is_authenticated:
        messages.info(request, 'Vui lòng đăng nhập để xem thống kê')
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
    
    # Recent conversations for table (last 20 conversations)
    # If date range filter is provided, filter by date range
    recent_conversations_query = Conversation.objects.all()
    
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
    
    recent_conversations = list(recent_conversations_query.order_by('-last_message_at')[:20])
    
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
        
        base_url = request.build_absolute_uri('/').rstrip('/')
        
        for conv in recent_conversations:
            # Get messages for this conversation
            session_messages = messages_by_session.get(conv.session_id, [])
            metadata = conv.metadata or {}
            
            # Customer name
            customer_name = ''
            if conv.channel == 'zalo':
                customer_name = (
                    metadata.get('user_name', '') or 
                    metadata.get('display_name', '') or 
                    metadata.get('customer_name', '') or 
                    metadata.get('name', '')
                )
            elif conv.channel == 'facebook':
                customer_name = (
                    metadata.get('customer_name', '') or 
                    metadata.get('name', '') or
                    metadata.get('user_name', '')
                )
                if not customer_name:
                    for msg in session_messages[:10]:
                        if msg.raw and isinstance(msg.raw, dict):
                            sender = msg.raw.get('sender', {})
                            if sender and isinstance(sender, dict):
                                customer_name = sender.get('name', '') or sender.get('first_name', '')
                                if customer_name:
                                    break
            else:
                customer_name = (
                    metadata.get('customer_name', '') or 
                    metadata.get('name', '') or
                    metadata.get('user_name', '')
                ) or 'Khách'
            
            # Customer phone
            customer_phone = (
                metadata.get('customer_phone', '') or 
                metadata.get('phone', '') or 
                metadata.get('phone_number', '') or
                metadata.get('mobile', '')
            )
            if not customer_phone:
                customer_phone = _extract_phone_from_messages(session_messages)
            
            # Customer needs
            customer_needs = _extract_customer_needs(session_messages)
            
            # Store location
            store_location = _extract_store_location(session_messages, metadata)
            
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
                'uid': conv.user_id,
                'date': date_str,
                'customer_name': customer_name,
                'customer_phone': customer_phone,
                'customer_needs': customer_needs,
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
        'mode_stats': mode_stats,
        'total_messages': total_messages,
        'new_messages': new_messages,
        'message_stats': message_stats,
        'active_conversations': active_conversations,
        'daily_stats': daily_stats,
        'top_assignees': top_assignees,
        'recent_conversations': recent_conversations_data,
    }
    
    return render(request, 'core/statistics.html', context)


def _extract_customer_needs(messages):
    """
    Trích xuất nhu cầu khách hàng từ tin nhắn
    Sử dụng model Label để lấy từ khóa phân loại
    """
    if not messages:
        return ''
    
    # Lấy các label đang active từ database, sắp xếp theo priority
    try:
        labels = Label.objects.filter(is_active=True).order_by('-priority', 'name')
    except:
        # Fallback nếu model chưa có hoặc chưa migrate
        labels = []
    
    # Tìm nhu cầu từ tin nhắn của khách hàng (direction='in')
    customer_messages = [msg for msg in messages if msg.direction == 'in' and msg.text]
    
    if not customer_messages:
        return ''
    
    # Tìm từ khóa trong tất cả tin nhắn của khách hàng (xem 5 tin nhắn đầu)
    all_customer_text = ' '.join([msg.text.lower() for msg in customer_messages[:5] if msg.text])
    
    # Nếu không có label trong database, dùng từ khóa mặc định
    if not labels:
        keywords = {
            'mua hàng': ['mua', 'muốn mua', 'cần mua', 'tìm mua', 'mua hàng', 'đặt mua', 'muốn đặt'],
            'sửa chữa': ['sửa', 'sửa chữa', 'bị hỏng', 'hư', 'lỗi', 'cần sửa', 'sửa máy', 'sửa điện thoại'],
            'bảo hành': ['bảo hành', 'đổi', 'đổi máy', 'warranty', 'đổi hàng', 'bảo hành máy'],
            'tồn kho': ['tồn kho', 'còn hàng', 'có hàng không', 'còn không', 'có sẵn', 'còn bán'],
        }
        
        detected_needs = []
        for need_type, need_keywords in keywords.items():
            for keyword in need_keywords:
                if keyword in all_customer_text:
                    if need_type not in detected_needs:
                        detected_needs.append(need_type)
                    break
    else:
        # Sử dụng label từ database
        detected_needs = []
        for label in labels:
            keywords = label.get_keywords_lower()
            for keyword in keywords:
                if keyword in all_customer_text:
                    if label.name not in detected_needs:
                        detected_needs.append(label.name)
                    break
    
    # Nếu có từ khóa "mua hàng", lấy tin nhắn đầy đủ chứa thông tin sản phẩm
    if 'mua hàng' in detected_needs or any('mua' in need.lower() for need in detected_needs):
        # Tìm tin nhắn có chứa thông tin sản phẩm (có từ "mua" và có tên sản phẩm)
        for msg in customer_messages[:5]:
            if msg.text and 'mua' in msg.text.lower():
                need_text = msg.text.strip()
                # Giới hạn độ dài
                if len(need_text) > 250:
                    need_text = need_text[:250] + '...'
                return need_text
    
    # Nếu có nhiều nhu cầu, kết hợp chúng
    if len(detected_needs) > 1:
        return ', '.join(detected_needs)
    
    # Nếu có một nhu cầu cụ thể, trả về nó
    if detected_needs:
        return detected_needs[0]
    
    # Nếu không tìm thấy từ khóa cụ thể, lấy tin nhắn đầu tiên (rút gọn)
    if customer_messages:
        first_msg = customer_messages[0].text.strip()
        if len(first_msg) > 150:
            return first_msg[:150] + '...'
        return first_msg
    
    return ''


def _extract_phone_from_messages(messages):
    """
    Trích xuất số điện thoại từ tin nhắn
    """
    if not messages:
        return ''
    
    # Pattern để tìm số điện thoại Việt Nam (10 số, bắt đầu bằng 0 hoặc +84)
    phone_patterns = [
        r'0\d{9}',  # 0xxxxxxxxx
        r'\+84\d{9}',  # +84xxxxxxxxx
        r'84\d{9}',  # 84xxxxxxxxx
    ]
    
    # Tìm trong tin nhắn của khách hàng (direction='in')
    customer_messages = [msg for msg in messages if msg.direction == 'in' and msg.text]
    
    for msg in customer_messages[:10]:  # Xem 10 tin nhắn đầu
        if msg.text:
            text = msg.text.strip()
            # Thử các pattern
            for pattern in phone_patterns:
                matches = re.findall(pattern, text)
                if matches:
                    # Lấy số đầu tiên tìm được
                    phone = matches[0]
                    # Chuẩn hóa: nếu bắt đầu bằng +84 hoặc 84, chuyển về 0
                    if phone.startswith('+84'):
                        phone = '0' + phone[3:]
                    elif phone.startswith('84') and len(phone) == 11:
                        phone = '0' + phone[2:]
                    # Kiểm tra độ dài hợp lệ (10 số)
                    if len(phone) == 10 and phone.startswith('0'):
                        return phone
    
    return ''


def _extract_store_location(messages, metadata):
    """
    Trích xuất cửa hàng đặt lịch từ tin nhắn hoặc metadata
    """
    # Kiểm tra metadata trước
    if metadata and isinstance(metadata, dict):
        store = metadata.get('store') or metadata.get('store_location') or metadata.get('cua_hang')
        if store:
            return store
    
    # Tìm trong tin nhắn
    if messages:
        store_keywords = ['cầu giấy', 'thái hà', 'hà nội', 'hồ chí minh', 'đà nẵng', 'cà mau', 'cửa hàng']
        for msg in messages:
            if msg.text:
                text_lower = msg.text.lower()
                for keyword in store_keywords:
                    if keyword in text_lower:
                        # Tìm từ khóa và lấy context xung quanh
                        idx = text_lower.find(keyword)
                        start = max(0, idx - 20)
                        end = min(len(msg.text), idx + len(keyword) + 20)
                        return msg.text[start:end].strip()
    
    return ''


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
    channel = request.GET.get('channel', '')
    mode = request.GET.get('mode', '')
    days = request.GET.get('days', '')
    
    # Query conversations
    conversations = Conversation.objects.all().order_by('-last_message_at')
    
    if channel:
        conversations = conversations.filter(channel=channel)
    if mode:
        conversations = conversations.filter(mode=mode)
    if days:
        start_date = timezone.now() - timedelta(days=int(days))
        conversations = conversations.filter(created_at__gte=start_date)
    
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
    messages = Message.objects.filter(session_id__in=session_ids).order_by('session_id', 'ts')
    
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
    Export conversations to Excel file theo session (theo nguyên đoạn chat)
    Format: UID, Ngày tháng, Tên KH, Số điện thoại KH, Nhu cầu KH, Cửa hàng đặt lịch, Ghi chú/Label, Link đoạn chat
    """
    # Check authentication
    if not request.user.is_authenticated:
        messages.error(request, 'Vui lòng đăng nhập để xuất dữ liệu')
        return redirect('/')
    
    if not EXCEL_AVAILABLE:
        messages.error(request, 'Không thể xuất file Excel. Vui lòng cài đặt openpyxl.')
        return redirect('statistics')
    
    # Get filter params
    channel = request.GET.get('channel', '')
    mode = request.GET.get('mode', '')
    days = request.GET.get('days', '')
    
    # Query conversations
    conversations = Conversation.objects.all().order_by('-last_message_at')
    
    if channel:
        conversations = conversations.filter(channel=channel)
    if mode:
        conversations = conversations.filter(mode=mode)
    if days:
        start_date = timezone.now() - timedelta(days=int(days))
        conversations = conversations.filter(created_at__gte=start_date)
    
    # Get base URL for chat links
    # Ưu tiên lấy từ request để có domain chính xác
    base_url = request.build_absolute_uri('/').rstrip('/')
    
    # Nếu request không có domain đầy đủ, thử lấy từ Site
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
    
    # Headers theo mẫu
    headers = ['UID', 'Ngày tháng', 'Tên KH', 'Số điện thoại KH', 'Nhu cầu KH', 'Cửa hàng đặt lịch', 'Ghi chú', 'Link đoạn chat']
    for col, header in enumerate(headers, 1):
        cell = ws.cell(row=1, column=col, value=header)
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = header_alignment
    
    # Lấy tất cả messages cho các conversations (để trích xuất nhu cầu)
    session_ids = [conv.session_id for conv in conversations]
    all_messages = Message.objects.filter(session_id__in=session_ids).order_by('session_id', 'ts')
    
    # Group messages by session_id
    messages_by_session = {}
    for msg in all_messages:
        if msg.session_id not in messages_by_session:
            messages_by_session[msg.session_id] = []
        messages_by_session[msg.session_id].append(msg)
    
    # Data rows
    for row, conv in enumerate(conversations, 2):
        # UID (user_id)
        ws.cell(row=row, column=1, value=conv.user_id)
        
        # Ngày tháng (ngày tạo hoặc ngày tin nhắn cuối)
        date_value = conv.created_at if conv.created_at else conv.last_message_at
        ws.cell(row=row, column=2, value=date_value.strftime('%Y-%m-%d') if date_value else '')
        
        # Tên KH (từ metadata - hỗ trợ cả Zalo và Facebook)
        metadata = conv.metadata or {}
        customer_name = ''
        
        # Zalo: user_name, display_name (Zalo luôn có tên)
        if conv.channel == 'zalo':
            customer_name = (
                metadata.get('user_name', '') or 
                metadata.get('display_name', '') or 
                metadata.get('customer_name', '') or 
                metadata.get('name', '')
            )
        # Facebook: customer_name, name, hoặc từ raw data (Facebook luôn có tên)
        elif conv.channel == 'facebook':
            customer_name = (
                metadata.get('customer_name', '') or 
                metadata.get('name', '') or
                metadata.get('user_name', '')
            )
            # Nếu không có trong metadata, thử lấy từ raw data của messages
            if not customer_name:
                session_messages = messages_by_session.get(conv.session_id, [])
                for msg in session_messages[:10]:  # Xem 10 tin nhắn đầu
                    if msg.raw and isinstance(msg.raw, dict):
                        # Facebook có thể có sender info trong raw
                        sender = msg.raw.get('sender', {})
                        if sender and isinstance(sender, dict):
                            customer_name = sender.get('name', '') or sender.get('first_name', '')
                            if customer_name:
                                break
        # Web hoặc channel khác: nếu không có tên thì ghi "Khách"
        else:
            customer_name = (
                metadata.get('customer_name', '') or 
                metadata.get('name', '') or
                metadata.get('user_name', '')
            )
            # Nếu không có tên, ghi "Khách"
            if not customer_name:
                customer_name = 'Khách'
        
        ws.cell(row=row, column=3, value=customer_name)
        
        # Số điện thoại KH (từ metadata hoặc trích xuất từ tin nhắn)
        customer_phone = (
            metadata.get('customer_phone', '') or 
            metadata.get('phone', '') or 
            metadata.get('phone_number', '') or
            metadata.get('mobile', '')
        )
        
        # Nếu không có trong metadata, thử trích xuất từ tin nhắn
        if not customer_phone:
            session_messages = messages_by_session.get(conv.session_id, [])
            customer_phone = _extract_phone_from_messages(session_messages)
        
        ws.cell(row=row, column=4, value=customer_phone)
        
        # Nhu cầu KH (trích xuất từ tin nhắn)
        session_messages = messages_by_session.get(conv.session_id, [])
        customer_needs = _extract_customer_needs(session_messages)
        ws.cell(row=row, column=5, value=customer_needs)
        
        # Cửa hàng đặt lịch (từ metadata hoặc tin nhắn)
        store_location = _extract_store_location(session_messages, metadata)
        ws.cell(row=row, column=6, value=store_location)
        
        # Ghi chú/Label (từ tags hoặc metadata)
        labels = conv.tags or []
        if isinstance(labels, list):
            label_text = ', '.join([str(l) for l in labels if l])
        else:
            label_text = str(labels) if labels else ''
        # Cũng kiểm tra metadata cho label
        if not label_text and metadata:
            label_text = metadata.get('label', '') or metadata.get('labels', '')
        ws.cell(row=row, column=7, value=label_text)
        
        # Link đoạn chat
        # Format đúng: {base_url}/c/{session_id}
        # Ví dụ: https://chat.mobilecity.vn/c/zalo:4356876101867821613
        chat_link = f"{base_url}/c/{conv.session_id}"
        cell = ws.cell(row=row, column=8, value=chat_link)
        cell.hyperlink = chat_link
        cell.style = "Hyperlink"
    
    # Adjust column widths
    ws.column_dimensions['A'].width = 20  # UID
    ws.column_dimensions['B'].width = 12  # Ngày tháng
    ws.column_dimensions['C'].width = 25  # Tên KH
    ws.column_dimensions['D'].width = 18  # Số điện thoại KH
    ws.column_dimensions['E'].width = 50  # Nhu cầu KH
    ws.column_dimensions['F'].width = 25  # Cửa hàng đặt lịch
    ws.column_dimensions['G'].width = 20  # Ghi chú
    ws.column_dimensions['H'].width = 60  # Link đoạn chat
    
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
                messages_qs = Message.objects.filter(
                    session_id=session_id,
                    ts__gt=last_check
                ).order_by('ts')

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
                "name": "Mua hàng",
                "description": "Khách hàng muốn mua sản phẩm",
                "keywords": ["mua", "muốn mua"],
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
    Response: {"ok": true, "session_id": "web:user123", "labels": ["Mua hàng", "Tư vấn"]}
    
    POST /api_dashboard/conversation/labels/
    Body: {"session_id": "web:user123", "labels": ["Mua hàng", "Tư vấn"]}
    Response: {"ok": true, "session_id": "web:user123", "labels": ["Mua hàng", "Tư vấn"]}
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
    Body: {"session_id": "web:user123", "label": "Mua hàng"}
    Response: {"ok": true, "session_id": "web:user123", "labels": ["Mua hàng", "Tư vấn"]}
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
    Body: {"session_id": "web:user123", "label": "Mua hàng"}
    Response: {"ok": true, "session_id": "web:user123", "labels": ["Tư vấn"]}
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
    Bot settings page - cho phép cấu hình prompt và upload documents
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
    API endpoint để lưu prompt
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
            'message': 'Đã lưu prompt thành công'
        })
    except Exception as e:
        return JsonResponse({'ok': False, 'error': str(e)}, status=400)


@require_http_methods(["POST"])
@login_required
@csrf_protect
def api_bot_upload_document(request):
    """
    API endpoint để upload document/file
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
            return JsonResponse({'ok': False, 'error': 'Cần upload file hoặc cung cấp link'}, status=400)
        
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
            'message': 'Đã thêm document thành công'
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
    API endpoint để xóa document
    """
    try:
        document = BotDocument.objects.get(id=document_id)
        document.delete()
        return JsonResponse({'ok': True, 'message': 'Đã xóa document thành công'})
    except BotDocument.DoesNotExist:
        return JsonResponse({'ok': False, 'error': 'Document not found'}, status=404)
    except Exception as e:
        return JsonResponse({'ok': False, 'error': str(e)}, status=400)


@csrf_exempt
@require_http_methods(["POST"])
def flowise_webhook(request):
    """
    Webhook endpoint để nhận dữ liệu từ Flowise
    
    POST /flowise/webhook/
    
    Request body từ Flowise (format mới):
    {
        "chat_id": "df4c07b9-a8af-4038-80d7-905aaf099a1c",
        "ten_khach_hang": "Nguyễn Văn A",
        "so_dien_thoai": "0912345678",
        "nhu_cau_khach_hang": "mua_hang",
        "cua_hang": "Cầu Giấy"
    }
    
    Hoặc format cũ (vẫn hỗ trợ):
    {
        "chat_id": "facebook:1234567890",
        "ho_ten": "Nguyễn Văn A",
        "sdt": "0912345678",
        "intent_khang_hang": "mua_hang"
    }
    
    Lưu ý: Nhu cầu khách hàng được lưu thành list trong metadata['nhu_cau_khach_hang_list'].
    Khi có nhu cầu mới, sẽ được thêm vào list (không ghi đè, tránh duplicate).
    
    Response:
    {
        "ok": true,
        "message": "Đã cập nhật thông tin khách hàng thành công",
        "conversation_created": true/false,
        "updated_data": {
            "ten_khach_hang": "...",
            "so_dien_thoai": "...",
            "nhu_cau_khach_hang": "mua_hang",  // Nhu cầu mới nhất
            "nhu_cau_khach_hang_list": ["mua_hang", "sua_chua"],  // Danh sách đầy đủ
            "cua_hang": "..."
        }
    }
    """
    try:
        # Parse JSON body
        try:
            data = json.loads(request.body.decode('utf-8'))
            print('📥 Flowise webhook data:', data)
        except json.JSONDecodeError as e:
            return JsonResponse({
                'ok': False,
                'error': 'Invalid JSON format'
            }, status=400)
        
        # Lấy các trường dữ liệu (hỗ trợ cả format mới và cũ)
        chat_id = data.get('chat_id')
        
        # Format mới
        ten_khach_hang = data.get('ten_khach_hang')
        so_dien_thoai = data.get('so_dien_thoai')
        nhu_cau_khach_hang = data.get('nhu_cau_khach_hang')
        cua_hang = data.get('cua_hang')
        
        # Format cũ (fallback)
        ho_ten = data.get('ho_ten') or ten_khach_hang
        sdt = data.get('sdt') or so_dien_thoai
        intent_khang_hang = data.get('intent_khang_hang') or nhu_cau_khach_hang
        
        # Validate chat_id (bắt buộc)
        if not chat_id:
            return JsonResponse({
                'ok': False,
                'error': 'Missing required field: chat_id'
            }, status=400)
        
        # Tìm Conversation theo chat_id
        # chat_id có thể là: session_id, user_id, hoặc chat_id trong metadata
        conversation = None
        conversation_created = False
        
        # 1. Thử tìm theo session_id trước
        try:
            conversation = Conversation.objects.get(session_id=chat_id)
        except Conversation.DoesNotExist:
            pass
        
        # 2. Nếu không tìm thấy, thử tìm theo user_id trong các channel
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
        
        # 3. Nếu vẫn không tìm thấy, thử tìm trong metadata (chat_id từ Flowise)
        if not conversation:
            conversations = Conversation.objects.filter(
                metadata__chat_id=chat_id
            )
            if conversations.exists():
                conversation = conversations.first()
        
        # 4. Nếu vẫn không tìm thấy, TẠO MỚI conversation
        if not conversation:
            # Detect channel từ chat_id format
            channel = 'web'  # Mặc định
            user_id = chat_id
            
            # Nếu chat_id có format "channel:user_id", extract channel
            if ':' in chat_id:
                parts = chat_id.split(':', 1)
                if parts[0] in ['facebook', 'zalo', 'web']:
                    channel = parts[0]
                    user_id = parts[1] if len(parts) > 1 else chat_id
            
            # Tạo conversation mới
            conversation = Conversation.objects.create(
                session_id=chat_id,
                channel=channel,
                user_id=user_id,
                mode='bot'
            )
            conversation_created = True
            print(f"✅ Đã tạo conversation mới: {conversation.session_id} (channel: {channel})")
        
        # Cập nhật metadata của Conversation
        metadata = conversation.metadata or {}
        
        # Cập nhật thông tin khách hàng (hỗ trợ cả format mới và cũ)
        # Tên khách hàng
        if ho_ten and ho_ten != 'Chưa cung cấp':
            metadata['ho_ten'] = ho_ten
            metadata['customer_name'] = ho_ten
            metadata['ten_khach_hang'] = ho_ten  # Format mới
        
        # Số điện thoại
        if sdt and sdt != 'Chưa cung cấp':
            metadata['sdt'] = sdt
            metadata['phone'] = sdt
            metadata['phone_number'] = sdt
            metadata['so_dien_thoai'] = sdt  # Format mới
        
        # Nhu cầu/Intent - Lưu thành list để có thể thêm nhiều nhu cầu
        if intent_khang_hang and intent_khang_hang != 'Chưa cung cấp':
            # Khởi tạo list nhu cầu nếu chưa có
            if 'nhu_cau_khach_hang_list' not in metadata:
                metadata['nhu_cau_khach_hang_list'] = []
            
            # Chuyển đổi từ string sang list nếu đã có dữ liệu cũ (backward compatible)
            if not isinstance(metadata['nhu_cau_khach_hang_list'], list):
                old_value = metadata['nhu_cau_khach_hang_list']
                metadata['nhu_cau_khach_hang_list'] = [old_value] if old_value else []
            
            # Thêm nhu cầu mới vào list nếu chưa có (tránh duplicate)
            if intent_khang_hang not in metadata['nhu_cau_khach_hang_list']:
                metadata['nhu_cau_khach_hang_list'].append(intent_khang_hang)
            
            # Giữ các trường cũ để backward compatible (lấy nhu cầu mới nhất)
            metadata['intent_khang_hang'] = intent_khang_hang
            metadata['intent'] = intent_khang_hang
            metadata['customer_intent'] = intent_khang_hang
            metadata['nhu_cau_khach_hang'] = intent_khang_hang  # Format mới (nhu cầu mới nhất)
        
        # Cửa hàng
        if cua_hang and cua_hang != 'Chưa xác định':
            metadata['cua_hang'] = cua_hang
            metadata['store'] = cua_hang
            metadata['store_location'] = cua_hang
        
        # Lưu chat_id trong metadata để dễ tìm sau này
        metadata['chat_id'] = chat_id
        
        # Thêm thông tin về nguồn và thời gian cập nhật
        metadata['flowise_webhook_updated_at'] = timezone.now().isoformat()
        metadata['flowise_webhook_source'] = 'flowise_callback'
        
        # Lưu lại metadata
        conversation.metadata = metadata
        conversation.save(update_fields=['metadata'])
        
        # Log thông tin
        nhu_cau_list = metadata.get('nhu_cau_khach_hang_list', [])
        nhu_cau_display = ', '.join(nhu_cau_list) if nhu_cau_list else (intent_khang_hang or nhu_cau_khach_hang or 'Chưa có')
        
        print(f"✅ Flowise webhook: Đã {'tạo mới' if conversation_created else 'cập nhật'} conversation {conversation.session_id}")
        print(f"   - Họ tên: {ho_ten or ten_khach_hang}")
        print(f"   - SĐT: {sdt or so_dien_thoai}")
        print(f"   - Nhu cầu (mới): {intent_khang_hang or nhu_cau_khach_hang}")
        print(f"   - Danh sách nhu cầu: {nhu_cau_list}")
        print(f"   - Cửa hàng: {cua_hang}")
        
        return JsonResponse({
            'ok': True,
            'message': f'Đã {"tạo mới" if conversation_created else "cập nhật"} thông tin khách hàng thành công',
            'conversation_id': str(conversation.id),
            'session_id': conversation.session_id,
            'conversation_created': conversation_created,
            'updated_data': {
                'ten_khach_hang': ho_ten or ten_khach_hang,
                'so_dien_thoai': sdt or so_dien_thoai,
                'nhu_cau_khach_hang': intent_khang_hang or nhu_cau_khach_hang,  # Nhu cầu mới nhất
                'nhu_cau_khach_hang_list': nhu_cau_list,  # Danh sách đầy đủ
                'cua_hang': cua_hang
            }
        })
        
    except Exception as e:
        import traceback
        error_msg = f"Error processing Flowise webhook: {str(e)}"
        print(f"❌ {error_msg}")
        print(traceback.format_exc())
        return JsonResponse({
            'ok': False,
            'error': error_msg
        }, status=500)