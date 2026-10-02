"""
Facebook API Views
Handles sending messages through Facebook Messenger
"""
import json
import logging
from django.http import JsonResponse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_http_methods
from django.utils import timezone

from core.facebook_models import FacebookPage
from core.models import Message, Conversation
from core.decorators import require_bearer_token
from core.connection_permissions import resolve_facebook_page_for_request, scoped_facebook_pages
from core.views import sync_broadcast_message_to_websocket

logger = logging.getLogger(__name__)


@csrf_exempt
@require_bearer_token
@require_http_methods(["POST"])
def facebook_send_message(request):
    """
    Send a message through Facebook Messenger
    
    POST /api/facebook/send/
    
    Request body:
    {
        "session_id": "facebook:psid",  // or just psid
        "text": "Message text",
        "page_id": "optional_page_id",  // If multiple Pages, specify which one
    }
    
    Response:
    {
        "success": true,
        "message_id": "uuid",
        "facebook_response": {...}
    }
    """
    try:
        data = json.loads(request.body)
    except json.JSONDecodeError:
        return JsonResponse({'error': 'Invalid JSON'}, status=400)
    
    # Get session_id or psid
    session_id = data.get('session_id')
    psid = data.get('psid') or data.get('user_id')
    
    if not session_id and not psid:
        return JsonResponse({'error': 'Missing session_id or psid'}, status=400)
    
    # Parse session_id to get psid
    if session_id:
        if ':' in session_id:
            channel, psid = session_id.split(':', 1)
            if channel != 'facebook':
                return JsonResponse({'error': 'Invalid channel in session_id'}, status=400)
        else:
            psid = session_id
    
    # Get message content
    text = data.get('text')
    
    if not text:
        return JsonResponse({'error': 'Missing text'}, status=400)
    
    # Resolve Page with user/company permission when session auth is used.
    conversation = Conversation.objects.filter(session_id=f"facebook:{psid}").first()
    page_id = data.get('page_id') or (
        conversation.metadata.get('page_id')
        if conversation and isinstance(conversation.metadata, dict)
        else ''
    )
    page, page_error = resolve_facebook_page_for_request(request, page_id=page_id, action='send')
    if page_error:
        status = 400 if 'required' in page_error else 404
        return JsonResponse({'error': page_error}, status=status)
    
    # Send message
    result = page.send_text_message(psid, text)
    
    if not result.get('success'):
        return JsonResponse({
            'success': False,
            'error': result.get('error', 'Failed to send message'),
            'facebook_response': result
        }, status=500)
    
    # Save message to database
    # Lưu fb_message_id vào raw để echo message có thể match duplicate
    raw_data = {
        'page_id': page.page_id,
        'source': 'agent',
        'facebook_response': result
    }
    # Lưu message_id ở top level để dễ check duplicate
    if result.get('message_id'):
        raw_data['fb_message_id'] = result.get('message_id')
    
    message = Message.objects.create(
        session_id=f"facebook:{psid}",
        direction='out',
        type='text',
        text=text,
        raw=raw_data,
        ts=timezone.now()
    )

    # Update conversation timestamp if it exists
    Conversation.objects.filter(session_id=message.session_id).update(last_message_at=message.ts)

    # Broadcast to WebSocket clients (dashboard + conversation)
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
        'facebook_response': result
    })


@csrf_exempt
@require_bearer_token
@require_http_methods(["GET"])
def facebook_list_pages(request):
    """
    List all active Facebook Pages
    
    GET /api/facebook/pages/
    
    Response:
    {
        "pages": [
            {
                "id": "uuid",
                "page_id": "123456",
                "page_name": "My Page",
                "page_avatar": "https://...",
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
        pages = scoped_facebook_pages(user, action='view', active=True)
    else:
        pages = FacebookPage.objects.filter(is_active=True)
    
    return JsonResponse({
        'pages': [
            {
                'id': str(page.id),
                'page_id': page.page_id,
                'page_name': page.page_name,
                'page_avatar': page.page_avatar,
                'status': page.status,
                'is_active': page.is_active,
                'token_valid': page.is_token_valid(),
                'created_at': page.created_at.isoformat(),
                'last_sync_at': page.last_sync_at.isoformat() if page.last_sync_at else None,
            }
            for page in pages
        ]
    })


@csrf_exempt
@require_bearer_token
@require_http_methods(["POST"])
def facebook_refresh_token(request, page_id):
    """
    Manually refresh access token for a Page
    
    POST /api/facebook/pages/<page_id>/refresh/
    
    Response:
    {
        "success": true,
        "message": "Token refreshed successfully"
    }
    """
    page, page_error = resolve_facebook_page_for_request(request, page_id=page_id, action='manage')
    if page_error:
        return JsonResponse({'error': page_error}, status=404)
    
    success, error_msg = page.refresh_access_token()
    
    if success:
        return JsonResponse({
            'success': True,
            'message': 'Token refreshed successfully',
            'token_expires_at': page.token_expires_at.isoformat() if page.token_expires_at else None
        })
    else:
        return JsonResponse({
            'success': False,
            'error': error_msg or 'Failed to refresh token',
            'status': page.status
        }, status=500)


@csrf_exempt
@require_bearer_token
@require_http_methods(["POST"])
def facebook_sync_page_info(request, page_id):
    """
    Sync Page information from Facebook Graph API
    
    POST /api/facebook/pages/<page_id>/sync/
    
    Response:
    {
        "success": true,
        "page": {...}
    }
    """
    page, page_error = resolve_facebook_page_for_request(request, page_id=page_id, action='manage')
    if page_error:
        return JsonResponse({'error': page_error}, status=404)
    
    success = page.sync_page_info()
    
    if success:
        return JsonResponse({
            'success': True,
            'page': {
                'id': str(page.id),
                'page_id': page.page_id,
                'page_name': page.page_name,
                'page_avatar': page.page_avatar,
                'metadata': page.metadata,
                'last_sync_at': page.last_sync_at.isoformat() if page.last_sync_at else None,
            }
        })
    else:
        return JsonResponse({
            'success': False,
            'error': 'Failed to sync Page info'
        }, status=500)
