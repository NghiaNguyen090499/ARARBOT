"""
Zalo API Views
Handles sending messages through Zalo OA
"""
import json
import logging
import requests
from django.http import JsonResponse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_http_methods
from django.utils import timezone

from core.zalo_models import ZaloOfficialAccount
from core.models import Message, Conversation
from core.decorators import require_bearer_token
from core.connection_permissions import resolve_zalo_oa_for_request, scoped_zalo_oas
from core.views import sync_broadcast_message_to_websocket

logger = logging.getLogger(__name__)


@csrf_exempt
@require_bearer_token
@require_http_methods(["POST"])
def zalo_send_message(request):
    """
    Send a message through Zalo OA
    
    POST /api/zalo/send/
    
    Request body:
    {
        "session_id": "zalo:user_id",  // or just user_id
        "text": "Message text",
        "oa_id": "optional_oa_id",  // If multiple OAs, specify which one
        "template_id": "optional_template_id",  // For template messages
        "template_data": {}  // Template parameters
    }
    
    Response:
    {
        "success": true,
        "message_id": "uuid",
        "zalo_response": {...}
    }
    """
    try:
        data = json.loads(request.body)
    except json.JSONDecodeError:
        return JsonResponse({'error': 'Invalid JSON'}, status=400)
    
    # Get session_id or user_id
    session_id = data.get('session_id')
    user_id = data.get('user_id')
    
    if not session_id and not user_id:
        return JsonResponse({'error': 'Missing session_id or user_id'}, status=400)
    
    # Parse session_id to get user_id
    if session_id:
        if ':' in session_id:
            channel, user_id = session_id.split(':', 1)
            if channel != 'zalo':
                return JsonResponse({'error': 'Invalid channel in session_id'}, status=400)
        else:
            user_id = session_id
    
    # Get message content
    text = data.get('text')
    template_id = data.get('template_id')
    template_data = data.get('template_data', {})
    
    if not text and not template_id:
        return JsonResponse({'error': 'Missing text or template_id'}, status=400)
    
    # Resolve OA with user/company permission when session auth is used.
    conversation = Conversation.objects.filter(session_id=f"zalo:{user_id}").first()
    oa_id = data.get('oa_id') or (
        conversation.metadata.get('oa_id')
        if conversation and isinstance(conversation.metadata, dict)
        else ''
    )
    oa, oa_error = resolve_zalo_oa_for_request(request, oa_id=oa_id, action='send')
    if oa_error:
        status = 400 if 'required' in oa_error else 404
        return JsonResponse({'error': oa_error}, status=status)
    
    # Send message
    if template_id:
        # Send template message
        result = oa.send_template_message(user_id, template_id, template_data)
    else:
        # Send text message
        result = oa.send_text_message(user_id, text)
    
    if not result.get('success'):
        return JsonResponse({
            'success': False,
            'error': result.get('error', 'Failed to send message'),
            'zalo_response': result
        }, status=500)
    
    # Save message to database
    message = Message.objects.create(
        session_id=f"zalo:{user_id}",
        direction='out',
        type='text',
        text=text or f"[Template: {template_id}]",
        raw={
            'oa_id': oa.oa_id,
            'source': 'agent',
            'zalo_response': result
        },
        ts=timezone.now()
    )

    Conversation.objects.filter(session_id=message.session_id).update(last_message_at=message.ts)

    message_data = {
        'id': str(message.id),
        'session_id': message.session_id,
        'direction': message.direction,
        'type': message.type,
        'text': message.text,
        'attachments': message.attachments,
        'raw': message.raw,
        'ts': message.ts.isoformat(),
        'created_at': message.created_at.isoformat(),
    }
    sync_broadcast_message_to_websocket(message.session_id, message_data)
    
    return JsonResponse({
        'success': True,
        'message_id': str(message.id),
        'zalo_response': result
    })


@csrf_exempt
@require_bearer_token
@require_http_methods(["GET"])
def zalo_list_oas(request):
    """
    List all active Zalo OAs
    
    GET /api/zalo/oas/
    
    Response:
    {
        "oas": [
            {
                "id": "uuid",
                "oa_id": "123456",
                "oa_name": "My OA",
                "oa_avatar": "https://...",
                "status": "active",
                "is_active": true,
                "token_valid": true,
                "created_at": "2024-01-01T00:00:00Z"
            }
        ]
    }
    """
    user = getattr(request, 'user', None)
    if user and user.is_authenticated:
        oas = scoped_zalo_oas(user, action='view', active=True)
    else:
        oas = ZaloOfficialAccount.objects.filter(is_active=True)
    
    return JsonResponse({
        'oas': [
            {
                'id': str(oa.id),
                'oa_id': oa.oa_id,
                'oa_name': oa.oa_name,
                'oa_avatar': oa.oa_avatar,
                'status': oa.status,
                'is_active': oa.is_active,
                'token_valid': oa.is_token_valid(),
                'created_at': oa.created_at.isoformat(),
                'last_sync_at': oa.last_sync_at.isoformat() if oa.last_sync_at else None,
            }
            for oa in oas
        ]
    })


@csrf_exempt
@require_bearer_token
@require_http_methods(["POST"])
def zalo_refresh_token(request, oa_id):
    """
    Manually refresh access token for an OA
    
    POST /api/zalo/oas/<oa_id>/refresh/
    
    Response:
    {
        "success": true,
        "message": "Token refreshed successfully"
    }
    """
    oa, oa_error = resolve_zalo_oa_for_request(request, oa_id=oa_id, action='manage')
    if oa_error:
        return JsonResponse({'error': oa_error}, status=404)
    
    success, error_msg = oa.refresh_access_token()
    
    if success:
        return JsonResponse({
            'success': True,
            'message': 'Token refreshed successfully',
            'token_expires_at': oa.token_expires_at.isoformat() if oa.token_expires_at else None
        })
    else:
        return JsonResponse({
            'success': False,
            'error': error_msg or 'Failed to refresh token',
            'status': oa.status
        }, status=500)


@csrf_exempt
@require_bearer_token
@require_http_methods(["POST"])
def zalo_sync_oa_info(request, oa_id):
    """
    Sync OA information from Zalo API
    
    POST /api/zalo/oas/<oa_id>/sync/
    
    Response:
    {
        "success": true,
        "oa": {...}
    }
    """
    oa, oa_error = resolve_zalo_oa_for_request(request, oa_id=oa_id, action='manage')
    if oa_error:
        return JsonResponse({'error': oa_error}, status=404)
    
    success = oa.sync_oa_info()
    
    if success:
        return JsonResponse({
            'success': True,
            'oa': {
                'id': str(oa.id),
                'oa_id': oa.oa_id,
                'oa_name': oa.oa_name,
                'oa_avatar': oa.oa_avatar,
                'metadata': oa.metadata,
                'last_sync_at': oa.last_sync_at.isoformat() if oa.last_sync_at else None,
            }
        })
    else:
        return JsonResponse({
            'success': False,
            'error': 'Failed to sync OA info'
        }, status=500)


@csrf_exempt
@require_bearer_token
@require_http_methods(["GET"])
def zalo_get_user_list(request):
    """
    Truy xuất danh sách người dùng từ Zalo OA
    
    GET /api/zalo/user-list/?oa_id=xxx&offset=0&count=15&is_follower=true
    
    Response:
    {
        "success": true,
        "data": {
            "total": 6,
            "count": 15,
            "offset": 0,
            "users": [...]
        }
    }
    """
    oa_id = request.GET.get('oa_id')
    offset = int(request.GET.get('offset', 0))
    count = int(request.GET.get('count', 15))
    is_follower = request.GET.get('is_follower', 'true')
    last_interaction_period = request.GET.get('last_interaction_period', 'TODAY')
    tag_name = request.GET.get('tag_name', '')
    
    oa, oa_error = resolve_zalo_oa_for_request(request, oa_id=oa_id, action='view')
    if oa_error:
        status = 400 if 'required' in oa_error else 404
        return JsonResponse({'error': oa_error}, status=status)
    
    # Get access token
    token = oa.get_valid_token()
    if not token:
        return JsonResponse({'error': 'No valid access token'}, status=500)
    
    # Prepare request data
    data_params = {
        'offset': offset,
        'count': min(count, 50),  # Max 50 per request
        'is_follower': is_follower,
        'last_interaction_period': last_interaction_period,
    }
    
    if tag_name:
        data_params['tag_name'] = tag_name
    
    try:
        # ✅ Zalo API V3 - Truy xuất danh sách người dùng
        # URL: https://openapi.zalo.me/v3.0/oa/user/getlist
        # Method: GET
        # Params: data (JSON string)
        # Headers: access_token
        
        logger.info(f"🔍 Calling Zalo API V3: /v3.0/oa/user/getlist, params={data_params}")
        
        response = requests.get(
            'https://openapi.zalo.me/v3.0/oa/user/getlist',
            params={'data': json.dumps(data_params)},
            headers={'access_token': token},
            timeout=10
        )
        
        logger.info(f"📡 Zalo API response: status={response.status_code}")
        
        if response.status_code == 200:
            data = response.json()
            logger.info(f"📋 Response: error={data.get('error')}, message={data.get('message', 'N/A')}")
            
            if data.get('error') == 0:
                result_data = data.get('data', {})
                logger.info(f"✅ User list retrieved: total={result_data.get('total', 0)}, count={result_data.get('count', 0)}")
                return JsonResponse({
                    'success': True,
                    'data': result_data
                })
            else:
                error_msg = data.get('message', 'Unknown error')
                error_code = data.get('error', 'N/A')
                logger.warning(f"⚠️ Zalo API error: {error_msg} (code: {error_code})")
                
                # Nếu lỗi về quyền, thêm thông báo rõ ràng
                if error_code == -240 or 'permission' in error_msg.lower() or 'quyền' in error_msg.lower():
                    error_msg += ' (Cần quyền "Quản lý thông tin người dùng" trên Zalo Developer Console)'
                
                return JsonResponse({
                    'success': False,
                    'error': error_msg,
                    'error_code': error_code,
                    'response': data
                }, status=500)
        
        return JsonResponse({
            'success': False,
            'error': 'Failed to get user list',
            'response': response.json() if response.text else {}
        }, status=response.status_code)
        
    except Exception as e:
        return JsonResponse({
            'success': False,
            'error': str(e)
        }, status=500)


@csrf_exempt
@require_bearer_token
@require_http_methods(["GET"])
def zalo_get_user_profile(request):
    """
    Get Zalo user profile
    
    GET /api/zalo/user-profile/?user_id=xxx&oa_id=xxx
    
    Response:
    {
        "success": true,
        "profile": {
            "user_id": "123",
            "display_name": "User Name",
            "avatar": "https://...",
            ...
        }
    }
    """
    user_id = request.GET.get('user_id')
    oa_id = request.GET.get('oa_id')
    
    if not user_id:
        return JsonResponse({'error': 'Missing user_id'}, status=400)
    
    oa, oa_error = resolve_zalo_oa_for_request(request, oa_id=oa_id, action='view')
    if oa_error:
        status = 400 if 'required' in oa_error else 404
        return JsonResponse({'error': oa_error}, status=status)
    
    # Get user profile from Zalo API
    import requests
    
    token = oa.get_valid_token()
    if not token:
        return JsonResponse({'error': 'No valid access token'}, status=500)
    
    try:
        # ✅ Zalo API V3 - endpoint đúng
        # API endpoint: https://openapi.zalo.me/v3.0/oa/user/detail
        # Method: GET
        # Params: data={"user_id":"..."} (JSON string trong query parameter)
        # Headers: access_token
        
        logger.info(f"🔍 Calling Zalo API V3: /v3.0/oa/user/detail, user_id={user_id}")
        
        data_params = {'user_id': user_id}
        response = requests.get(
            'https://openapi.zalo.me/v3.0/oa/user/detail',
            params={'data': json.dumps(data_params)},
            headers={'access_token': token},
            timeout=10
        )
        
        if response.status_code == 200:
            data = response.json()
            if data.get('error') == 0:
                return JsonResponse({
                    'success': True,
                    'profile': data.get('data', {})
                })
        
        return JsonResponse({
            'success': False,
            'error': 'Failed to get user profile',
            'response': response.json()
        }, status=500)
        
    except Exception as e:
        return JsonResponse({
            'success': False,
            'error': str(e)
        }, status=500)
