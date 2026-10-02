"""
Zalo Integration Views
Handles OAuth callbacks and webhook endpoints
"""
import json
import builtins
import hmac
import hashlib
import requests
import logging
from core.company_scope import bind_conversation_company
from uuid import UUID
from datetime import datetime
from urllib.parse import urlparse
from django.http import JsonResponse, HttpResponse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_http_methods
from django.contrib.auth.decorators import login_required
from django.shortcuts import render, redirect
from django.contrib import messages
from django.urls import reverse
from django.utils import timezone
from django.conf import settings
from django.db.models import Q

from core.flowise_utils import format_flowise_message, strip_markdown
from core.network_security import build_flowise_prediction_url, validate_outbound_url
from core.zalo_models import ZaloOfficialAccount
from core.zalo_oauth import ZaloOAuthClient, create_or_update_oa_from_oauth
from core.models import Conversation, Message, FlowiseLog
from core.flowise_log_utils import save_flowise_log
from core.external_integrations import get_company_flowise_config
from core.kpi import mark_conversation_escalated
from core.decorators import rate_limit
from core.connection_permissions import scoped_zalo_oas
from core.views import sync_broadcast_message_to_websocket

logger = logging.getLogger(__name__)


def _debug_print(*args, **kwargs):
    if settings.DEBUG:
        builtins.print(*args, **kwargs)


print = _debug_print  # noqa: A001


# Reuse local helper to extract tool calls from Flowise response
def _collect_used_tools(payload):
    tools = []

    def walk(node):
        if isinstance(node, dict):
            if isinstance(node.get('usedTools'), list):
                tools.extend(node['usedTools'])
            if isinstance(node.get('calledTools'), list):
                tools.extend(node['calledTools'])
            if isinstance(node.get('tool_calls'), list):
                for call in node['tool_calls']:
                    tools.append({
                        'tool': call.get('name'),
                        'toolInput': call.get('args'),
                        'toolOutput': call.get('output') or call.get('result'),
                    })
            for value in node.values():
                walk(value)
        elif isinstance(node, list):
            for item in node:
                walk(item)

    walk(payload)
    return tools


def _is_truthy_flag(value):
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    if isinstance(value, str):
        return value.strip().lower() in {'true', '1', 'yes', 'y', 'on'}
    return False


def _is_stop_bot_enabled(conversation, refresh=False):
    if refresh:
        conversation.refresh_from_db(fields=['metadata'])
    metadata = conversation.metadata if isinstance(conversation.metadata, dict) else {}
    return _is_truthy_flag(metadata.get('stop_bot'))


def _build_stop_bot_handoff_reply(session_id, msg_id='', customer_context=None):
    customer_context = customer_context or {}
    name = (customer_context.get('name') or '').strip()
    phone = (customer_context.get('phone') or '').strip()
    hotline = getattr(settings, 'CUSTOMER_SUPPORT_HOTLINE', '096.123.9797')

    if name:
        greeting = f"Dạ anh/chị {name} ạ,"
    else:
        greeting = "Dạ anh/chị ạ,"

    contact_line = (
        f"Nhân viên sẽ liên hệ lại qua số {phone} trong thời gian sớm nhất."
        if phone
        else "Nhân viên sẽ chủ động liên hệ lại trong thời gian sớm nhất."
    )

    templates = [
        (
            f"{greeting} em đã ghi nhận yêu cầu và chuyển ngay cho nhân viên phụ trách.\n\n"
            f"{contact_line}\n"
            f"Nếu cần hỗ trợ nhanh, anh/chị vui lòng gọi hotline {hotline}."
        ),
        (
            f"{greeting} nội dung của anh/chị cần nhân viên chuyên trách hỗ trợ trực tiếp.\n\n"
            f"Em đã tạo phiếu chuyển xử lý cho đội ngũ tư vấn/kỹ thuật.\n"
            f"{contact_line}"
        ),
        (
            f"{greeting} em đã chuyển thông tin sang bộ phận chăm sóc khách hàng để xử lý ngay.\n\n"
            f"{contact_line}\n"
            f"Anh/chị cũng có thể gọi {hotline} để được hỗ trợ tức thì."
        ),
        (
            f"{greeting} yêu cầu này cần nhân viên chuyên môn hỗ trợ trực tiếp.\n\n"
            f"Em đã chuyển thông tin sang bộ phận phụ trách.\n"
            f"{contact_line}"
        ),
        (
            f"{greeting} em đã tiếp nhận và chuyển ca cho nhân viên kỹ thuật/tư vấn ngay.\n\n"
            f"{contact_line}\n"
            f"Anh/chị cần gấp có thể liên hệ hotline {hotline}."
        ),
        (
            f"{greeting} để hỗ trợ chính xác nhất, em đã chuyển nội dung cho nhân viên xử lý.\n\n"
            f"{contact_line}\n"
            f"Hotline hỗ trợ nhanh: {hotline}."
        ),
        (
            f"{greeting} em đã tạo yêu cầu hỗ trợ và bàn giao cho đội ngũ chuyên trách.\n\n"
            f"{contact_line}"
        ),
        (
            f"{greeting} phần này em xin phép chuyển cho nhân viên phụ trách xử lý ngay.\n\n"
            f"{contact_line}\n"
            f"Nếu thuận tiện, anh/chị vui lòng gọi {hotline} để được hỗ trợ nhanh hơn."
        ),
        (
            f"{greeting} em đã chuyển thông tin sang nhân viên chăm sóc khách hàng để theo dõi và hỗ trợ.\n\n"
            f"{contact_line}"
        ),
    ]

    # Chọn template theo từng tin nhắn để tránh lặp y hệt trong cùng một session.
    selector_key = f"{session_id}:{msg_id or timezone.now().isoformat()}"
    idx = int(hashlib.sha256(selector_key.encode('utf-8')).hexdigest(), 16) % len(templates)
    return templates[idx], idx


def _send_stop_bot_handoff_reply(oa, conversation, user_id, msg_id, customer_context=None):
    """
    Send fixed handoff response when stop_bot is enabled.
    """
    session_id = conversation.session_id
    metadata = conversation.metadata if isinstance(conversation.metadata, dict) else {}
    intent_event = metadata.get('intent_event') if isinstance(metadata.get('intent_event'), dict) else {}
    intent_type = intent_event.get('event_type') or 'N/A'
    reply_text, template_index = _build_stop_bot_handoff_reply(session_id, msg_id, customer_context)

    existing = Message.objects.filter(
        session_id=session_id,
        direction='out',
        raw__source='stop-bot-handoff',
        raw__original_msg_id=msg_id
    ).first()
    if existing:
        logger.info(f"⚠️ Duplicate stop-bot handoff reply detected, skipping msg_id={msg_id}")
        print(f"⚠️ Duplicate stop-bot handoff reply detected, skipping msg_id={msg_id}")
        return True

    send_result = oa.send_text_message(user_id, reply_text)
    if not send_result.get('success'):
        logger.error(f"❌ Failed to send stop-bot handoff reply: {send_result.get('error')}")
        print(f"❌ Failed to send stop-bot handoff reply: {send_result}")
        return False

    bot_reply_msg = Message.objects.create(
        session_id=session_id,
        direction='out',
        type='text',
        text=reply_text,
        raw={
            'source': 'stop-bot-handoff',
            'oa_id': oa.oa_id,
            'zalo_response': send_result,
            'original_msg_id': msg_id,
            'stop_bot': True,
            'template_index': template_index,
        },
        ts=timezone.now()
    )
    mark_conversation_escalated(
        conversation,
        reason='stop_bot_handoff',
        source='zalo_stop_bot',
        actor_type='bot',
        metadata={
            'message_id': str(bot_reply_msg.id),
            'original_msg_id': msg_id,
            'intent': intent_type,
            'template_index': template_index,
        },
    )

    try:
        bot_message_data = {
            'id': str(bot_reply_msg.id),
            'session_id': session_id,
            'direction': 'out',
            'type': 'text',
            'text': reply_text,
            'raw': bot_reply_msg.raw,
            'ts': bot_reply_msg.ts.isoformat(),
            'created_at': bot_reply_msg.created_at.isoformat(),
        }
        sync_broadcast_message_to_websocket(session_id, bot_message_data)
    except Exception as e:
        logger.warning(f"⚠️ Failed to broadcast stop-bot handoff reply: {str(e)}")
        print(f"⚠️ Failed to broadcast stop-bot handoff reply: {str(e)}")

    logger.info(f"✅ Sent stop-bot handoff reply for session {session_id}")
    print(
        f"🧭 Reply source=template (stop_bot=True) session={session_id} "
        f"intent={intent_type} template_index={template_index}"
    )
    return True


def _is_auto_reply_stopped(conversation):
    """
    Re-check latest conversation mode before sending auto-reply.
    """
    try:
        conversation.refresh_from_db(fields=['mode'])

        if conversation.mode != 'bot':
            logger.info(f"🛑 Auto-reply skipped for {conversation.session_id}: mode={conversation.mode}")
            print(f"🛑 Auto-reply skipped for {conversation.session_id}: mode={conversation.mode}")
            return True
    except Exception as e:
        logger.warning(f"⚠️ Failed to re-check conversation mode before auto-reply: {str(e)}")
        print(f"⚠️ Failed to re-check conversation mode before auto-reply: {str(e)}")

    return False


# ============================================================================
# Zalo Messages View
# ============================================================================

@login_required
@require_http_methods(["GET"])
def zalo_messages(request):
    """
    View to display Zalo conversations and messages
    URL: /zalo/messages/
    """
    from django.core.paginator import Paginator
    from django.db.models import Max
    from core.models import Conversation, Message
    
    # Get query parameters
    query = request.GET.get('q', '').strip()
    oa_id_filter = request.GET.get('oa_id', '').strip()
    page_num = request.GET.get('page', 1)
    
    accessible_oas = scoped_zalo_oas(request.user, action='view', active=True)
    accessible_oa_ids = list(accessible_oas.values_list('oa_id', flat=True))

    conversations = Conversation.objects.filter(channel='zalo')
    if accessible_oa_ids:
        conversations = conversations.filter(metadata__oa_id__in=accessible_oa_ids)
    else:
        conversations = conversations.none()
    conversations = conversations.order_by('-last_message_at')
    
    # Search filter
    if query:
        conversations = conversations.filter(
            Q(session_id__icontains=query) |
            Q(user_id__icontains=query) |
            Q(metadata__oa_name__icontains=query)
        )
    
    # Filter by OA ID
    if oa_id_filter:
        if oa_id_filter not in accessible_oa_ids:
            conversations = conversations.none()
        else:
            conversations = conversations.filter(metadata__oa_id=oa_id_filter)
    
    # Get latest message for each conversation
    for conv in conversations:
        latest_msg = Message.objects.filter(session_id=conv.session_id).order_by('-ts').first()
        conv.latest_message = latest_msg
        conv.message_count = Message.objects.filter(session_id=conv.session_id).count()
        
        # Ensure metadata is a dict (not None)
        if conv.metadata is None:
            conv.metadata = {}
    
    # Paginate
    paginator = Paginator(conversations, 20)
    page_obj = paginator.get_page(page_num)
    
    zalo_oas = accessible_oas.order_by('-created_at')
    
    # Get stats
    total_conversations = conversations.count()
    total_messages = Message.objects.filter(
        session_id__in=conversations.values_list('session_id', flat=True)
    ).count()
    
    context = {
        'page_obj': page_obj,
        'query': query,
        'oa_id_filter': oa_id_filter,
        'zalo_oas': zalo_oas,
        'total_conversations': total_conversations,
        'total_messages': total_messages,
    }
    
    return render(request, 'core/zalo_messages.html', context)


@login_required
@require_http_methods(["POST"])
def zalo_sync_profiles(request):
    """
    Đồng bộ user profiles cho tất cả conversations
    POST /zalo/sync-profiles/
    """
    # Cho phép gọi từ frontend (có CSRF token)
    # Không yêu cầu login nếu có CSRF token hợp lệ
    
    try:
        from core.models import Conversation
        from core.zalo_views import get_zalo_user_profile
        
        accessible_oas = scoped_zalo_oas(request.user, action='view', active=True)
        accessible_oa_ids = list(accessible_oas.values_list('oa_id', flat=True))

        # Lấy tất cả Zalo conversations chưa có profile trong phạm vi OA được phép
        conversations = Conversation.objects.filter(channel='zalo')
        if accessible_oa_ids:
            conversations = conversations.filter(metadata__oa_id__in=accessible_oa_ids)
        else:
            conversations = conversations.none()
        conversations = conversations.exclude(
            metadata__user_avatar__isnull=False,
            metadata__user_name__isnull=False
        )[:50]  # Giới hạn 50 conversations để tránh timeout
        
        updated = 0
        failed = 0
        
        for conv in conversations:
            # Lấy OA từ metadata
            oa_id = conv.metadata.get('oa_id') if conv.metadata else None
            if not oa_id:
                continue
            
            try:
                oa = accessible_oas.get(oa_id=oa_id)
            except ZaloOfficialAccount.DoesNotExist:
                continue
            
            user_id = conv.user_id
            if not user_id:
                continue
            
            # Kiểm tra xem đã có profile chưa
            metadata = conv.metadata or {}
            if metadata.get('user_avatar') and metadata.get('user_name'):
                continue  # Đã có profile, bỏ qua
            
            # Lấy profile từ Zalo API
            try:
                user_profile = get_zalo_user_profile(oa, user_id)
                if user_profile:
                    avatar = user_profile.get('avatar') or user_profile.get('avatar_url') or ''
                    name = user_profile.get('display_name') or user_profile.get('user_name') or user_profile.get('name') or ''
                    
                    if avatar or name:
                        metadata.update({
                            'user_avatar': avatar,
                            'user_name': name,
                        })
                        conv.metadata = metadata
                        conv.save()
                        updated += 1
                else:
                    failed += 1
            except Exception as e:
                logger.warning(f"Error getting profile for {user_id}: {str(e)}")
                failed += 1
        
        return JsonResponse({
            'success': True,
            'message': f'Đồng bộ profile thành công: {updated} cập nhật, {failed} lỗi',
            'data': {
                'updated': updated,
                'failed': failed,
                'total': len(conversations)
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
def zalo_sync_user_list(request):
    """
    Đồng bộ danh sách user từ Zalo API và tạo conversations
    POST /zalo/sync-user-list/
    Body: {"oa_id": "optional", "offset": 0, "count": 50}
    """
    # Cho phép gọi từ frontend (có CSRF token)
    # Không yêu cầu login nếu có CSRF token hợp lệ
    
    try:
        import json
        data = json.loads(request.body) if request.body else {}
        
        oa_id = data.get('oa_id')
        offset = data.get('offset', 0)
        count = min(data.get('count', 50), 50)
        
        oa_qs = scoped_zalo_oas(request.user, action='view', active=True)
        if oa_id:
            oa = oa_qs.filter(oa_id=oa_id).first()
            if not oa:
                return JsonResponse({'error': 'OA not found'}, status=404)
        else:
            oa_count = oa_qs.count()
            if oa_count == 0:
                return JsonResponse({'error': 'No active OA found'}, status=404)
            if oa_count > 1:
                return JsonResponse({'error': 'oa_id is required when multiple active OAs are configured'}, status=400)
            oa = oa_qs.first()
        
        # Get user list from Zalo API directly
        token = oa.get_valid_token()
        if not token:
            return JsonResponse({'error': 'No valid access token'}, status=500)
        
        # Prepare request data
        data_params = {
            'offset': offset,
            'count': count,
            'is_follower': 'true',
            'last_interaction_period': 'L30D'
        }
        
        try:
            logger.info(f"🔍 Calling Zalo API V3: /v3.0/oa/user/getlist, params={data_params}")
            
            api_response = requests.get(
                'https://openapi.zalo.me/v3.0/oa/user/getlist',
                params={'data': json.dumps(data_params)},
                headers={'access_token': token},
                timeout=10
            )
            
            logger.info(f"📡 Zalo API response: status={api_response.status_code}")
            
            if api_response.status_code != 200:
                logger.error(f"❌ HTTP error: {api_response.status_code}, response: {api_response.text[:200]}")
                return JsonResponse({
                    'success': False,
                    'error': f'Zalo API error: {api_response.status_code}',
                    'response': api_response.text[:200]
                }, status=500)
            
            api_data = api_response.json()
            logger.info(f"📋 Response: error={api_data.get('error')}, message={api_data.get('message', 'N/A')}")
            
            if api_data.get('error') != 0:
                error_msg = api_data.get('message', 'Unknown error')
                error_code = api_data.get('error', 'N/A')
                logger.warning(f"⚠️ Zalo API error: {error_msg} (code: {error_code})")
                
                # Nếu lỗi về quyền, thêm thông báo rõ ràng
                if error_code == -240 or 'permission' in error_msg.lower() or 'quyền' in error_msg.lower():
                    error_msg += ' (Cần quyền "Quản lý thông tin người dùng" trên Zalo Developer Console)'
                
                return JsonResponse({
                    'success': False,
                    'error': f'Zalo API error: {error_msg} (code: {error_code})'
                }, status=500)
            
            users_data = api_data.get('data', {})
            users = users_data.get('users', [])
            
        except Exception as e:
            logger.error(f"Error calling Zalo API: {str(e)}", exc_info=True)
            return JsonResponse({
                'success': False,
                'error': f'Error calling Zalo API: {str(e)}'
            }, status=500)
        
        # Create or update conversations for each user
        created = 0
        updated = 0
        
        for user_data in users:
            user_id = user_data.get('user_id')
            if not user_id:
                continue
            
            session_id = f"zalo:{user_id}"
            conversation, created_conv = Conversation.objects.get_or_create(
                session_id=session_id,
                defaults={
                    'company': oa.company,
                    'channel': 'zalo',
                    'user_id': user_id,
                    'mode': 'bot',
                    'metadata': {
                        'oa_id': oa.oa_id,
                        'oa_name': oa.oa_name,
                        'oa_avatar': oa.oa_avatar or '',
                    }
                }
            )
            bind_conversation_company(conversation, oa.company)
            
            if created_conv:
                created += 1
            else:
                # Update metadata if needed
                metadata = conversation.metadata or {}
                if not metadata.get('oa_id'):
                    metadata.update({
                        'oa_id': oa.oa_id,
                        'oa_name': oa.oa_name,
                        'oa_avatar': oa.oa_avatar or '',
                    })
                    conversation.metadata = metadata
                    conversation.save()
                    updated += 1
        
        # Try to get profiles for new conversations
        try:
            from core.zalo_views import get_zalo_user_profile
            for user_data in users[:10]:  # Limit to first 10 to avoid timeout
                user_id = user_data.get('user_id')
                if user_id:
                    session_id = f"zalo:{user_id}"
                    conversation = Conversation.objects.filter(session_id=session_id).first()
                    if conversation and (not conversation.metadata.get('user_avatar') or not conversation.metadata.get('user_name')):
                        try:
                            user_profile = get_zalo_user_profile(oa, user_id)
                            if user_profile:
                                metadata = conversation.metadata or {}
                                avatar = user_profile.get('avatar') or user_profile.get('avatar_url') or ''
                                name = user_profile.get('display_name') or user_profile.get('user_name') or user_profile.get('name') or ''
                                metadata.update({
                                    'user_avatar': avatar,
                                    'user_name': name,
                                })
                                conversation.metadata = metadata
                                conversation.save()
                        except:
                            pass  # Skip if error
        except:
            pass  # Skip profile fetching if error
        
        return JsonResponse({
            'success': True,
            'message': f'Đồng bộ thành công: {created} conversations mới, {updated} conversations cập nhật',
            'data': {
                'total': users_data.get('total', 0),
                'count': len(users),
                'created': created,
                'updated': updated
            }
        })
        
    except Exception as e:
        logger.error(f"Error syncing user list: {str(e)}", exc_info=True)
        return JsonResponse({
            'success': False,
            'error': str(e)
        }, status=500)


# ============================================================================
# OAuth Views
# ============================================================================

@login_required
@require_http_methods(["GET"])
def zalo_oauth_list_apps(request):
    """
    Get list of Zalo apps with App ID and App Secret for dropdown
    GET /zalo/oauth/apps/
    Returns: {
        "success": true,
        "apps": [
            {"app_id": "...", "app_secret": "...", "oa_name": "...", "oa_id": "..."}
        ]
    }
    """
    from django.http import JsonResponse
    
    try:
        oas_qs = scoped_zalo_oas(request.user, action='view')
        # Lấy tất cả OA có app_id và app_secret, group by app_id
        oas = oas_qs.filter(
            app_id__isnull=False
        ).exclude(
            app_id=''
        ).exclude(
            app_secret=''
        ).values('app_id', 'oa_name', 'oa_id').order_by('app_id', '-created_at')
        
        apps = []
        seen_app_ids = set()
        
        for oa in oas:
            app_id = oa['app_id']
            if app_id not in seen_app_ids:
                seen_app_ids.add(app_id)
                apps.append({
                    'app_id': app_id,
                    'oa_name': oa.get('oa_name', ''),
                    'oa_id': oa.get('oa_id', ''),
                    'display_name': f"{oa.get('oa_name', 'OA')} ({app_id[:10]}...)" if oa.get('oa_name') else f"App {app_id[:10]}..."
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


@login_required
@require_http_methods(["POST"])
def zalo_oauth_get_qr(request):
    """
    Get OAuth authorization URL and QR code for Zalo OA connection
    POST /zalo/oauth/qr/
    Body: {
        "app_id": "...",
        "app_secret": "..."
    }
    Returns: {
        "success": true,
        "auth_url": "...",
        "qr_code_url": "..."  // QR code image URL
    }
    """
    import logging
    import qrcode
    import io
    import base64
    from django.http import JsonResponse
    
    logger = logging.getLogger(__name__)
    
    try:
        data = json.loads(request.body)
        app_id = data.get('app_id', '').strip()
        app_secret = data.get('app_secret', '').strip()
        if app_id and not app_secret:
            oa_qs = scoped_zalo_oas(request.user, action='manage')
            db_oa = (
                oa_qs.filter(app_id=app_id)
                .exclude(app_secret='')
                .order_by('-created_at')
                .first()
            )
            if db_oa:
                app_secret = db_oa.app_secret

        if not app_id or not app_secret:
            return JsonResponse({
                'success': False,
                'error': 'Missing app_id/app_secret configuration'
            }, status=400)
        
        # Initialize OAuth client
        oauth_client = ZaloOAuthClient(app_id, app_secret)
        
        # Generate authorization URL with PKCE
        auth_url, state, code_verifier = oauth_client.get_authorization_url()
        
        # Store in session for callback
        request.session['zalo_app_id'] = app_id
        request.session['zalo_app_secret'] = app_secret
        request.session['zalo_oauth_state'] = state
        request.session['zalo_oauth_code_verifier'] = code_verifier
        
        # Generate QR code
        qr = qrcode.QRCode(
            version=1,
            error_correction=qrcode.constants.ERROR_CORRECT_L,
            box_size=10,
            border=4,
        )
        qr.add_data(auth_url)
        qr.make(fit=True)
        
        # Create QR code image
        img = qr.make_image(fill_color="black", back_color="white")
        
        # Convert to base64
        buffer = io.BytesIO()
        img.save(buffer, format='PNG')
        img_str = base64.b64encode(buffer.getvalue()).decode()
        qr_code_url = f"data:image/png;base64,{img_str}"
        
        logger.info(f'Zalo OAuth QR generated: app_id={app_id}, redirect_uri={oauth_client.redirect_uri}')
        
        return JsonResponse({
            'success': True,
            'auth_url': auth_url,
            'qr_code_url': qr_code_url,
            'redirect_uri': oauth_client.redirect_uri,
        })
        
    except Exception as e:
        logger.error(f'Error generating QR code: {str(e)}', exc_info=True)
        return JsonResponse({
            'success': False,
            'error': str(e)
        }, status=500)


@login_required
@require_http_methods(["GET"])
def zalo_oauth_start(request):
    """
    Start OAuth flow for Zalo OA
    Tự động lấy app_id và app_secret từ:
    1. Query params
    2. Session
    3. Settings (ZALO_APP_ID, ZALO_APP_SECRET)
    4. Database (OA đầu tiên có app_id và app_secret)
    """
    import logging
    from django.conf import settings
    logger = logging.getLogger(__name__)
    
    # Lấy app_id từ query/session/settings. Secret chỉ lấy từ session/settings/database (không nhận qua query param).
    app_id = request.GET.get('app_id') or request.session.get('zalo_app_id') or getattr(settings, 'ZALO_APP_ID', '')
    app_secret = request.session.get('zalo_app_secret') or getattr(settings, 'ZALO_APP_SECRET', '')
    target_company_id = (request.GET.get('company_id') or '').strip()
    target_company = None

    if target_company_id:
        try:
            from core.admin_models import Company, UserRole

            target_company = Company.objects.get(id=UUID(str(target_company_id)), is_active=True)
            if not request.user.is_superuser:
                user_role = UserRole.objects.get(user=request.user, company=target_company, is_active=True)
                if not user_role.has_permission('manage', 'zalo'):
                    return JsonResponse({
                        'error': 'Permission denied',
                        'message': 'Bạn không có quyền kết nối Zalo OA cho công ty này.'
                    }, status=403)
        except (ValueError, TypeError, Company.DoesNotExist, UserRole.DoesNotExist):
            return JsonResponse({
                'error': 'Invalid company_id',
                'message': 'Không tìm thấy công ty hoặc bạn không có quyền kết nối Zalo OA.'
            }, status=400)
    
    # Nếu vẫn chưa có, thử lấy từ database (OA đầu tiên có app_id và app_secret)
    if not app_id or not app_secret:
        logger.info('[DEBUG] App credentials not found in params/session/settings, trying database...')
        try:
            oa_qs = scoped_zalo_oas(request.user, action='manage')
            db_oa = oa_qs.filter(
                app_id__isnull=False
            ).exclude(
                app_id=''
            ).exclude(
                app_secret=''
            ).first()
            
            if db_oa and db_oa.app_id and db_oa.app_secret:
                app_id = db_oa.app_id
                app_secret = db_oa.app_secret
                logger.info(f'[DEBUG] Found OA in database: app_id={app_id}, oa_name={db_oa.oa_name}')
        except Exception as e:
            logger.error(f'[DEBUG] Error getting OA from database: {str(e)}')
    
    if not app_id or not app_secret:
        return JsonResponse({
            'error': 'Missing app_id or app_secret',
            'message': 'Vui lòng cấu hình App ID và App Secret. Có thể: 1) cấu hình trong settings 2) tạo ZaloOfficialAccount có app_id/app_secret trong Django Admin.'
        }, status=400)
    
    # Clean and validate
    app_id = str(app_id).strip()
    app_secret = str(app_secret).strip()
    
    # Log first 4 and last 4 characters of app_secret for security (don't log full secret)
    app_secret_preview = f"{app_secret[:4]}...{app_secret[-4:]}" if len(app_secret) > 8 else "***"
    logger.info(f'[DEBUG] OAuth start - app_id={app_id}, app_id_length={len(app_id)}, app_secret_length={len(app_secret)}, app_secret_preview={app_secret_preview}')
    
    # Store in session for callback
    request.session['zalo_app_id'] = app_id
    request.session['zalo_app_secret'] = app_secret
    if target_company:
        request.session['zalo_target_company_id'] = str(target_company.id)
    else:
        request.session.pop('zalo_target_company_id', None)
    
    # Initialize OAuth client
    oauth_client = ZaloOAuthClient(app_id, app_secret)
    
    # Generate authorization URL with PKCE
    auth_url, state, code_verifier = oauth_client.get_authorization_url()
    
    # Log redirect URI for debugging
    redirect_uri = oauth_client.redirect_uri
    logger.info(f'Zalo OAuth start: app_id={app_id}, redirect_uri={redirect_uri}, auth_url={auth_url[:100]}...')
    logger.info(f'[DEBUG] PKCE: code_verifier_length={len(code_verifier) if code_verifier else 0}')
    
    # Store state and code_verifier in session for CSRF protection and PKCE
    request.session['zalo_oauth_state'] = state
    request.session['zalo_oauth_code_verifier'] = code_verifier
    
    # Redirect to Zalo authorization page
    return redirect(auth_url)


@login_required
@require_http_methods(["GET"])
def zalo_oauth_connect(request):
    """
    Endpoint đơn giản để kết nối Zalo OA
    Tự động lấy App ID và App Secret từ settings
    Không cần tham số - chỉ cần click nút "Kết nối Zalo"
    """
    query_string = request.META.get('QUERY_STRING', '')
    url = '/zalo/oauth/start/'
    if query_string:
        url = f'{url}?{query_string}'
    return redirect(url)


@login_required
@require_http_methods(["GET"])
def zalo_oauth_callback(request):
    """
    OAuth callback endpoint
    Handles authorization code and exchanges for access token
    """
    import traceback
    import logging
    
    logger = logging.getLogger(__name__)
    
    try:
        # Get authorization code and state
        code = request.GET.get('code')
        state = request.GET.get('state')
        error = request.GET.get('error')
        oa_id_from_callback = request.GET.get('oa_id')  # Zalo may return OA ID in callback
        
        logger.info(f'Zalo OAuth callback received: code={code is not None}, state={state is not None}, error={error}, oa_id_from_callback={oa_id_from_callback}')
        logger.info(f'[DEBUG VIEW] Callback params: code={code is not None}, state={state is not None}, oa_id={oa_id_from_callback}')
        
        # Check for errors
        if error:
            logger.error(f'OAuth error from Zalo: {error}')
            return render(request, 'core/zalo_oauth_result.html', {
                'success': False,
                'error': f'OAuth error: {error}',
                'message': request.GET.get('error_description', 'Unknown error')
            })
        
        if not code:
            logger.warning('Missing authorization code in callback')
            return render(request, 'core/zalo_oauth_result.html', {
                'success': False,
                'error': 'Missing authorization code'
            })
        
        # Verify state (CSRF protection)
        expected_state = request.session.get('zalo_oauth_state')
        if state != expected_state:
            logger.warning(f'State mismatch: expected={expected_state}, got={state}')
            return render(request, 'core/zalo_oauth_result.html', {
                'success': False,
                'error': 'Invalid state parameter (CSRF check failed). Please try again by clicking Connect OAuth button.'
            })
        
        # Get app credentials from session first, then try database
        app_id = request.session.get('zalo_app_id')
        app_secret = request.session.get('zalo_app_secret')
        code_verifier = request.session.get('zalo_oauth_code_verifier')  # Get PKCE code verifier
        target_company_id = request.session.get('zalo_target_company_id')
        
        # If not in session, try to get from database (fallback)
        if not app_id or not app_secret:
            logger.info('[DEBUG VIEW] App credentials not in session, trying to get from database...')
            try:
                oa_qs = scoped_zalo_oas(request.user, action='manage')
                # Try to get from database by oa_id first (from callback URL)
                if oa_id_from_callback:
                    db_oa = oa_qs.filter(oa_id=oa_id_from_callback).first()
                    if db_oa:
                        app_id = db_oa.app_id
                        app_secret = db_oa.app_secret
                        logger.info(f'[DEBUG VIEW] Found OA in database by oa_id: oa_id={oa_id_from_callback}, app_id={app_id}')
                
                # If still not found, try by app_id from session
                if (not app_id or not app_secret) and request.session.get('zalo_app_id'):
                    app_id_from_session = request.session.get('zalo_app_id')
                    db_oa = oa_qs.filter(app_id=app_id_from_session).first()
                    if db_oa:
                        app_id = db_oa.app_id
                        app_secret = db_oa.app_secret
                        logger.info(f'[DEBUG VIEW] Found OA in database by app_id from session: app_id={app_id}')
                
                # If still not found, try to get the first available OA owned by current user
                if not app_id or not app_secret:
                    db_oa = oa_qs.exclude(app_id='').exclude(app_secret='').order_by('-created_at').first()
                    if db_oa:
                        app_id = db_oa.app_id
                        app_secret = db_oa.app_secret
                        logger.info(f'[DEBUG VIEW] Using OA from database: app_id={app_id}')
            except Exception as e:
                logger.warning(f'[DEBUG VIEW] Error getting credentials from database: {str(e)}')
                import traceback
                logger.warning(traceback.format_exc())
        
        if not app_id or not app_secret:
            logger.warning('Missing app credentials in session and database')
            return render(request, 'core/zalo_oauth_result.html', {
                'success': False,
                'error': 'Missing app credentials. Please try again by clicking Connect OAuth button.'
            })
        
        # Clean and validate app_id
        app_id = str(app_id).strip()
        app_secret = str(app_secret).strip()
        
        # Log app_secret preview for verification
        app_secret_preview = f"{app_secret[:4]}...{app_secret[-4:]}" if len(app_secret) > 8 else "***"
        logger.info(f'Exchanging code for token with app_id={app_id}, app_id_length={len(app_id)}, app_secret_length={len(app_secret)}, app_secret_preview={app_secret_preview}')
        logger.info(f'[DEBUG VIEW] Starting OAuth callback: app_id={app_id}, code_length={len(code) if code else 0}')
        
        # Exchange code for token and create/update OA
        logger.info('[DEBUG VIEW] Calling create_or_update_oa_from_oauth...')
        logger.info(f'[DEBUG VIEW] PKCE code_verifier: {code_verifier is not None}')
        try:
            # Lấy user và company từ request nếu đã đăng nhập
            user = request.user if request.user.is_authenticated else None
            company = None
            if target_company_id:
                from core.admin_models import Company, UserRole
                try:
                    target_company = Company.objects.get(id=UUID(str(target_company_id)), is_active=True)
                    if user and user.is_authenticated and not user.is_superuser:
                        user_role = UserRole.objects.get(user=user, company=target_company, is_active=True)
                        if not user_role.has_permission('manage', 'zalo'):
                            target_company = None
                    company = target_company
                except (ValueError, TypeError, Company.DoesNotExist, UserRole.DoesNotExist):
                    logger.warning(
                        'Zalo OAuth callback target company not found or not allowed: company_id=%s',
                        target_company_id,
                    )
            if user and user.is_authenticated:
                # Lấy company từ user role hoặc từ session
                from core.admin_models import get_user_company, get_or_create_default_company
                company = company or get_user_company(user) or request.session.get('company_id')
                if company and isinstance(company, str):
                    from core.admin_models import Company
                    try:
                        company = Company.objects.get(id=company)
                    except:
                        company = None
                if not company:
                    company = get_or_create_default_company()
            else:
                from core.admin_models import get_or_create_default_company
                company = get_or_create_default_company()
            oa, error_msg = create_or_update_oa_from_oauth(app_id, app_secret, code, code_verifier, user=user, company=company)
            logger.info(f'[DEBUG VIEW] Result: oa={oa is not None}, error_msg={error_msg}')
        except Exception as e:
            logger.error(f'[DEBUG VIEW] Exception in create_or_update_oa_from_oauth: {str(e)}')
            import traceback
            logger.error(traceback.format_exc())
            logger.error(f'Exception calling create_or_update_oa_from_oauth: {str(e)}')
            return render(request, 'core/zalo_oauth_result.html', {
                'success': False,
                'error': f'Exception: {str(e)}',
                'message': 'Please check server logs for details.'
            })
        
        if error_msg:
            logger.error(f'Failed to create/update OA: {error_msg}')
            return render(request, 'core/zalo_oauth_result.html', {
                'success': False,
                'error': error_msg
            })
        
        # Clear session
        request.session.pop('zalo_oauth_state', None)
        request.session.pop('zalo_oauth_code_verifier', None)
        request.session.pop('zalo_app_id', None)
        request.session.pop('zalo_app_secret', None)
        request.session.pop('zalo_target_company_id', None)
        
        logger.info(f'Successfully connected OA: {oa.oa_name} (ID: {oa.oa_id})')
        
        return render(request, 'core/zalo_oauth_result.html', {
            'success': True,
            'oa': oa,
            'message': f'Successfully connected Zalo OA: {oa.oa_name}'
        })
        
    except Exception as e:
        logger.error(f'Unexpected error in OAuth callback: {str(e)}')
        logger.error(traceback.format_exc())
        return render(request, 'core/zalo_oauth_result.html', {
            'success': False,
            'error': f'Server error: {str(e)}',
            'message': 'Please check server logs for details.'
        })


# ============================================================================
# Webhook Views
# ============================================================================

def verify_zalo_signature(request_body, signature, secret_key):
    """
    Verify Zalo webhook signature
    
    Args:
        request_body: Raw request body (bytes)
        signature: X-ZEvent-Signature header value
        secret_key: Webhook secret key
        
    Returns:
        bool: True if signature is valid
    """
    if not signature or not secret_key:
        return False
    
    # Calculate expected signature
    expected = hmac.new(
        secret_key.encode('utf-8'),
        request_body,
        hashlib.sha256
    ).hexdigest()
    
    return hmac.compare_digest(signature, expected)


@csrf_exempt
@rate_limit('zalo_webhook', limit=600, period=60)
@require_http_methods(["GET", "POST"])
def zalo_webhook(request, oa_id=None):
    """
    Zalo webhook endpoint
    Receives events from Zalo OA
    
    URL patterns:
        /zalo/webhook/ - Auto-detect OA from event
        /zalo/webhook/<oa_id>/ - Specific OA webhook
    
    GET requests: Webhook verification (Zalo may use GET to verify)
    POST requests: Actual webhook events
    """
    logger.info("Zalo webhook received: method=%s oa_id=%s path=%s", request.method, oa_id, request.path)
    
    # Handle GET request for webhook verification
    if request.method == 'GET':
        logger.info("Webhook verification request: oa_id=%s", oa_id)
        # Return OK to verify webhook is accessible
        return JsonResponse({'status': 'ok', 'message': 'Webhook is active'}, status=200)
    
    # Handle POST request for actual events
    try:
        # Get raw body for signature verification
        raw_body = request.body
        
        if not raw_body:
            logger.warning("Empty request body")
            return JsonResponse({'error': 'Empty request body'}, status=400)
        
        # Parse JSON body
        try:
            data = json.loads(raw_body.decode('utf-8'))
        except json.JSONDecodeError as e:
            logger.error(f"Invalid JSON in webhook: {str(e)}")
            return JsonResponse({'error': 'Invalid JSON'}, status=400)
        
        # Get OA ID from URL or event data
        if not oa_id:
            oa_id = data.get('oa_id') or data.get('sender', {}).get('id')
        
        if not oa_id:
            return JsonResponse({'error': 'Missing oa_id'}, status=400)
        
        # Get OA from database
        try:
            oa = ZaloOfficialAccount.objects.get(oa_id=oa_id, is_active=True)
        except ZaloOfficialAccount.DoesNotExist:
            return JsonResponse({'error': 'OA not found or inactive'}, status=404)
        
        # Verify signature (required in production)
        signature = request.headers.get('X-ZEvent-Signature')
        if oa.webhook_secret:
            if not verify_zalo_signature(raw_body, signature, oa.webhook_secret):
                return JsonResponse({'error': 'Invalid signature'}, status=403)
        elif not settings.DEBUG:
            logger.error("Zalo webhook secret is missing for oa_id=%s", oa_id)
            return JsonResponse({'error': 'Webhook secret not configured'}, status=503)
        
        # Process event
        event_name = data.get('event_name')
        
        if event_name == 'user_send_text':
            # User sent a text message
            handle_user_message(oa, data)
        elif event_name == 'user_send_image':
            # User sent an image
            handle_user_image(oa, data)
        elif event_name == 'user_send_link':
            # User sent a link
            handle_user_link(oa, data)
        elif event_name == 'user_send_sticker':
            # User sent a sticker
            handle_user_sticker(oa, data)
        elif event_name == 'user_send_location':
            # User sent a location
            handle_user_location(oa, data)
        elif event_name == 'follow':
            # User followed OA
            handle_user_follow(oa, data)
        elif event_name == 'unfollow':
            # User unfollowed OA
            handle_user_unfollow(oa, data)
        elif event_name == 'oa.disconnect':
            # OA bị ngắt kết nối từ phía Zalo (token revoke/permission revoke)
            logger.warning(f"⚠️ Zalo OA disconnected by platform: oa_id={oa.oa_id}")
            try:
                oa.status = 'revoked'
                oa.is_active = False
                metadata = oa.metadata or {}
                metadata.update({'disconnected_at': timezone.now().isoformat()})
                oa.metadata = metadata
                oa.save(update_fields=['status', 'is_active', 'metadata', 'updated_at'])
            except Exception as e:
                logger.error(f"❌ Error updating OA status on disconnect: {str(e)}")

        elif event_name == 'user_received_message':
            # Event when bot sends message to user - ignore this to prevent duplicate processing
            # This is just a confirmation event from Zalo, not a user message
            logger.debug(f"Received user_received_message event (ignored): {data.get('message', {}).get('msg_id', 'N/A')}")
        else:
            # Unknown event, log it
            logger.info(f"Unknown Zalo event: {event_name}")
            logger.debug(f"Event data: {data}")
        
        return JsonResponse({'status': 'ok'})
        
    except Exception as e:
        logger.error(f"❌ Error processing Zalo webhook: {str(e)}", exc_info=True)
        import traceback
        logger.error(f"❌ Traceback: {traceback.format_exc()}")
        return JsonResponse({'error': str(e)}, status=500)


# ============================================================================
# Event Handlers
# ============================================================================

def handle_user_message(oa, data):
    """
    Handle user text message event and auto-reply via Flowise chatbot
    
    Webhook structure from Zalo:
    {
        "app_id": "1906204883852711574",
        "user_id_by_app": "1677343572205793556",  # For Social API
        "event_name": "user_send_text",
        "timestamp": "1762255224709",
        "sender": {
            "id": "923478600044898997"  # For Official Account API
        },
        "recipient": {
            "id": "579745863508352884"  # OA ID
        },
        "message": {
            "msg_id": "This is message id",
            "text": "This is testing message"
        }
    }
    """
    try:
        print(f"🔍 [DEBUG] handle_user_message called")
        print(f"🔍 [DEBUG] Webhook data: {json.dumps(data, indent=2, ensure_ascii=False)}")
        
        # Extract data from webhook
        sender = data.get('sender', {})
        user_id = sender.get('id')  # Use this for Official Account API
        user_id_by_app = data.get('user_id_by_app')  # For Social API (if needed)
        app_id = data.get('app_id')
        recipient = data.get('recipient', {})
        oa_id_from_webhook = recipient.get('id')  # OA ID from webhook
        message_data = data.get('message', {})
        text = message_data.get('text', '')
        msg_id = message_data.get('msg_id', '')
        timestamp = data.get('timestamp', '')
        
        print(f"🔍 [DEBUG] user_id={user_id}, user_id_by_app={user_id_by_app}, text={text[:50] if text else 'None'}...")
        print(f"🔍 [DEBUG] app_id={app_id}, oa_id_from_webhook={oa_id_from_webhook}, msg_id={msg_id}")
        
        if not user_id or not text:
            print(f"⚠️ [DEBUG] Missing user_id or text, returning early")
            return
        
        session_id = f"zalo:{user_id}"
        
        # ✅ CHECK FOR DUPLICATE MESSAGE: Kiểm tra xem message với msg_id này đã được xử lý chưa
        is_duplicate = False
        if msg_id:
            # Kiểm tra xem đã có message với msg_id này chưa
            existing_message = Message.objects.filter(
                session_id=session_id,
                direction='in',
                raw__msg_id=msg_id
            ).first()
            
            if existing_message:
                is_duplicate = True
                duplicate_msg = f"⚠️ Duplicate message detected (msg_id={msg_id}): {text[:50]}..."
                logger.warning(duplicate_msg)
                print(duplicate_msg)
                # ✅ KHÔNG return ngay - vẫn cần check và update profile nếu chưa có
        
        # Create or get conversation (cần làm trước để lấy profile)
        try:
            print(f"🔍 [DEBUG] Creating/getting conversation for session_id={session_id}")
            conversation, created = Conversation.objects.get_or_create(
                session_id=session_id,
                defaults={
                    'company': oa.company,
                    'channel': 'zalo',
                    'user_id': user_id,
                    'mode': 'bot',  # Default to bot mode
                    'metadata': {
                        'oa_id': oa.oa_id,
                        'oa_name': oa.oa_name,
                        'oa_avatar': oa.oa_avatar or '',  # ✅ Thêm OA avatar
                        'app_id': app_id,
                        'user_id_by_app': user_id_by_app,  # For Social API
                        'oa_id_from_webhook': oa_id_from_webhook,
                    }
                }
            )
            bind_conversation_company(conversation, oa.company)
            
            # Update metadata if conversation already exists
            if not created:
                metadata = conversation.metadata or {}
                metadata.update({
                    'app_id': app_id,
                    'user_id_by_app': user_id_by_app,
                    'oa_id_from_webhook': oa_id_from_webhook,
                    'oa_name': oa.oa_name,  # ✅ Cập nhật OA name
                    'oa_avatar': oa.oa_avatar or metadata.get('oa_avatar', ''),  # ✅ Cập nhật OA avatar
                })
                conversation.metadata = metadata
            
            # ✅ Lấy user profile từ Zalo API (avatar, display_name) nếu chưa có
            # Kiểm tra nếu thiếu avatar HOẶC thiếu name thì lấy lại
            needs_profile = not conversation.metadata.get('user_avatar') or not conversation.metadata.get('user_name')
            if needs_profile:
                logger.info(f"🔄 Fetching user profile for user_id={user_id} (avatar={bool(conversation.metadata.get('user_avatar'))}, name={bool(conversation.metadata.get('user_name'))})")
                print(f"🔄 Fetching user profile for user_id={user_id}")
                try:
                    user_profile = get_zalo_user_profile(oa, user_id)
                    if user_profile:
                        metadata = conversation.metadata or {}
                        # Lấy các field từ profile
                        avatar = user_profile.get('avatar') or user_profile.get('avatar_url') or ''
                        name = user_profile.get('display_name') or user_profile.get('user_name') or user_profile.get('name') or ''
                        
                        metadata.update({
                            'user_avatar': avatar,
                            'user_name': name,
                            'user_id_by_app': user_profile.get('user_id_by_app', user_id_by_app),
                        })
                        conversation.metadata = metadata
                        logger.info(f"✅ User profile fetched and saved: name='{name}', avatar='{avatar[:50] if avatar else 'N/A'}...'")
                        print(f"✅ User profile fetched: name='{name}', avatar={avatar[:50] if avatar else 'N/A'}...")
                    else:
                        logger.warning(f"⚠️ User profile is None for user_id={user_id}")
                        print(f"⚠️ User profile is None for user_id={user_id}")
                except Exception as e:
                    logger.error(f"❌ Failed to get user profile: {str(e)}", exc_info=True)
                    print(f"❌ Failed to get user profile: {str(e)}")
                    import traceback
                    print(f"❌ Traceback: {traceback.format_exc()}")
            
            print(f"✅ [DEBUG] Conversation {'created' if created else 'found'}: id={conversation.id}, mode={conversation.mode}")
            
            # Refresh conversation from database to get latest mode
            conversation.refresh_from_db()

            # Backward-compatible: nếu từng auto chuyển human bởi Flowise thì đưa về bot.
            if conversation.mode == 'human' and conversation.assignee == 'flowise':
                conversation.mode = 'bot'
                conversation.assignee = None
                logger.info(f"🔄 Restored conversation to bot mode: {session_id}")
                print(f"🔄 Restored conversation to bot mode: {session_id}")
            
            # Update last message time
            conversation.last_message_at = timezone.now()
            conversation.save()  # ✅ Lưu lại để đảm bảo metadata được cập nhật
            # print(f"✅ [DEBUG] Conversation saved with metadata: {conversation.metadata}")
        except Exception as e:
            print(f"❌ Error creating/getting conversation: {str(e)}")
            import traceback
            print(f"❌ Traceback: {traceback.format_exc()}")
            logger.error(f"Error creating/getting conversation: {str(e)}", exc_info=True)
            return
        
        # ✅ Nếu message bị duplicate, chỉ log và return (không lưu message nữa)
        if is_duplicate:
            logger.info(f"✅ Duplicate message handled, profile updated if needed. Returning without saving message.")
            print(f"✅ Duplicate message handled, returning without saving message.")
            return
        
        # Save incoming message
        try:
            # ✅ Double check duplicate trước khi lưu (phòng trường hợp race condition)
            if msg_id:
                existing_message = Message.objects.filter(
                    session_id=session_id,
                    direction='in',
                    raw__msg_id=msg_id
                ).first()
                if existing_message:
                    duplicate_msg = f"⚠️ Duplicate message detected before save (msg_id={msg_id}), skipping..."
                    logger.warning(duplicate_msg)
                    print(duplicate_msg)
                    return
            
            # Parse timestamp if available
            message_ts = timezone.now()
            if timestamp:
                try:
                    # Zalo timestamp is in milliseconds
                    # Convert milliseconds to seconds and create datetime
                    ts_seconds = int(timestamp) / 1000
                    # Use timezone.now() timezone for consistency
                    message_ts = datetime.fromtimestamp(ts_seconds, tz=timezone.get_current_timezone())
                except (ValueError, TypeError) as e:
                    logger.warning(f"Failed to parse timestamp {timestamp}: {str(e)}")
                    message_ts = timezone.now()
            
            # Lưu message vào database
            incoming_message = Message.objects.create(
                session_id=session_id,
                direction='in',
                type='text',
                text=text,
                raw={
                    **data,
                    'msg_id': msg_id,
                    'user_id_by_app': user_id_by_app,
                    'app_id': app_id,
                },
                ts=message_ts
            )
            print(f"✅ Message saved to database (msg_id={msg_id})")

            from core.automation import run_automations

            run_automations('message_in', conversation, message=incoming_message)

            # ✅ Check và lưu số điện thoại từ tin nhắn
            try:
                from core.utils import check_and_save_phone_number
                phone, is_new = check_and_save_phone_number(conversation, text)
                if phone:
                    if is_new:
                        logger.info(f"📱 Đã tìm thấy và lưu số điện thoại mới: {phone}")
                        print(f"📱 Đã tìm thấy và lưu số điện thoại mới: {phone}")
                    else:
                        logger.debug(f"📱 Số điện thoại đã tồn tại: {phone}")
                else:
                    logger.debug(f"📱 Không tìm thấy số điện thoại trong tin nhắn")
            except Exception as e:
                logger.warning(f"⚠️ Lỗi khi check số điện thoại: {str(e)}")
                print(f"⚠️ Lỗi khi check số điện thoại: {str(e)}")
            
            # ✅ Broadcast incoming message to WebSocket clients để hiển thị realtime
            try:
                message_data = {
                    'id': str(incoming_message.id),
                    'session_id': session_id,
                    'direction': 'in',
                    'type': 'text',
                    'text': text,
                    'raw': incoming_message.raw,
                    'ts': message_ts.isoformat(),
                    'created_at': incoming_message.created_at.isoformat(),
                }
                sync_broadcast_message_to_websocket(session_id, message_data)
                logger.info(f"✅ Broadcasted incoming message to WebSocket: {session_id}")
                print(f"✅ Broadcasted incoming message to WebSocket: {session_id}")
            except Exception as e:
                logger.warning(f"⚠️ Failed to broadcast incoming message: {str(e)}")
                print(f"⚠️ Failed to broadcast incoming message: {str(e)}")
        except Exception as e:
            # Kiểm tra nếu lỗi do duplicate (unique constraint hoặc duplicate key)
            if 'duplicate' in str(e).lower() or 'unique' in str(e).lower():
                duplicate_msg = f"⚠️ Duplicate message caught by database (msg_id={msg_id}), skipping..."
                logger.warning(duplicate_msg)
                print(duplicate_msg)
                return
            print(f"❌ Error saving message: {str(e)}")
            import traceback
            print(f"❌ Traceback: {traceback.format_exc()}")
            logger.error(f"Error saving message: {str(e)}", exc_info=True)
        
        # Log using both logger and print to ensure visibility
        log_msg = f"📨 Zalo message from {user_id}: {text}"
        logger.info(log_msg)
        print(log_msg)  # Also print to console for daphne
        
        try:
            mode_msg = f"📋 Conversation mode: {conversation.mode}, session_id: {session_id}"
            logger.info(mode_msg)
            print(mode_msg)  # Also print to console for daphne
        except Exception as e:
            print(f"❌ Error getting conversation mode: {str(e)}")
            logger.error(f"Error getting conversation mode: {str(e)}", exc_info=True)
            return
        
        # Check conversation mode - only auto-reply if bot mode
        if conversation.mode == 'bot':
            bot_msg = f"🤖 Bot mode: Starting auto-reply flow..."
            logger.info(bot_msg)
            print(bot_msg)  # Also print to console
            
            # Auto-reply via Flowise chatbot
            try:
                # ✅ Lấy customer context từ CSDL trước khi gửi qua Flowise
                customer_context = get_customer_context(conversation)

                # ✅ stop_bot=True: dùng câu trả lời cố định để chuyển nhân viên (không gọi Flowise)
                if _is_stop_bot_enabled(conversation, refresh=True):
                    metadata = conversation.metadata if isinstance(conversation.metadata, dict) else {}
                    intent_event = metadata.get('intent_event') if isinstance(metadata.get('intent_event'), dict) else {}
                    intent_type = intent_event.get('event_type') or 'N/A'
                    logger.info(f"🧭 stop_bot=True detected for {session_id}, using fixed handoff replies")
                    print(
                        f"🧭 stop_bot=True + intent={intent_type} detected for {session_id} "
                        f"=> tin nhắn lấy từ template"
                    )
                    handoff_sent = _send_stop_bot_handoff_reply(
                        oa=oa,
                        conversation=conversation,
                        user_id=user_id,
                        msg_id=msg_id,
                        customer_context=customer_context
                    )
                    if handoff_sent:
                        return
                    logger.warning("⚠️ stop_bot handoff send failed, fallback to Flowise response path")
                    print("⚠️ stop_bot handoff send failed, fallback to Flowise response path")

                flowise_msg = f"🔄 Calling Flowise API for message: {text[:100]}..."
                logger.info(flowise_msg)
                print(flowise_msg)  # Also print to console
                
                # Gọi Flowise với customer context
                bot_reply = get_flowise_response(text, session_id, customer_context, message_ts, oa=oa)

                
                if bot_reply:
                    response_msg = f"✅ Flowise response received: {bot_reply[:100]}..."
                    logger.info(response_msg)
                    print(response_msg)  # Also print to console

                    # ✅ Re-check mode to avoid race condition (agent/manual mode switch)
                    if _is_auto_reply_stopped(conversation):
                        return
                    
                    # ✅ CHECK FOR DUPLICATE REPLY: Kiểm tra xem đã gửi reply này chưa
                    # Tạo hash từ bot_reply và msg_id để tránh gửi duplicate
                    reply_hash = hashlib.sha256(f"{bot_reply[:200]}_{msg_id}".encode()).hexdigest()
                    
                    # Kiểm tra xem đã có reply tương tự trong vòng 10 giây gần đây chưa
                    # So sánh cả text và original_msg_id để chính xác hơn
                    recent_reply = Message.objects.filter(
                        Q(session_id=session_id) &
                        Q(direction='out') &
                        (
                            Q(text=bot_reply) |  # Exact match
                            Q(raw__original_msg_id=msg_id) |  # Same original message
                            Q(raw__reply_hash=reply_hash)  # Same reply hash
                        ) &
                        Q(ts__gte=timezone.now() - timezone.timedelta(seconds=10))
                    ).first()
                    
                    if recent_reply:
                        duplicate_reply_msg = f"⚠️ Duplicate reply detected, skipping send (msg_id={msg_id}, reply_hash={reply_hash[:8]}...)"
                        logger.warning(duplicate_reply_msg)
                        print(duplicate_reply_msg)
                    else:
                        # Send reply via Zalo
                        send_msg = f"📤 Sending reply to Zalo user {user_id}..."
                        logger.info(send_msg)
                        print(send_msg)  # Also print to console
                        
                        send_result = oa.send_text_message(user_id, bot_reply)
                        
                        if send_result.get('success'):
                            # Save bot reply message
                            bot_reply_msg = Message.objects.create(
                                session_id=session_id,
                                direction='out',
                                type='text',
                                text=bot_reply,
                                raw={
                                    'source': 'flowise-bot',
                                    'oa_id': oa.oa_id,
                                    'zalo_response': send_result,
                                    'reply_hash': reply_hash,
                                    'original_msg_id': msg_id
                                },
                                ts=timezone.now()
                            )
                            
                            # ✅ Broadcast bot reply message to WebSocket clients
                            try:
                                bot_message_data = {
                                    'id': str(bot_reply_msg.id),
                                    'session_id': session_id,
                                    'direction': 'out',
                                    'type': 'text',
                                    'text': bot_reply,
                                    'raw': bot_reply_msg.raw,
                                    'ts': bot_reply_msg.ts.isoformat(),
                                    'created_at': bot_reply_msg.created_at.isoformat(),
                                }
                                sync_broadcast_message_to_websocket(session_id, bot_message_data)
                                logger.info(f"✅ Broadcasted bot reply to WebSocket: {session_id}")
                                print(f"✅ Broadcasted bot reply to WebSocket: {session_id}")
                            except Exception as e:
                                logger.warning(f"⚠️ Failed to broadcast bot reply: {str(e)}")
                                print(f"⚠️ Failed to broadcast bot reply: {str(e)}")
                            
                            success_msg = f"✅ Auto-replied to {user_id} via Flowise: {bot_reply[:50]}..."
                            logger.info(success_msg)
                            print(success_msg)  # Also print to console
                            
                            # ✅ Đã bỏ qua bước hỏi số điện thoại - chỉ tự động trích xuất nếu khách hàng tự cung cấp
                            # (Phần check và lưu số điện thoại từ tin nhắn vẫn hoạt động ở dòng 1087-1101)
                        else:
                            error_msg = f"❌ Failed to send Zalo reply: {send_result.get('error')}"
                            logger.error(error_msg)
                            print(error_msg)  # Also print to console
                            logger.error(f"❌ Zalo response: {send_result}")
                            print(f"❌ Zalo response: {send_result}")
                else:
                    warning_msg = f"⚠️ No response from Flowise for message: {text[:50]}..."
                    logger.warning(warning_msg)
                    print(warning_msg)  # Also print to console

                    # ✅ Nếu mode vừa chuyển sang human trong lúc xử lý thì không gửi fallback
                    if _is_auto_reply_stopped(conversation):
                        return
                    
                    # Send fallback message when Flowise fails
                    try:
                        fallback_msg = "Xin lỗi, hệ thống đang gặp sự cố tạm thời. Vui lòng thử lại sau hoặc liên hệ với chúng tôi qua hotline để được hỗ trợ nhanh nhất."
                        logger.info(f"📤 Sending fallback message to {user_id}...")
                        print(f"📤 Sending fallback message to {user_id}...")
                        
                        send_result = oa.send_text_message(user_id, fallback_msg)
                        
                        if send_result.get('success'):
                            # Save fallback message
                            Message.objects.create(
                                session_id=session_id,
                                direction='out',
                                type='text',
                                text=fallback_msg,
                                raw={
                                    'source': 'fallback-bot',
                                    'oa_id': oa.oa_id,
                                    'zalo_response': send_result,
                                    'reason': 'Flowise API unavailable'
                                },
                                ts=timezone.now()
                            )
                            logger.info(f"✅ Sent fallback message to {user_id}")
                            print(f"✅ Sent fallback message to {user_id}")
                        else:
                            logger.error(f"❌ Failed to send fallback message: {send_result.get('error')}")
                            print(f"❌ Failed to send fallback message: {send_result.get('error')}")
                    except Exception as e:
                        logger.error(f"❌ Error sending fallback message: {str(e)}", exc_info=True)
                        print(f"❌ Error sending fallback message: {str(e)}")
                    
            except Exception as e:
                error_msg = f"❌ Error in auto-reply flow: {str(e)}"
                logger.error(error_msg, exc_info=True)
                print(error_msg)  # Also print to console
                import traceback
                tb = traceback.format_exc()
                logger.error(f"❌ Traceback: {tb}")
                print(f"❌ Traceback: {tb}")
        else:
            # Human mode - agent will handle manually
            human_msg = f"👤 Human mode: Agent will handle message from {user_id}"
            logger.info(human_msg)
            print(human_msg)  # Also print to console
    
    except Exception as e:
        print(f"❌ [DEBUG] Exception in handle_user_message: {str(e)}")
        import traceback
        print(f"❌ [DEBUG] Traceback: {traceback.format_exc()}")
        logger.error(f"Exception in handle_user_message: {str(e)}", exc_info=True)


def get_customer_context(conversation):
    """
    Lấy thông tin khách hàng từ CSDL để gửi làm context cho Flowise
    
    Args:
        conversation: Conversation instance
        
    Returns:
        dict: Customer context data với các thông tin:
            - customer_exists: True/False
            - name: Tên khách hàng
            - phone: Số điện thoại
            - needs_latest: Nhu cầu mới nhất
            - needs_list: Danh sách nhu cầu
            - products_latest: Sản phẩm quan tâm mới nhất
            - products_list: Danh sách sản phẩm quan tâm
            - products_interested: Chi tiết sản phẩm quan tâm từ CustomerProductInterest
    """
    try:
        from .models import Customer
        
        # Tìm customer profile từ conversation
        try:
            customer = conversation.customer_profile
            customer_exists = True
            
            # Lấy danh sách sản phẩm quan tâm chi tiết
            products_interested = []
            try:
                interests = customer.get_interested_products()
                for interest in interests[:10]:  # Giới hạn 10 sản phẩm để tránh payload quá lớn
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
                # 'needs_latest': customer.needs_latest or '',
                'products_latest': customer.products_latest or '',
                'products_list': customer.products_list or [],
                'products_interested': products_interested,
            }
            
            # logger.info(f"✅ Customer found: name='{customer.name}', phone='{customer.phone}', needs='{customer.needs_latest[:50] if customer.needs_latest else 'N/A'}...'")
            print(f"✅ Customer context: {context}")
            
        except Customer.DoesNotExist:
            # Customer chưa có trong CSDL
            customer_exists = False
            context = {
                'customer_exists': False,
                'name': '',
                'phone': '',
                # 'needs_latest': '',
                'products_latest': '',
                'products_list': [],
                'products_interested': [],
            }
            logger.info(f"ℹ️ Customer not found in database for session: {conversation.session_id}")
            print(f"ℹ️ New customer - no existing data")
        
        return context
        
    except Exception as e:
        logger.error(f"❌ Error getting customer context: {str(e)}", exc_info=True)
        print(f"❌ Error getting customer context: {str(e)}")
        # Return empty context on error
        return {
            'customer_exists': False,
            'name': '',
            'phone': '',
            # 'needs_latest': '',
            'products_latest': '',
            'products_list': [],
            'products_interested': [],
        }


def get_zalo_user_profile(oa, user_id):
    """
    Lấy thông tin user profile từ Zalo API V3 (avatar, display_name)
    
    Args:
        oa: ZaloOfficialAccount instance
        user_id: User ID từ Zalo
        
    Returns:
        dict: User profile data hoặc None nếu lỗi
    """
    try:
        token = oa.get_valid_token()
        if not token:
            logger.warning(f"No valid token to get user profile for {user_id}")
            print(f"⚠️ No valid token for user_id={user_id}")
            return None
        
        logger.info(f"🔍 Calling Zalo API V3 to get profile for user_id={user_id}")
        print(f"🔍 Calling Zalo API: /v3.0/oa/user/detail, user_id={user_id}")
        
        # ✅ Zalo API V3 - endpoint đúng
        # API endpoint: https://openapi.zalo.me/v3.0/oa/user/detail
        # Method: GET
        # Params: data={"user_id":"..."} (JSON string trong query parameter)
        # Headers: access_token
        
        data_params = {'user_id': user_id}
        response = requests.get(
            'https://openapi.zalo.me/v3.0/oa/user/detail',
            params={'data': json.dumps(data_params)},
            headers={'access_token': token},
            timeout=10
        )
        
        logger.info(f"📡 Zalo API response: status={response.status_code}")
        print(f"📡 Zalo API response: status={response.status_code}")
        
        if response.status_code == 200:
            data = response.json()
            logger.info(f"📋 Response data: {json.dumps(data, ensure_ascii=False)[:200]}...")
            print(f"📋 Response data: {data}")
            
            if data.get('error') == 0:
                profile_data = data.get('data', {})
                logger.info(f"✅ User profile retrieved: user_id={user_id}")
                logger.info(f"   - display_name: {profile_data.get('display_name', 'N/A')}")
                logger.info(f"   - avatar: {profile_data.get('avatar', 'N/A')[:50] if profile_data.get('avatar') else 'N/A'}...")
                logger.info(f"   - All keys: {list(profile_data.keys())}")
                print(f"✅ Profile data keys: {list(profile_data.keys())}")
                return profile_data
            else:
                error_msg = data.get('message', 'Unknown error')
                error_code = data.get('error', 'N/A')
                logger.warning(f"⚠️ Zalo API error getting profile: {error_msg} (code: {error_code})")
                print(f"⚠️ Zalo API error: {error_msg} (code: {error_code})")
                return None
        
        logger.warning(f"⚠️ HTTP error getting user profile: {response.status_code}, response: {response.text[:200]}")
        print(f"⚠️ HTTP error: {response.status_code}, response: {response.text[:200]}")
        return None
        
    except Exception as e:
        logger.error(f"❌ Error getting user profile: {str(e)}", exc_info=True)
        print(f"❌ Exception: {str(e)}")
        import traceback
        print(f"❌ Traceback: {traceback.format_exc()}")
        return None


def get_flowise_response(question, session_id, customer_context=None, message_time=None, oa=None):
    """
    Get response from Flowise chatbot API
    
    Args:
        question: User's question/message
        session_id: Conversation session ID for context
        customer_context: Dict containing customer info (name, phone)
        message_time: Datetime of the incoming message
        
    Returns:
        str: Bot response text, or None if error
    """
    try:
        oa_flowise_config = oa.get_flowise_config() if oa and hasattr(oa, 'get_flowise_config') else {}
        company_flowise_config = get_company_flowise_config(getattr(oa, 'company', None)) if oa else {}
        flowise_url = str(
            oa_flowise_config.get('api_base')
            or company_flowise_config.get('api_base')
            or getattr(settings, 'FLOWISE_API_BASE', '')
            or ''
        ).strip()
        flow_id = str(
            oa_flowise_config.get('flow_id')
            or company_flowise_config.get('flow_id')
            or getattr(settings, 'FLOWISE_FLOW_ID', '')
            or ''
        ).strip()
        api_token = str(
            oa_flowise_config.get('api_token')
            or company_flowise_config.get('api_token')
            or getattr(settings, 'FLOWISE_API_TOKEN', '')
            or ''
        ).strip()
        flowise_timeout = getattr(settings, 'FLOWISE_REQUEST_TIMEOUT', None)
        if company_flowise_config.get('request_timeout') is not None:
            flowise_timeout = company_flowise_config.get('request_timeout')
        if oa_flowise_config.get('request_timeout') is not None:
            flowise_timeout = oa_flowise_config.get('request_timeout')

        allowed_hosts = oa_flowise_config.get('allowed_hosts')
        if allowed_hosts is None:
            allowed_hosts = company_flowise_config.get('allowed_hosts')
        if allowed_hosts is None:
            allowed_hosts = getattr(settings, 'FLOWISE_ALLOWED_HOSTS', [])

        allow_private_hosts = oa_flowise_config.get('allow_private_hosts')
        if allow_private_hosts is None:
            allow_private_hosts = company_flowise_config.get('allow_private_hosts')
        if allow_private_hosts is None:
            allow_private_hosts = getattr(settings, 'FLOWISE_ALLOW_PRIVATE_HOSTS', False)

        if not flowise_url or not flow_id:
            logger.error("Missing Flowise configuration: FLOWISE_API_BASE/FLOWISE_FLOW_ID")
            return None
        if not api_token:
            logger.error("Missing Flowise configuration: FLOWISE_API_TOKEN")
            return None

        url = build_flowise_prediction_url(flowise_url, flow_id)
        flowise_scheme = urlparse(url).scheme.lower()
        allowed_flowise_schemes = ("https", "http") if settings.DEBUG or flowise_scheme == "http" else ("https",)
        ok_url, reason = validate_outbound_url(
            url,
            allowed_schemes=allowed_flowise_schemes,
            allowed_hosts=allowed_hosts,
            allow_private_hosts=bool(allow_private_hosts),
        )
        if not ok_url:
            logger.error("Blocked Flowise URL session_id=%s reason=%s", session_id, reason)
            return None
        
        headers = {
            'Content-Type': 'application/json',
            'Accept': 'application/json',
            'Authorization': f'Bearer {api_token}'
        }
        
        # Chuẩn bị payload với customer context
        override_config = {
            'sessionId': session_id
        }
        
        # Lấy thời gian tin nhắn để gửi kèm cho Flowise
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

        # ✅ Chuẩn bị question với customer context
        customer_info_parts = []
        if customer_context:
            customer_name = customer_context.get('name', '') or ''
            customer_phone = customer_context.get('phone', '') or ''

            if customer_context.get('customer_exists'):
                if customer_name:
                    customer_info_parts.append(f"Tên: {customer_name}")
                if customer_phone:
                    customer_info_parts.append(f"SĐT: {customer_phone}")
            else:
                logger.info("ℹ️ No existing customer info - treating as new customer")
                print("ℹ️ New customer - no existing data")
        else:
            logger.info("ℹ️ No customer context provided")

        customer_info_text = (
            " | ".join(customer_info_parts)
            if customer_info_parts
            else "Khách hàng mới, chưa có hồ sơ"
        )

        final_question = f"""{customer_info_text}

Ngày/giờ: {message_time_text}
Content từ khách hàng: {question}"""
        from core.bot_context import enrich_flowise_question
        final_question = enrich_flowise_question(
            question,
            final_question,
            company=getattr(oa, "company", None),
            channel="zalo",
        )
        
        payload = {
            'question': final_question,
            'overrideConfig': override_config
        }
        
        api_msg = f"🤖 Calling Flowise API: url={url}, session_id={session_id}"
        logger.info(api_msg)
        print(api_msg)  # Also print to console
        
        # Đo thời gian response
        import time
        start_time = time.time()
        
        request_kwargs = {
            'url': url,
            'json': payload,
            'headers': headers,
            'timeout': flowise_timeout if flowise_timeout is not None else 60,
        }

        response = requests.post(**request_kwargs)  # nosec B113
        
        # Tính thời gian response (ms)
        response_time_ms = int((time.time() - start_time) * 1000)
        
        status_msg = f"📡 Flowise API response: status={response.status_code}"
        logger.info(status_msg)
        print(status_msg)  # Also print to console
        
        if response.status_code == 200:
            try:
                data = response.json()
            except ValueError:
                logger.error(f"❌ Flowise API invalid JSON: {response.text[:200]}")
                print(f"❌ Flowise API invalid JSON: {response.text[:200]}")
                return None
            
            # ============================================================
            # 🔍 FLOWISE EXECUTION LOG - Chi tiết quá trình xử lý
            # ============================================================
            print("\n" + "="*70)
            print("📊 FLOWISE EXECUTION DETAILS")
            print("="*70)
            
            # Log full response structure (keys)
            if isinstance(data, dict):
                print(f"📋 Response keys: {list(data.keys())}")
                
                # Log Source Documents (RAG/Vector Search results)
                source_docs = data.get('sourceDocuments') or data.get('source_documents') or []
                if source_docs:
                    print(f"\n📚 SOURCE DOCUMENTS ({len(source_docs)} found):")
                    for i, doc in enumerate(source_docs[:5]):  # Limit to 5
                        if isinstance(doc, dict):
                            content = doc.get('pageContent', doc.get('content', ''))[:200]
                            metadata = doc.get('metadata', {})
                            print(f"  [{i+1}] {content}...")
                            if metadata:
                                print(f"      📎 Metadata: {metadata}")
                        else:
                            print(f"  [{i+1}] {str(doc)[:200]}...")
                
                # Log SQL Query (if SQL Database node used)
                sql_query = data.get('sqlQuery') or data.get('sql') or data.get('query')
                if sql_query:
                    print(f"\n🗄️ SQL QUERY:")
                    print(f"  {sql_query}")
                
                # Log SQL Result
                sql_result = data.get('sqlResult') or data.get('result')
                if sql_result and sql_query:  # Only show if there was a SQL query
                    print(f"\n📊 SQL RESULT:")
                    print(f"  {str(sql_result)[:500]}...")
                
                # Log Agent/Tool calls (if Agent used)
                agent_reasoning = data.get('agentReasoning') or data.get('reasoning') or []
                if agent_reasoning:
                    print(f"\n🤖 AGENT REASONING:")
                    for step in agent_reasoning[:5]:
                        if isinstance(step, dict):
                            print(f"  - Tool: {step.get('tool', 'N/A')}")
                            print(f"    Input: {str(step.get('toolInput', ''))[:100]}")
                            print(f"    Output: {str(step.get('toolOutput', ''))[:100]}")
                
                # ✅ Log Agent Flow Executed Data (chi tiết process flow)
                agent_flow_data = data.get('agentFlowExecutedData')
                if agent_flow_data:
                    print(f"\n🔄 AGENT FLOW EXECUTION:")
                    if isinstance(agent_flow_data, list):
                        for i, node in enumerate(agent_flow_data):
                            if isinstance(node, dict):
                                node_name = node.get('nodeName') or node.get('name') or f"Node {i+1}"
                                node_id = node.get('nodeId') or node.get('id', 'N/A')
                                node_type = node.get('nodeType') or node.get('type', 'Unknown')
                                node_input = node.get('input') or node.get('nodeInput')
                                node_output = node.get('output') or node.get('nodeOutput')
                                
                                print(f"\n  📍 [{i+1}] {node_name} ({node_type})")
                                print(f"      ID: {node_id}")
                                
                                if node_input:
                                    input_str = json.dumps(node_input, ensure_ascii=False) if isinstance(node_input, (dict, list)) else str(node_input)
                                    print(f"      ⬇️ INPUT: {input_str[:300]}...")
                                
                                if node_output:
                                    output_str = json.dumps(node_output, ensure_ascii=False) if isinstance(node_output, (dict, list)) else str(node_output)
                                    print(f"      ⬆️ OUTPUT: {output_str[:300]}...")
                                
                                # Xem thêm chi tiết nếu có
                                for key in ['data', 'result', 'response', 'error']:
                                    if node.get(key):
                                        val = node.get(key)
                                        val_str = json.dumps(val, ensure_ascii=False) if isinstance(val, (dict, list)) else str(val)
                                        print(f"      📋 {key.upper()}: {val_str[:200]}...")
                    elif isinstance(agent_flow_data, dict):
                        print(f"  📋 Flow Data: {json.dumps(agent_flow_data, ensure_ascii=False, indent=2)[:1000]}...")

                # ✅ Log SQL_SUM tool calls (for comparison)
                tools = _collect_used_tools(data)
                sql_tools = []
                for tool in tools:
                    name = tool.get('tool') or tool.get('name') or ''
                    if name == 'sql_sum':
                        sql_tools.append(tool)
                if sql_tools:
                    print(f"\n🧩 SQL_SUM TOOL CALLS ({len(sql_tools)}):")
                    for i, tool in enumerate(sql_tools, 1):
                        tool_input = tool.get('toolInput') or tool.get('input') or tool.get('args') or ''
                        if isinstance(tool_input, dict):
                            tool_input = tool_input.get('input', tool_input)
                        tool_output = tool.get('toolOutput') or tool.get('output') or ''

                        if isinstance(tool_input, (dict, list)):
                            input_str = json.dumps(tool_input, ensure_ascii=False)
                        else:
                            input_str = str(tool_input)

                        if isinstance(tool_output, (dict, list)):
                            output_str = json.dumps(tool_output, ensure_ascii=False)
                        else:
                            output_str = str(tool_output)

                        print(f"  [{i}] Input: {input_str}")
                        if output_str:
                            print("      Output:")
                            print(output_str)
                
                # Log Chat History (conversation context)
                chat_history = data.get('chatHistory') or data.get('history') or []
                if chat_history:
                    print(f"\n💬 CHAT HISTORY ({len(chat_history)} messages in context)")
                
                # Log Token Usage (if available)
                usage = data.get('usageMetadata') or data.get('usage') or data.get('tokenUsage')
                if usage:
                    print(f"\n📈 TOKEN USAGE: {usage}")
                
                # Log Question received by Flowise
                question_received = data.get('question') or data.get('input')
                if question_received:
                    print(f"\n❓ QUESTION RECEIVED: {str(question_received)[:200]}...")
                
                # Log Session ID
                session = data.get('sessionId') or data.get('chatId')
                if session:
                    print(f"\n🔑 SESSION: {session}")
            
            print("="*70 + "\n")
            # ============================================================

            # Extract text from Flowise response
            # Flowise can return different formats
            if isinstance(data, dict):
                # Always emit sql_sum output to terminal if present (for quick inspection)
                try:
                    sql_sum_outputs = []
                    tools = _collect_used_tools(data)
                    for tool in tools:
                        name = tool.get('tool') or tool.get('name') or ''
                        if name != 'sql_sum':
                            continue
                        tool_output = tool.get('toolOutput') or tool.get('output') or ''
                        if isinstance(tool_output, (dict, list)):
                            output_str = json.dumps(tool_output, ensure_ascii=False)
                        else:
                            output_str = str(tool_output)
                        if output_str:
                            sql_sum_outputs.append(output_str)
                    if sql_sum_outputs:
                        joined_output = "\n---\n".join(sql_sum_outputs)
                        logger.info(f"🧾 SQL_SUM OUTPUT:\n{joined_output[:2000]}")
                        print(f"🧾 SQL_SUM OUTPUT:\n{joined_output[:2000]}")
                except Exception as e:
                    logger.warning(f"⚠️ Failed to log sql_sum output: {str(e)}")
                    print(f"⚠️ Failed to log sql_sum output: {str(e)}")

                # Try different response formats
                text = (
                    data.get('text') or
                    data.get('response') or
                    data.get('message') or
                    data.get('answer') or
                    str(data.get('data', ''))
                )
                
                if text:
                    # Clean up và format lại phản hồi
                    text = str(text).strip()
                    formatted_text = format_flowise_message(text)
                    final_text = strip_markdown(formatted_text or text)
                    response_msg = f"✅ Flowise text extracted: {final_text[:100]}..."
                    logger.info(response_msg)
                    print(response_msg)  # Also print to console
                    # Emit full response text to terminal (trimmed)
                    logger.info(f"📝 Flowise response text:\n{final_text[:2000]}")
                    print(f"📝 Flowise response text:\n{final_text[:2000]}")
                    
                    # 📝 Lưu log vào database
                    save_flowise_log(
                        session_id=session_id,
                        question=final_question,
                        response_data=data,
                        response_status=response.status_code,
                        response_time_ms=response_time_ms,
                        is_error=False
                    )
                    
                    return final_text
                else:
                    warning_msg = f"⚠️ Flowise response format unexpected: {json.dumps(data, ensure_ascii=False)[:200]}"
                    logger.warning(warning_msg)
                    print(warning_msg)  # Also print to console
                    return None
            elif isinstance(data, str):
                return data.strip()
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
                    logger.error(f"❌ Flowise API quota exceeded: {error_message[:200]}")
                    print(f"❌ Flowise API quota exceeded: {error_message[:200]}")
                else:
                    error_msg = f"❌ Flowise API error: {response.status_code} - {error_message[:200]}"
                    logger.error(error_msg)
                    print(error_msg)  # Also print to console
            except:
                error_msg = f"❌ Flowise API error: {response.status_code} - {response.text[:200]}"
                logger.error(error_msg)
                print(error_msg)  # Also print to console
            
            return None
            
    except requests.exceptions.Timeout:
        error_msg = "❌ Flowise API timeout"
        logger.error(error_msg)
        print(error_msg)  # Also print to console
        return None
    except requests.exceptions.RequestException as e:
        error_msg = f"❌ Flowise API request error: {str(e)}"
        logger.error(error_msg)
        print(error_msg)  # Also print to console
        return None
    except Exception as e:
        error_msg = f"❌ Unexpected error calling Flowise: {str(e)}"
        logger.error(error_msg, exc_info=True)
        print(error_msg)  # Also print to console
        import traceback
        print(f"❌ Traceback: {traceback.format_exc()}")
        return None


def handle_user_image(oa, data):
    """Handle user image message event"""
    # Similar to handle_user_message but for images
    # Implementation depends on your requirements
    pass


def handle_user_link(oa, data):
    """Handle user link message event"""
    pass


def handle_user_sticker(oa, data):
    """Handle user sticker message event"""
    pass


def handle_user_follow(oa, data):
    """Handle user follow event"""
    follower = data.get('follower', {})
    user_id = follower.get('id')
    
    if user_id:
        print(f"👤 New follower on {oa.oa_name}: {user_id}")


def handle_user_unfollow(oa, data):
    """Handle user unfollow event"""
    follower = data.get('follower', {})
    user_id = follower.get('id')
    
    if user_id:
        logger.info(f"👋 User unfollowed {oa.oa_name}: {user_id}")


def handle_user_location(oa, data):
    """Handle user location message event"""
    sender = data.get('sender', {})
    user_id = sender.get('id')
    message_data = data.get('message', {})
    location = message_data.get('location', {})
    
    if not user_id:
        return
    
    # Create or get conversation
    session_id = f"zalo:{user_id}"
    conversation, created = Conversation.objects.get_or_create(
        session_id=session_id,
        defaults={
            'company': oa.company,
            'channel': 'zalo',
            'user_id': user_id,
            'mode': 'bot',
            'metadata': {
                'oa_id': oa.oa_id,
                'oa_name': oa.oa_name,
            }
        }
    )
    bind_conversation_company(conversation, oa.company)
    
    # Update last message time
    conversation.last_message_at = timezone.now()
    conversation.save()
    
    # Save location message
    location_text = f"📍 Vị trí: {location.get('name', 'Unknown location')}"
    if location.get('latitude') and location.get('longitude'):
        location_text += f" ({location.get('latitude')}, {location.get('longitude')})"
    
    Message.objects.create(
        session_id=session_id,
        direction='in',
        type='location',
        text=location_text,
        raw=data,
        ts=timezone.now()
    )
    
    logger.info(f"📍 Zalo location from {user_id}: {location_text}")
    
    # Optionally reply to location message
    if conversation.mode == 'bot':
        try:
            bot_reply = get_flowise_response(
                f"Người dùng đã gửi vị trí: {location_text}",
                session_id,
                message_time=timezone.now(),
                oa=oa
            )
            if bot_reply:
                send_result = oa.send_text_message(user_id, bot_reply)
                if send_result.get('success'):
                    Message.objects.create(
                        session_id=session_id,
                        direction='out',
                        type='text',
                        text=bot_reply,
                        raw={
                            'source': 'flowise-bot',
                            'oa_id': oa.oa_id,
                            'zalo_response': send_result
                        },
                        ts=timezone.now()
                    )
                    logger.info(f"✅ Auto-replied to location from {user_id}")
        except Exception as e:
            logger.error(f"❌ Error replying to location: {str(e)}", exc_info=True)
