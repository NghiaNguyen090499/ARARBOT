"""
Integration layer for external messaging platforms (Facebook, Zalo)
"""
import requests
import logging
from django.conf import settings

logger = logging.getLogger(__name__)


def send_facebook_message(psid, text, attachments=None, page_id=None):
    """
    Send message to Facebook user via Graph API
    
    Args:
        psid: Page-scoped user ID
        text: Message text
        attachments: Optional list of attachment URLs
        page_id: Optional Facebook Page ID (from conversation.metadata.page_id)
        
    Returns:
        (success: bool, response_data: dict)
    """
    # Import here to avoid circular dependency
    from core.facebook_models import FacebookPage
    
    # Get Page from database
    page = None
    if page_id:
        try:
            page = FacebookPage.objects.get(page_id=page_id, is_active=True)
            logger.info(f"📱 Using Page {page_id} ({page.page_name}) for user {psid}")
        except FacebookPage.DoesNotExist:
            logger.warning(f"⚠️ Page {page_id} not found or inactive, trying first active Page")
    
    # Fallback to first active Page if not specified or not found
    if not page:
        page = FacebookPage.objects.filter(is_active=True).first()
        if page:
            logger.info(f"📱 Using first active Page {page.page_id} ({page.page_name}) for user {psid}")
    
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
    result = page.send_text_message(psid, text)
    
    if result.get('success'):
        return True, result
    else:
        error_msg = result.get('error') or result.get('message', 'Unknown error')
        logger.error(f"❌ Failed to send Facebook message to {psid}: {error_msg}")
        logger.error(f"   Page: {page.page_id} ({page.page_name}), Status: {page.status}")
        return False, result


def send_zalo_message(user_id, text, attachments=None, oa_id=None):
    """
    Send message to Zalo user via OA API
    
    Args:
        user_id: Zalo user ID
        text: Message text
        attachments: Optional list of attachment URLs
        oa_id: Optional Zalo OA ID (from conversation.metadata.oa_id)
        
    Returns:
        (success: bool, response_data: dict)
    """
    # Import here to avoid circular dependency
    from core.zalo_models import ZaloOfficialAccount
    
    # Get OA from database
    oa = None
    if oa_id:
        try:
            oa = ZaloOfficialAccount.objects.get(oa_id=oa_id, is_active=True)
            logger.info(f"📱 Using OA {oa_id} ({oa.oa_name}) for user {user_id}")
        except ZaloOfficialAccount.DoesNotExist:
            logger.warning(f"⚠️ OA {oa_id} not found or inactive, trying first active OA")
    
    # Fallback to first active OA if not specified or not found
    if not oa:
        oa = ZaloOfficialAccount.objects.filter(is_active=True).first()
        if oa:
            logger.info(f"📱 Using first active OA {oa.oa_id} ({oa.oa_name}) for user {user_id}")
    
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


def send_message_by_channel(channel, user_id, text, attachments=None, conversation=None):
    """
    Universal message sender - routes to appropriate channel
    
    Args:
        channel: 'facebook', 'zalo', or 'web'
        user_id: Platform-specific user ID
        text: Message text
        attachments: Optional list of attachments
        conversation: Optional Conversation object (for getting OA info from metadata)
        
    Returns:
        (success: bool, response_data: dict)
    """
    if channel == 'facebook':
        # Get page_id from conversation metadata if available
        page_id = None
        if conversation and conversation.metadata:
            page_id = conversation.metadata.get('page_id')
        return send_facebook_message(user_id, text, attachments, page_id=page_id)
    elif channel == 'zalo':
        # Get oa_id from conversation metadata if available
        oa_id = None
        if conversation and conversation.metadata:
            oa_id = conversation.metadata.get('oa_id')
        return send_zalo_message(user_id, text, attachments, oa_id=oa_id)
    elif channel == 'web':
        # Web widget - no actual sending needed, just return success
        # Messages are displayed via polling in the widget
        logger.info(f"Web channel message for {user_id}: {text}")
        print(f"[WEB] Message for user {user_id}: {text}")
        return True, {"channel": "web", "user_id": user_id, "text": text}
    else:
        logger.error(f"Unknown channel: {channel}")
        return False, {"error": f"Unknown channel: {channel}"}

