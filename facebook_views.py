"""
Facebook Integration Views
Handles OAuth callbacks and webhook endpoints
"""
import json
import hmac
import hashlib
import requests
import logging
from datetime import datetime
from django.http import JsonResponse, HttpResponse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_http_methods
from django.shortcuts import render, redirect
from django.contrib import messages
from django.urls import reverse
from django.utils import timezone
from django.conf import settings
from django.db.models import Q

from core.facebook_models import FacebookPage
from core.facebook_oauth import FacebookOAuthClient, create_or_update_page_from_oauth
from core.models import Conversation, Message
from core.views import sync_broadcast_message_to_websocket

logger = logging.getLogger(__name__)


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
    
    # Filter by Page ID
    if page_id_filter:
        conversations = conversations.filter(
            Q(metadata__page_id=page_id_filter) | 
            Q(metadata__contains={'page_id': page_id_filter})
        )
    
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
    
    # Get all Facebook Pages for filter
    facebook_pages = FacebookPage.objects.filter(is_active=True).order_by('-created_at')
    
    # Get stats
    total_conversations = Conversation.objects.filter(channel='facebook').count()
    total_messages = Message.objects.filter(session_id__startswith='facebook:').count()
    
    context = {
        'page_obj': page_obj,
        'query': query,
        'page_id_filter': page_id_filter,
        'facebook_pages': facebook_pages,
        'total_conversations': total_conversations,
        'total_messages': total_messages,
    }
    
    return render(request, 'core/facebook_messages.html', context)


# ============================================================================
# OAuth Views
# ============================================================================

@csrf_exempt
@require_http_methods(["GET"])
def facebook_oauth_list_apps(request):
    """
    Get list of Facebook apps with App ID and App Secret for dropdown
    GET /facebook/oauth/apps/
    Returns: {
        "success": true,
        "apps": [
            {"app_id": "...", "app_secret": "...", "page_name": "...", "page_id": "..."}
        ]
    }
    """
    try:
        # Lấy tất cả Pages có app_id và app_secret, group by app_id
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
                    'app_secret': page['app_secret'],  # ⚠️ Trả về secret - cần cẩn thận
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
    Tự động lấy app_id và app_secret từ:
    1. Query params
    2. Session
    3. Settings (FACEBOOK_APP_ID, FACEBOOK_APP_SECRET)
    4. Database (Page đầu tiên có app_id và app_secret)
    """
    # Lấy từ query params, session, hoặc settings (theo thứ tự ưu tiên)
    app_id = request.GET.get('app_id') or request.session.get('facebook_app_id') or getattr(settings, 'FACEBOOK_APP_ID', '')
    app_secret = request.GET.get('app_secret') or request.session.get('facebook_app_secret') or getattr(settings, 'FACEBOOK_APP_SECRET', '')
    
    # Nếu vẫn chưa có, thử lấy từ database (Page đầu tiên có app_id và app_secret)
    if not app_id or not app_secret:
        logger.info('[DEBUG] App credentials not found in params/session/settings, trying database...')
        try:
            db_page = FacebookPage.objects.filter(
                app_id__isnull=False
            ).exclude(
                app_id=''
            ).exclude(
                app_secret=''
            ).first()
            
            if db_page and db_page.app_id and db_page.app_secret:
                app_id = db_page.app_id
                app_secret = db_page.app_secret
                logger.info(f'[DEBUG] Found Page in database: app_id={app_id}, page_name={db_page.page_name}')
        except Exception as e:
            logger.error(f'[DEBUG] Error getting Page from database: {str(e)}')
    
    if not app_id or not app_secret:
        return JsonResponse({
            'error': 'Missing app_id or app_secret',
            'message': 'Vui lòng cấu hình App ID và App Secret. Có thể:\n1. Cấu hình trong settings (FACEBOOK_APP_ID, FACEBOOK_APP_SECRET)\n2. Tạo FacebookPage trong Django Admin với app_id và app_secret\n3. Truyền qua query params: ?app_id=xxx&app_secret=yyy'
        }, status=400)
    
    # Clean and validate
    app_id = str(app_id).strip()
    app_secret = str(app_secret).strip()
    
    # Log first 4 and last 4 characters of app_secret for security
    app_secret_preview = f"{app_secret[:4]}...{app_secret[-4:]}" if len(app_secret) > 8 else "***"
    logger.info(f'[DEBUG] OAuth start - app_id={app_id}, app_id_length={len(app_id)}, app_secret_length={len(app_secret)}, app_secret_preview={app_secret_preview}')
    
    # Store in session for callback
    request.session['facebook_app_id'] = app_id
    request.session['facebook_app_secret'] = app_secret
    
    # Initialize OAuth client
    oauth_client = FacebookOAuthClient(app_id, app_secret)
    
    # Generate authorization URL
    auth_url, state = oauth_client.get_authorization_url()
    
    # Log redirect URI for debugging
    redirect_uri = oauth_client.redirect_uri
    logger.info(f'Facebook OAuth start: app_id={app_id}, redirect_uri={redirect_uri}, auth_url={auth_url[:100]}...')
    
    # Store state in session for CSRF protection
    request.session['facebook_oauth_state'] = state
    
    # Redirect to Facebook authorization page
    return redirect(auth_url)


@require_http_methods(["GET"])
def facebook_oauth_connect(request):
    """
    Endpoint đơn giản để kết nối Facebook Page
    Tự động lấy App ID và App Secret từ settings
    Không cần tham số - chỉ cần click nút "Kết nối Facebook"
    """
    # Redirect đến facebook_oauth_start với app_id và app_secret từ settings
    return redirect('/facebook/oauth/start/')


@require_http_methods(["GET"])
def facebook_oauth_callback(request):
    """
    OAuth callback endpoint
    Handles authorization code and exchanges for access token
    """
    import traceback
    
    try:
        # Get authorization code and state
        code = request.GET.get('code')
        state = request.GET.get('state')
        error = request.GET.get('error')
        error_reason = request.GET.get('error_reason')
        error_description = request.GET.get('error_description')
        
        logger.info(f'Facebook OAuth callback received: code={code is not None}, state={state is not None}, error={error}')
        
        # Check for errors
        if error:
            logger.error(f'OAuth error from Facebook: {error} - {error_reason}: {error_description}')
            return render(request, 'core/facebook_oauth_result.html', {
                'success': False,
                'error': f'OAuth error: {error}',
                'message': error_description or error_reason or 'Unknown error'
            })
        
        if not code:
            logger.warning('Missing authorization code in callback')
            return render(request, 'core/facebook_oauth_result.html', {
                'success': False,
                'error': 'Missing authorization code'
            })
        
        # Verify state (CSRF protection)
        expected_state = request.session.get('facebook_oauth_state')
        if state != expected_state:
            logger.warning(f'State mismatch: expected={expected_state}, got={state}')
            return render(request, 'core/facebook_oauth_result.html', {
                'success': False,
                'error': 'Invalid state parameter (CSRF check failed). Please try again by clicking Connect OAuth button.'
            })
        
        # Get app credentials from session first, then try database
        app_id = request.session.get('facebook_app_id')
        app_secret = request.session.get('facebook_app_secret')
        
        # If not in session, try to get from database (fallback)
        if not app_id or not app_secret:
            logger.info('[DEBUG VIEW] App credentials not in session, trying to get from database...')
            try:
                db_page = FacebookPage.objects.filter(
                    app_id__isnull=False
                ).exclude(
                    app_id=''
                ).exclude(
                    app_secret=''
                ).first()
                
                if db_page and db_page.app_id and db_page.app_secret:
                    app_id = db_page.app_id
                    app_secret = db_page.app_secret
                    logger.info(f'[DEBUG VIEW] Found Page in database: app_id={app_id}')
            except Exception as e:
                logger.warning(f'[DEBUG VIEW] Error getting credentials from database: {str(e)}')
        
        if not app_id or not app_secret:
            logger.warning('Missing app credentials in session and database')
            return render(request, 'core/facebook_oauth_result.html', {
                'success': False,
                'error': 'Missing app credentials. Please try again by clicking Connect OAuth button.'
            })
        
        # Clean and validate app_id
        app_id = str(app_id).strip()
        app_secret = str(app_secret).strip()
        
        # Log app_secret preview for verification
        app_secret_preview = f"{app_secret[:4]}...{app_secret[-4:]}" if len(app_secret) > 8 else "***"
        logger.info(f'Exchanging code for token with app_id={app_id}, app_id_length={len(app_id)}, app_secret_length={len(app_secret)}, app_secret_preview={app_secret_preview}')
        
        # Exchange code for token and create/update Page
        logger.info('[DEBUG VIEW] Calling create_or_update_page_from_oauth...')
        try:
            page, error_msg = create_or_update_page_from_oauth(app_id, app_secret, code)
            logger.info(f'[DEBUG VIEW] Result: page={page is not None}, error_msg={error_msg}')
        except Exception as e:
            logger.error(f'[DEBUG VIEW] Exception in create_or_update_page_from_oauth: {str(e)}')
            logger.error(traceback.format_exc())
            return render(request, 'core/facebook_oauth_result.html', {
                'success': False,
                'error': f'Exception: {str(e)}',
                'message': 'Please check server logs for details.'
            })
        
        if error_msg:
            logger.error(f'Failed to create/update Page: {error_msg}')
            return render(request, 'core/facebook_oauth_result.html', {
                'success': False,
                'error': error_msg
            })
        
        # Clear session
        request.session.pop('facebook_oauth_state', None)
        request.session.pop('facebook_app_id', None)
        request.session.pop('facebook_app_secret', None)
        
        logger.info(f'Successfully connected Page: {page.page_name} (ID: {page.page_id})')
        
        return render(request, 'core/facebook_oauth_result.html', {
            'success': True,
            'page': page,
            'message': f'Successfully connected Facebook Page: {page.page_name}'
        })
        
    except Exception as e:
        logger.error(f'Unexpected error in OAuth callback: {str(e)}')
        logger.error(traceback.format_exc())
        return render(request, 'core/facebook_oauth_result.html', {
            'success': False,
            'error': f'Server error: {str(e)}',
            'message': 'Please check server logs for details.'
        })


# ============================================================================
# Webhook Views
# ============================================================================

def verify_facebook_signature(request_body, signature, secret_key):
    """
    Verify Facebook webhook signature
    
    Args:
        request_body: Raw request body (bytes)
        signature: X-Hub-Signature-256 header value
        secret_key: App Secret key
        
    Returns:
        bool: True if signature is valid
    """
    if not signature or not secret_key:
        return False
    
    # Facebook uses SHA256 HMAC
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
    Receives events from Facebook Messenger
    
    URL patterns:
        /facebook/webhook/ - Auto-detect Page from event
        /facebook/webhook/<page_id>/ - Specific Page webhook
    
    GET requests: Webhook verification (Facebook uses GET to verify)
    POST requests: Actual webhook events
    """
    # Handle GET request for webhook verification
    if request.method == 'GET':
        hub_mode = request.GET.get('hub.mode')
        hub_verify_token = request.GET.get('hub.verify_token')
        hub_challenge = request.GET.get('hub.challenge')
        
        logger.info(f"Webhook verification request: mode={hub_mode}, verify_token={hub_verify_token is not None}, page_id={page_id}")
        
        # Facebook webhook verification
        if hub_mode == 'subscribe':
            # Get verify token from Page or settings
            verify_token = None
            if page_id:
                try:
                    page = FacebookPage.objects.get(page_id=page_id, is_active=True)
                    verify_token = page.webhook_verify_token or getattr(settings, 'FACEBOOK_WEBHOOK_VERIFY_TOKEN', '')
                except FacebookPage.DoesNotExist:
                    pass
            
            if not verify_token:
                verify_token = getattr(settings, 'FACEBOOK_WEBHOOK_VERIFY_TOKEN', 'facebook_verify_token')
            
            # Verify token matches
            if hub_verify_token == verify_token:
                logger.info(f"Webhook verified successfully for page_id={page_id}")
                return HttpResponse(hub_challenge, content_type='text/plain')
            else:
                logger.warning(f"Webhook verification failed: token mismatch")
                return HttpResponse('Verification token mismatch', status=403)
        else:
            return HttpResponse('Invalid request', status=400)
    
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
        
        # Get Page ID from URL or event data
        if not page_id:
            # Try to get from entry (Facebook sends page_id in entry)
            entries = data.get('entry', [])
            if entries:
                page_id = entries[0].get('id')
        
        # Verify signature if app_secret is available
        signature = request.headers.get('X-Hub-Signature-256')
        if signature:
            # Get app_secret from Page or settings
            app_secret = None
            if page_id:
                try:
                    page = FacebookPage.objects.get(page_id=page_id, is_active=True)
                    app_secret = page.app_secret
                except FacebookPage.DoesNotExist:
                    pass
            
            if not app_secret:
                app_secret = getattr(settings, 'FACEBOOK_APP_SECRET', '')
            
            if app_secret and not verify_facebook_signature(raw_body, signature, app_secret):
                logger.warning("Invalid webhook signature")
                return JsonResponse({'error': 'Invalid signature'}, status=403)
        
        # Process events
        entries = data.get('entry', [])
        for entry in entries:
            page_id_from_entry = entry.get('id')
            messaging = entry.get('messaging', [])
            
            for event in messaging:
                # Handle different event types
                if 'message' in event:
                    handle_user_message(page_id_from_entry or page_id, event)
                elif 'postback' in event:
                    handle_user_postback(page_id_from_entry or page_id, event)
                elif 'delivery' in event:
                    # Message delivery confirmation - ignore
                    logger.debug(f"Message delivery confirmation: {event.get('delivery', {}).get('mids', [])}")
                elif 'read' in event:
                    # Message read confirmation - ignore
                    logger.debug(f"Message read confirmation: {event.get('read', {}).get('watermark')}")
                else:
                    logger.info(f"Unknown Facebook event type: {list(event.keys())}")
        
        return JsonResponse({'status': 'ok'})
        
    except Exception as e:
        logger.error(f"❌ Error processing Facebook webhook: {str(e)}", exc_info=True)
        import traceback
        logger.error(f"❌ Traceback: {traceback.format_exc()}")
        return JsonResponse({'error': str(e)}, status=500)


# ============================================================================
# Event Handlers
# ============================================================================

def handle_user_message(page_id, event):
    """
    Handle user text message event and auto-reply via Flowise chatbot
    
    Webhook structure from Facebook:
    {
        "sender": {
            "id": "PSID"  // Page-scoped user ID
        },
        "recipient": {
            "id": "PAGE_ID"
        },
        "timestamp": 1234567890,
        "message": {
            "mid": "message_id",
            "text": "Hello"
        }
    }
    """
    try:
        print(f"🔍 [DEBUG] handle_user_message called")
        print(f"🔍 [DEBUG] Webhook data: {json.dumps(event, indent=2, ensure_ascii=False)}")
        
        # Extract data from webhook
        sender = event.get('sender', {})
        psid = sender.get('id')  # Page-scoped user ID
        recipient = event.get('recipient', {})
        page_id_from_event = recipient.get('id')  # Page ID from webhook
        message_data = event.get('message', {})
        text = message_data.get('text', '')
        mid = message_data.get('mid', '')
        timestamp = event.get('timestamp', '')
        
        print(f"🔍 [DEBUG] psid={psid}, text={text[:50] if text else 'None'}..., page_id={page_id_from_event or page_id}, mid={mid}")
        
        if not psid or not text:
            print(f"⚠️ [DEBUG] Missing psid or text, returning early")
            return
        
        session_id = f"facebook:{psid}"
        
        # ✅ CHECK FOR DUPLICATE MESSAGE: Kiểm tra xem message với mid này đã được xử lý chưa
        is_duplicate = False
        if mid:
            existing_message = Message.objects.filter(
                session_id=session_id,
                direction='in',
                raw__mid=mid
            ).first()
            
            if existing_message:
                is_duplicate = True
                duplicate_msg = f"⚠️ Duplicate message detected (mid={mid}): {text[:50]}..."
                logger.warning(duplicate_msg)
                print(duplicate_msg)
        
        # Get Page from database
        try:
            if page_id_from_event:
                page = FacebookPage.objects.get(page_id=page_id_from_event, is_active=True)
            elif page_id:
                page = FacebookPage.objects.get(page_id=page_id, is_active=True)
            else:
                page = FacebookPage.objects.filter(is_active=True).first()
            
            if not page:
                logger.error("No active Facebook Page found")
                return
        except FacebookPage.DoesNotExist:
            logger.error(f"Facebook Page not found: page_id={page_id_from_event or page_id}")
            return
        
        # Create or get conversation
        try:
            print(f"🔍 [DEBUG] Creating/getting conversation for session_id={session_id}")
            conversation, created = Conversation.objects.get_or_create(
                session_id=session_id,
                defaults={
                    'channel': 'facebook',
                    'user_id': psid,
                    'mode': 'bot',  # Default to bot mode
                    'metadata': {
                        'page_id': page.page_id,
                        'page_name': page.page_name,
                        'page_avatar': page.page_avatar or '',
                    }
                }
            )
            
            # Update metadata if conversation already exists
            if not created:
                metadata = conversation.metadata or {}
                metadata.update({
                    'page_id': page.page_id,
                    'page_name': page.page_name,
                    'page_avatar': page.page_avatar or metadata.get('page_avatar', ''),
                })
                conversation.metadata = metadata
            
            print(f"✅ [DEBUG] Conversation {'created' if created else 'found'}: id={conversation.id}, mode={conversation.mode}")
            
            # Refresh conversation from database to get latest mode
            conversation.refresh_from_db()
            
            # Update last message time
            conversation.last_message_at = timezone.now()
            conversation.save()
            print(f"✅ [DEBUG] Conversation saved with metadata: {conversation.metadata}")
        except Exception as e:
            print(f"❌ Error creating/getting conversation: {str(e)}")
            import traceback
            print(f"❌ Traceback: {traceback.format_exc()}")
            logger.error(f"Error creating/getting conversation: {str(e)}", exc_info=True)
            return
        
        # ✅ Nếu message bị duplicate, chỉ log và return (không lưu message nữa)
        if is_duplicate:
            logger.info(f"✅ Duplicate message handled. Returning without saving message.")
            print(f"✅ Duplicate message handled, returning without saving message.")
            return
        
        # Save incoming message
        try:
            # ✅ Double check duplicate trước khi lưu
            if mid:
                existing_message = Message.objects.filter(
                    session_id=session_id,
                    direction='in',
                    raw__mid=mid
                ).first()
                if existing_message:
                    duplicate_msg = f"⚠️ Duplicate message detected before save (mid={mid}), skipping..."
                    logger.warning(duplicate_msg)
                    print(duplicate_msg)
                    return
            
            # Parse timestamp if available
            message_ts = timezone.now()
            if timestamp:
                try:
                    # Facebook timestamp is in seconds
                    message_ts = datetime.fromtimestamp(int(timestamp), tz=timezone.get_current_timezone())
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
                    **event,
                    'mid': mid,
                    'page_id': page_id_from_event or page_id,
                },
                ts=message_ts
            )
            print(f"✅ Message saved to database (mid={mid})")
            
            # ✅ Broadcast incoming message to WebSocket clients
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
            if 'duplicate' in str(e).lower() or 'unique' in str(e).lower():
                duplicate_msg = f"⚠️ Duplicate message caught by database (mid={mid}), skipping..."
                logger.warning(duplicate_msg)
                print(duplicate_msg)
                return
            print(f"❌ Error saving message: {str(e)}")
            import traceback
            print(f"❌ Traceback: {traceback.format_exc()}")
            logger.error(f"Error saving message: {str(e)}", exc_info=True)
        
        # Log using both logger and print
        log_msg = f"📨 Facebook message from {psid}: {text}"
        logger.info(log_msg)
        print(log_msg)
        
        try:
            mode_msg = f"📋 Conversation mode: {conversation.mode}, session_id: {session_id}"
            logger.info(mode_msg)
            print(mode_msg)
        except Exception as e:
            print(f"❌ Error getting conversation mode: {str(e)}")
            logger.error(f"Error getting conversation mode: {str(e)}", exc_info=True)
            return
        
        # Check conversation mode - only auto-reply if bot mode
        if conversation.mode == 'bot':
            bot_msg = f"🤖 Bot mode: Starting auto-reply flow..."
            logger.info(bot_msg)
            print(bot_msg)
            
            # Auto-reply via Flowise chatbot
            try:
                flowise_msg = f"🔄 Calling Flowise API for message: {text[:100]}..."
                logger.info(flowise_msg)
                print(flowise_msg)
                
                bot_reply = get_flowise_response(text, session_id)
                
                if bot_reply:
                    response_msg = f"✅ Flowise response received: {bot_reply[:100]}..."
                    logger.info(response_msg)
                    print(response_msg)
                    
                    # ✅ CHECK FOR DUPLICATE REPLY
                    reply_hash = hashlib.md5(f"{bot_reply[:200]}_{mid}".encode()).hexdigest()
                    
                    recent_reply = Message.objects.filter(
                        Q(session_id=session_id) &
                        Q(direction='out') &
                        (
                            Q(text=bot_reply) |
                            Q(raw__original_mid=mid) |
                            Q(raw__reply_hash=reply_hash)
                        ) &
                        Q(ts__gte=timezone.now() - timezone.timedelta(seconds=10))
                    ).first()
                    
                    if recent_reply:
                        duplicate_reply_msg = f"⚠️ Duplicate reply detected, skipping send (mid={mid}, reply_hash={reply_hash[:8]}...)"
                        logger.warning(duplicate_reply_msg)
                        print(duplicate_reply_msg)
                    else:
                        # Send reply via Facebook
                        send_msg = f"📤 Sending reply to Facebook user {psid}..."
                        logger.info(send_msg)
                        print(send_msg)
                        
                        send_result = page.send_text_message(psid, bot_reply)
                        
                        if send_result.get('success'):
                            # Save bot reply message
                            bot_reply_msg = Message.objects.create(
                                session_id=session_id,
                                direction='out',
                                type='text',
                                text=bot_reply,
                                raw={
                                    'source': 'flowise-bot',
                                    'page_id': page.page_id,
                                    'facebook_response': send_result,
                                    'reply_hash': reply_hash,
                                    'original_mid': mid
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
                            
                            success_msg = f"✅ Auto-replied to {psid} via Flowise: {bot_reply[:50]}..."
                            logger.info(success_msg)
                            print(success_msg)
                        else:
                            error_msg = f"❌ Failed to send Facebook reply: {send_result.get('error')}"
                            logger.error(error_msg)
                            print(error_msg)
                else:
                    warning_msg = f"⚠️ No response from Flowise for message: {text[:50]}..."
                    logger.warning(warning_msg)
                    print(warning_msg)
                    
                    # Send fallback message when Flowise fails
                    try:
                        fallback_msg = "Xin lỗi, hệ thống đang gặp sự cố tạm thời. Vui lòng thử lại sau hoặc liên hệ với chúng tôi qua hotline để được hỗ trợ nhanh nhất."
                        logger.info(f"📤 Sending fallback message to {psid}...")
                        print(f"📤 Sending fallback message to {psid}...")
                        
                        send_result = page.send_text_message(psid, fallback_msg)
                        
                        if send_result.get('success'):
                            Message.objects.create(
                                session_id=session_id,
                                direction='out',
                                type='text',
                                text=fallback_msg,
                                raw={
                                    'source': 'fallback-bot',
                                    'page_id': page.page_id,
                                    'facebook_response': send_result,
                                    'reason': 'Flowise API unavailable'
                                },
                                ts=timezone.now()
                            )
                            logger.info(f"✅ Sent fallback message to {psid}")
                            print(f"✅ Sent fallback message to {psid}")
                        else:
                            logger.error(f"❌ Failed to send fallback message: {send_result.get('error')}")
                            print(f"❌ Failed to send fallback message: {send_result.get('error')}")
                    except Exception as e:
                        logger.error(f"❌ Error sending fallback message: {str(e)}", exc_info=True)
                        print(f"❌ Error sending fallback message: {str(e)}")
                    
            except Exception as e:
                error_msg = f"❌ Error in auto-reply flow: {str(e)}"
                logger.error(error_msg, exc_info=True)
                print(error_msg)
                import traceback
                tb = traceback.format_exc()
                logger.error(f"❌ Traceback: {tb}")
                print(f"❌ Traceback: {tb}")
        else:
            # Human mode - agent will handle manually
            human_msg = f"👤 Human mode: Agent will handle message from {psid}"
            logger.info(human_msg)
            print(human_msg)
    
    except Exception as e:
        print(f"❌ [DEBUG] Exception in handle_user_message: {str(e)}")
        import traceback
        print(f"❌ [DEBUG] Traceback: {traceback.format_exc()}")
        logger.error(f"Exception in handle_user_message: {str(e)}", exc_info=True)


def handle_user_postback(page_id, event):
    """Handle user postback event (button clicks, etc.)"""
    sender = event.get('sender', {})
    psid = sender.get('id')
    postback = event.get('postback', {})
    payload = postback.get('payload', '')
    
    logger.info(f"Facebook postback from {psid}: {payload}")
    # TODO: Handle postback events if needed


def get_flowise_response(question, session_id):
    """
    Get response from Flowise chatbot API
    
    Args:
        question: User's question/message
        session_id: Conversation session ID for context
        
    Returns:
        str: Bot response text, or None if error
    """
    try:
        flowise_url = getattr(settings, 'FLOWISE_API_BASE', 'https://chat.mobilecity.vn/api/v1/prediction/')
        flow_id = getattr(settings, 'FLOWISE_FLOW_ID', 'a440ea50-86b3-4082-81ba-d169f8eae7a6')
        api_token = getattr(settings, 'FLOWISE_API_TOKEN', 'REQUIRED_FLOWISE_TOKEN_AT_RUNTIME')
        
        url = f"{flowise_url.rstrip('/')}/{flow_id}"
        
        headers = {
            'Content-Type': 'application/json',
            'Accept': 'application/json',
            'Authorization': f'Bearer {api_token}'
        }
        
        payload = {
            'question': question,
            'overrideConfig': {
                'sessionId': session_id
            }
        }
        
        api_msg = f"🤖 Calling Flowise API: url={url}, session_id={session_id}"
        logger.info(api_msg)
        print(api_msg)
        
        response = requests.post(
            url,
            json=payload,
            headers=headers,
            timeout=30
        )
        
        status_msg = f"📡 Flowise API response: status={response.status_code}"
        logger.info(status_msg)
        print(status_msg)
        
        if response.status_code == 200:
            try:
                data = response.json()
            except ValueError:
                logger.error(f"❌ Flowise API invalid JSON: {response.text[:200]}")
                print(f"❌ Flowise API invalid JSON: {response.text[:200]}")
                return None
            
            # Extract text from Flowise response
            if isinstance(data, dict):
                text = (
                    data.get('text') or
                    data.get('response') or
                    data.get('message') or
                    data.get('answer') or
                    str(data.get('data', ''))
                )
                
                if text:
                    text = str(text).strip()
                    response_msg = f"✅ Flowise text extracted: {text[:100]}..."
                    logger.info(response_msg)
                    print(response_msg)
                    return text
                else:
                    warning_msg = f"⚠️ Flowise response format unexpected: {json.dumps(data, ensure_ascii=False)[:200]}"
                    logger.warning(warning_msg)
                    print(warning_msg)
                    return None
            elif isinstance(data, str):
                return data.strip()
            else:
                logger.warning(f"⚠️ Flowise returned unexpected format: {type(data)}")
                print(f"⚠️ Flowise returned unexpected format: {type(data)}")
                return None
        else:
            try:
                error_data = response.json()
                error_message = error_data.get('message', response.text[:200])
                
                if 'quota' in error_message.lower() or '429' in error_message:
                    logger.error(f"❌ Flowise API quota exceeded: {error_message[:200]}")
                    print(f"❌ Flowise API quota exceeded: {error_message[:200]}")
                else:
                    error_msg = f"❌ Flowise API error: {response.status_code} - {error_message[:200]}"
                    logger.error(error_msg)
                    print(error_msg)
            except:
                error_msg = f"❌ Flowise API error: {response.status_code} - {response.text[:200]}"
                logger.error(error_msg)
                print(error_msg)
            
            return None
            
    except requests.exceptions.Timeout:
        error_msg = "❌ Flowise API timeout"
        logger.error(error_msg)
        print(error_msg)
        return None
    except requests.exceptions.RequestException as e:
        error_msg = f"❌ Flowise API request error: {str(e)}"
        logger.error(error_msg)
        print(error_msg)
        return None
    except Exception as e:
        error_msg = f"❌ Unexpected error calling Flowise: {str(e)}"
        logger.error(error_msg, exc_info=True)
        print(error_msg)
        import traceback
        print(f"❌ Traceback: {traceback.format_exc()}")
        return None

