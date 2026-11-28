"""
Integration layer for external messaging platforms (Facebook, Zalo)
"""
import requests
import logging
from django.conf import settings

logger = logging.getLogger(__name__)


def _scope_channel_connections(queryset, user, connection_label):
    if not user or not getattr(user, 'is_authenticated', False):
        return queryset, 'anonymous-or-system'

    from core.admin_models import get_user_company

    company = get_user_company(user)
    if company:
        company_qs = queryset.filter(company=company)
        if company_qs.exists():
            return company_qs, f'company:{company.slug or company.id}'

    owner_qs = queryset.filter(user=user)
    if owner_qs.exists():
        return owner_qs, f'user:{user.username}'

    if getattr(user, 'is_superuser', False):
        return queryset, f'superuser:{user.username}'

    logger.warning(
        "No %s connection visible for user=%s company=%s",
        connection_label,
        user.username,
        getattr(company, 'slug', None),
    )
    return queryset.none(), f'no-access:{user.username}'


def send_facebook_message(psid, text, attachments=None, page_id=None, user=None, messaging_type=None):
    """
    Send message to Facebook user via Graph API
    
    Args:
        psid: Page-scoped user ID
        text: Message text
        attachments: Optional list of attachment URLs
        page_id: Optional Facebook Page ID (from conversation.metadata.page_id)
        user: Optional user to filter Pages (if None, uses any active Page)
        
    Returns:
        (success: bool, response_data: dict)
    """
    # Import here to avoid circular dependency
    from core.facebook_models import FacebookPage

    active_pages = FacebookPage.objects.filter(is_active=True)
    scoped_pages, scope_label = _scope_channel_connections(active_pages, user, 'facebook')

    page = None
    if page_id:
        page = scoped_pages.filter(page_id=page_id).first()
        if page:
            logger.info(
                "📱 Using Page %s (%s) for user %s via %s",
                page_id,
                page.page_name,
                psid,
                scope_label,
            )
        else:
            matching_page = active_pages.filter(page_id=page_id).first()
            if matching_page:
                error_msg = (
                    f"Facebook Page {page_id} is connected but not accessible for this account."
                )
            else:
                error_msg = f"Facebook Page {page_id} not found or inactive."
            logger.error("❌ %s scope=%s", error_msg, scope_label)
            return False, {"error": error_msg}
    else:
        page = scoped_pages.first()
        if page:
            logger.info(
                "📱 Using first active Page %s (%s) for user %s via %s",
                page.page_id,
                page.page_name,
                psid,
                scope_label,
            )
    
    if not page:
        error_msg = "No active Facebook Page found. Please connect a Facebook Page via OAuth first."
        logger.error(f"❌ {error_msg}")
        logger.error(f"   Available Pages: {FacebookPage.objects.count()}")
        logger.error(f"   Active Pages: {FacebookPage.objects.filter(is_active=True).count()}")
        return False, {"error": error_msg}
    
    # Check if Page has access token before attempting to send
    if not page.page_access_token:
        error_msg = f"Page {page.page_id} ({page.page_name}) has no page access token. Please complete OAuth flow at /facebook/oauth/connect/"
        logger.error(f"❌ {error_msg}")
        logger.error(f"   Page status: {page.status}, is_active: {page.is_active}")
        return False, {"error": error_msg}
    
    # Use Page's send_text_message method
    result = (
        page.send_text_message(psid, text, messaging_type=messaging_type)
        if messaging_type else page.send_text_message(psid, text)
    )
    
    if result.get('success'):
        return True, result
    else:
        error_msg = result.get('error') or result.get('message', 'Unknown error')
        logger.error(f"❌ Failed to send Facebook message to {psid}: {error_msg}")
        logger.error(f"   Page: {page.page_id} ({page.page_name}), Status: {page.status}")
        return False, result


def send_zalo_message(user_id, text, attachments=None, oa_id=None, user=None):
    """
    Send message to Zalo user via OA API
    
    Args:
        user_id: Zalo user ID
        text: Message text
        attachments: Optional list of attachment URLs
        oa_id: Optional Zalo OA ID (from conversation.metadata.oa_id)
        user: Optional user to filter OAs (if None, uses any active OA)
        
    Returns:
        (success: bool, response_data: dict)
    """
    # Import here to avoid circular dependency
    from core.zalo_models import ZaloOfficialAccount

    active_oas = ZaloOfficialAccount.objects.filter(is_active=True)
    scoped_oas, scope_label = _scope_channel_connections(active_oas, user, 'zalo')

    oa = None
    if oa_id:
        oa = scoped_oas.filter(oa_id=oa_id).first()
        if oa:
            logger.info(
                "📱 Using OA %s (%s) for user %s via %s",
                oa_id,
                oa.oa_name,
                user_id,
                scope_label,
            )
        else:
            matching_oa = active_oas.filter(oa_id=oa_id).first()
            if matching_oa:
                error_msg = f"Zalo OA {oa_id} is connected but not accessible for this account."
            else:
                error_msg = f"Zalo OA {oa_id} not found or inactive."
            logger.error("❌ %s scope=%s", error_msg, scope_label)
            return False, {"error": error_msg}
    else:
        oa = scoped_oas.first()
        if oa:
            logger.info(
                "📱 Using first active OA %s (%s) for user %s via %s",
                oa.oa_id,
                oa.oa_name,
                user_id,
                scope_label,
            )
    
    if not oa:
        error_msg = "No active Zalo OA found. Please connect a Zalo OA via OAuth first."
        logger.error(f"❌ {error_msg}")
        logger.error(f"   Available OAs: {ZaloOfficialAccount.objects.count()}")
        logger.error(f"   Active OAs: {ZaloOfficialAccount.objects.filter(is_active=True).count()}")
        return False, {"error": error_msg}
    
    # Check if OA has access token before attempting to send
    if not oa.access_token:
        error_msg = f"OA {oa.oa_id} ({oa.oa_name}) has no access token. Please complete OAuth flow at /zalo/oauth/connect/"
        logger.error(f"❌ {error_msg}")
        logger.error(f"   OA status: {oa.status}, is_active: {oa.is_active}")
        return False, {"error": error_msg}
    
    # Use OA's send_text_message method
    result = oa.send_text_message(user_id, text)
    
    if result.get('success'):
        return True, result
    else:
        error_msg = result.get('error') or result.get('message', 'Unknown error')
        logger.error(f"❌ Failed to send Zalo message to {user_id}: {error_msg}")
        logger.error(f"   OA: {oa.oa_id} ({oa.oa_name}), Status: {oa.status}")
        return False, result


def send_message_by_channel(channel, user_id, text, attachments=None, conversation=None, user=None,
                            messaging_type=None):
    """
    Universal message sender - routes to appropriate channel
    
    Args:
        channel: 'facebook', 'zalo', or 'web'
        user_id: Platform-specific user ID
        text: Message text
        attachments: Optional list of attachments
        conversation: Optional Conversation object (for getting OA info from metadata)
        user: Optional user to filter Pages/OAs (if None, uses any active Page/OA)
        
    Returns:
        (success: bool, response_data: dict)
    """
    if channel == 'facebook':
        # Get page_id from conversation metadata if available
        page_id = None
        if conversation and conversation.metadata:
            page_id = conversation.metadata.get('page_id')
        if messaging_type:
            return send_facebook_message(
                user_id, text, attachments, page_id=page_id, user=user, messaging_type=messaging_type,
            )
        return send_facebook_message(user_id, text, attachments, page_id=page_id, user=user)
    elif channel == 'zalo':
        # Get oa_id from conversation metadata if available
        oa_id = None
        if conversation and conversation.metadata:
            oa_id = conversation.metadata.get('oa_id')
        return send_zalo_message(user_id, text, attachments, oa_id=oa_id, user=user)
    elif channel == 'web':
        # Web widget - no actual sending needed, just return success
        # Messages are displayed via polling in the widget
        logger.info(f"Web channel message for {user_id}: {text}")
        return True, {"channel": "web", "user_id": user_id, "text": text}
    else:
        logger.error(f"Unknown channel: {channel}")
        return False, {"error": f"Unknown channel: {channel}"}


def send_attachment_by_channel(channel, user_id, media_url, media_type='image',
                               conversation=None, user=None):
    """
    Gửi file đính kèm tới khách qua đúng kênh của hội thoại.

    Args:
        channel: 'facebook', 'zalo' hoặc 'web'
        user_id: ID người nhận theo nền tảng
        media_url: URL công khai của file (Facebook/Zalo sẽ tự tải về)
        media_type: image | video | audio | file (Zalo chỉ hỗ trợ image)
        conversation: Conversation để lấy page_id/oa_id từ metadata
        user: user để giới hạn Page/OA theo quyền

    Returns:
        (success: bool, response_data: dict)
    """
    metadata = conversation.metadata if conversation and isinstance(conversation.metadata, dict) else {}

    if channel == 'facebook':
        from core.facebook_models import FacebookPage

        page_id = metadata.get('page_id')
        active_pages = FacebookPage.objects.filter(is_active=True)
        scoped_pages, scope_label = _scope_channel_connections(active_pages, user, 'facebook')
        page = scoped_pages.filter(page_id=page_id).first() if page_id else scoped_pages.first()

        if not page:
            error_msg = (
                f"Facebook Page {page_id} not accessible for this account."
                if page_id else
                "No active Facebook Page found."
            )
            logger.error("❌ %s scope=%s", error_msg, scope_label)
            return False, {"error": error_msg}

        result = page.send_attachment(user_id, media_url, media_type=media_type)
        return bool(result.get('success')), result

    if channel == 'zalo':
        from core.zalo_models import ZaloOfficialAccount

        if media_type != 'image':
            return False, {"error": "Zalo OA chỉ hỗ trợ gửi ảnh từ dashboard."}

        oa_id = metadata.get('oa_id')
        active_oas = ZaloOfficialAccount.objects.filter(is_active=True)
        scoped_oas, scope_label = _scope_channel_connections(active_oas, user, 'zalo')
        oa = scoped_oas.filter(oa_id=oa_id).first() if oa_id else scoped_oas.first()

        if not oa:
            error_msg = (
                f"Zalo OA {oa_id} not accessible for this account."
                if oa_id else
                "No active Zalo OA found."
            )
            logger.error("❌ %s scope=%s", error_msg, scope_label)
            return False, {"error": error_msg}

        result = oa.send_image_message(user_id, media_url)
        return bool(result.get('success')), result

    if channel == 'web':
        # Widget web đọc tin nhắn từ DB nên không cần gọi API ngoài.
        logger.info("Web channel attachment for %s: %s", user_id, media_url)
        return True, {"channel": "web", "user_id": user_id, "url": media_url}

    logger.error("Unknown channel: %s", channel)
    return False, {"error": f"Unknown channel: {channel}"}
