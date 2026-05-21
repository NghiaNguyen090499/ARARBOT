"""
Facebook OAuth 2.0 Flow Implementation
Handles OAuth authentication for Facebook Pages
"""
import requests
import secrets
from urllib.parse import urlencode
from django.conf import settings
from django.utils import timezone
from datetime import timedelta


class FacebookOAuthClient:
    """
    Facebook OAuth 2.0 Client
    Handles authorization flow and token management
    """
    
    # Facebook OAuth endpoints
    AUTHORIZE_URL = 'https://www.facebook.com/v19.0/dialog/oauth'
    TOKEN_URL = 'https://graph.facebook.com/v19.0/oauth/access_token'
    
    def __init__(self, app_id, app_secret, redirect_uri=None):
        """
        Initialize OAuth client
        
        Args:
            app_id: Facebook App ID
            app_secret: Facebook App Secret
            redirect_uri: OAuth callback URL (optional, can be set later)
        """
        self.app_id = app_id
        self.app_secret = app_secret
        self.redirect_uri = redirect_uri or self._get_default_redirect_uri()
    
    def _get_default_redirect_uri(self):
        """Get default redirect URI from settings or construct from site domain"""
        # Try to get from settings
        redirect_uri = getattr(settings, 'FACEBOOK_OAUTH_REDIRECT_URI', None)
        if redirect_uri:
            return redirect_uri
        
        # Construct from ALLOWED_HOSTS
        # Prefer production domain if available (skip localhost)
        if settings.ALLOWED_HOSTS:
            # Check for production domain first (priority order)
            production_domains = ['chat.mobilecity.vn', 'www.chat.mobilecity.vn']
            for domain in production_domains:
                if domain in settings.ALLOWED_HOSTS:
                    return f'https://{domain}/facebook/oauth/callback/'
            
            # Skip localhost and use other domains
            for host in settings.ALLOWED_HOSTS:
                if host != '*' and host not in ['localhost', '127.0.0.1']:
                    # Use HTTPS for production domains
                    return f'https://{host}/facebook/oauth/callback/'
            
            # Only use localhost if no other domain available
            host = settings.ALLOWED_HOSTS[0]
            if host != '*' and host in ['localhost', '127.0.0.1']:
                protocol = 'http'
                port = ':8000' if settings.DEBUG else ''
                return f'{protocol}://{host}{port}/facebook/oauth/callback/'
        
        # Fallback to localhost for development
        return 'http://localhost:8000/facebook/oauth/callback/'
    
    def get_authorization_url(self, state=None, scopes=None):
        """
        Generate OAuth authorization URL
        
        Args:
            state: Optional state parameter for CSRF protection
            scopes: Optional list of permission scopes (default: pages_messaging, pages_manage_metadata)
            
        Returns:
            tuple: (authorization_url, state)
        """
        if state is None:
            state = secrets.token_urlsafe(32)
        
        if scopes is None:
            # Default scopes for Messenger
            scopes = [
                'pages_messaging',           # Send and receive messages
                'pages_manage_metadata',     # Manage page metadata
                'pages_read_engagement',     # Read page engagement
            ]
        
        params = {
            'client_id': self.app_id,
            'redirect_uri': self.redirect_uri,
            'state': state,
            'scope': ','.join(scopes),
            'response_type': 'code',
        }
        
        url = f"{self.AUTHORIZE_URL}?{urlencode(params)}"
        return url, state
    
    def exchange_code_for_token(self, code):
        """
        Exchange authorization code for access token
        
        Args:
            code: Authorization code from OAuth callback
            
        Returns:
            dict: Token response with access_token, expires_in
                  or error dict if failed
        """
        import logging
        logger = logging.getLogger(__name__)
        
        try:
            logger.info(f'Exchanging code for token: app_id={self.app_id}, code_length={len(code) if code else 0}')
            
            # Ensure app_id is string
            app_id_str = str(self.app_id).strip()
            app_secret_str = str(self.app_secret).strip() if self.app_secret else ''
            
            # Log app_secret preview for verification
            app_secret_preview = f"{app_secret_str[:4]}...{app_secret_str[-4:]}" if len(app_secret_str) > 8 else "***"
            logger.info(f'[DEBUG] Sending token request: app_id={app_id_str}, app_secret_length={len(app_secret_str)}, app_secret_preview={app_secret_preview}')
            
            # Facebook uses GET request for token exchange
            response = requests.get(
                self.TOKEN_URL,
                params={
                    'client_id': app_id_str,
                    'client_secret': app_secret_str,
                    'redirect_uri': self.redirect_uri,
                    'code': code
                },
                timeout=10
            )
            
            logger.info(f'Token exchange response: status={response.status_code}')
            
            if response.status_code == 200:
                data = response.json()
                logger.info(f'Token response data: {data}')
                
                # Check for error in response
                if 'error' in data:
                    error_msg = data.get('error', {}).get('message', 'Unknown error')
                    error_code = data.get('error', {}).get('code', 'N/A')
                    logger.error(f'Facebook API error: {error_msg} (code: {error_code}), full response: {data}')
                    return {
                        'success': False,
                        'error': error_msg,
                        'error_code': error_code,
                        'full_response': data
                    }
                
                # Success
                access_token = data.get('access_token')
                expires_in = data.get('expires_in', 5184000)  # 60 days default
                
                logger.info(f'Token exchange successful: has_access_token={access_token is not None}, expires_in={expires_in}')
                
                return {
                    'success': True,
                    'access_token': access_token,
                    'expires_in': expires_in,
                }
            else:
                logger.error(f'HTTP error: status={response.status_code}, response={response.text[:200]}')
                return {
                    'success': False,
                    'error': f'HTTP {response.status_code}: {response.text[:200]}',
                    'response': response.text
                }
                
        except Exception as e:
            logger.error(f'Exception in exchange_code_for_token: {str(e)}')
            import traceback
            logger.error(traceback.format_exc())
            return {
                'success': False,
                'error': str(e)
            }
    
    def get_long_lived_token(self, short_lived_token):
        """
        Exchange short-lived token for long-lived token
        
        Args:
            short_lived_token: Short-lived access token
            
        Returns:
            dict: Long-lived token response or error dict
        """
        import logging
        logger = logging.getLogger(__name__)
        
        try:
            response = requests.get(
                'https://graph.facebook.com/v19.0/oauth/access_token',
                params={
                    'grant_type': 'fb_exchange_token',
                    'client_id': self.app_id,
                    'client_secret': self.app_secret,
                    'fb_exchange_token': short_lived_token
                },
                timeout=10
            )
            
            if response.status_code == 200:
                data = response.json()
                
                if 'error' in data:
                    return {
                        'success': False,
                        'error': data.get('error', {}).get('message', 'Unknown error'),
                        'error_code': data.get('error', {}).get('code')
                    }
                
                return {
                    'success': True,
                    'access_token': data.get('access_token'),
                    'expires_in': data.get('expires_in', 5184000),
                }
            else:
                return {
                    'success': False,
                    'error': f'HTTP {response.status_code}',
                    'response': response.text
                }
                
        except Exception as e:
            return {
                'success': False,
                'error': str(e)
            }
    
    def get_user_pages(self, access_token):
        """
        Get list of pages that user manages
        
        Args:
            access_token: User access token
            
        Returns:
            dict: List of pages or error dict
        """
        import logging
        logger = logging.getLogger(__name__)
        
        try:
            logger.info('Getting user pages from Facebook API...')
            
            response = requests.get(
                'https://graph.facebook.com/v19.0/me/accounts',
                params={
                    'access_token': access_token,
                    'fields': 'id,name,access_token,picture'
                },
                timeout=10
            )
            
            logger.info(f'User pages response: status={response.status_code}')
            
            if response.status_code == 200:
                data = response.json()
                
                if 'error' in data:
                    error_msg = data.get('error', {}).get('message', 'Unknown error')
                    error_code = data.get('error', {}).get('code')
                    logger.error(f'Facebook API error when getting pages: {error_msg} (code: {error_code})')
                    return {
                        'success': False,
                        'error': error_msg,
                        'error_code': error_code
                    }
                
                pages = data.get('data', [])
                logger.info(f'User pages obtained: {len(pages)} pages')
                
                return {
                    'success': True,
                    'pages': pages
                }
            else:
                logger.error(f'HTTP error when getting pages: status={response.status_code}, response={response.text[:200]}')
                return {
                    'success': False,
                    'error': f'HTTP {response.status_code}: {response.text[:200]}'
                }
                
        except Exception as e:
            logger.error(f'Exception in get_user_pages: {str(e)}')
            import traceback
            logger.error(traceback.format_exc())
            return {
                'success': False,
                'error': str(e)
            }


def create_or_update_page_from_oauth(app_id, app_secret, code, page_id=None):
    """
    Helper function to create or update FacebookPage from OAuth code
    
    Args:
        app_id: Facebook App ID
        app_secret: Facebook App Secret
        code: Authorization code from OAuth callback
        page_id: Optional specific page ID to connect (if None, uses first page)
        
    Returns:
        tuple: (FacebookPage instance or None, error message or None)
    """
    import logging
    import traceback
    logger = logging.getLogger(__name__)
    
    logger.info(f'[DEBUG] create_or_update_page_from_oauth called: app_id={app_id}, code_length={len(code) if code else 0}, page_id={page_id}')
    
    try:
        from core.facebook_models import FacebookPage
        
        logger.info(f'Creating/updating Page from OAuth: app_id={app_id}, code_length={len(code) if code else 0}')
        
        # Initialize OAuth client
        oauth_client = FacebookOAuthClient(app_id, app_secret)
        
        # Exchange code for token
        logger.info('Exchanging authorization code for access token...')
        token_response = oauth_client.exchange_code_for_token(code)
        
        if not token_response.get('success'):
            error_msg = token_response.get('error') or 'Failed to get access token'
            error_code = token_response.get('error_code', 'N/A')
            logger.error(f'Failed to exchange code for token: {error_msg} (code: {error_code})')
            return None, f'Failed to get access token: {error_msg} (error code: {error_code})'
        
        user_access_token = token_response.get('access_token')
        expires_in = token_response.get('expires_in', 5184000)
        
        if not user_access_token:
            logger.error('User access token is None after exchange')
            return None, 'User access token is None after exchange'
        
        logger.info(f'User access token obtained successfully, expires_in={expires_in}')
        
        # Exchange for long-lived token
        logger.info('Exchanging for long-lived token...')
        long_lived_response = oauth_client.get_long_lived_token(user_access_token)
        
        if long_lived_response.get('success'):
            user_access_token = long_lived_response.get('access_token')
            expires_in = long_lived_response.get('expires_in', 5184000)
            logger.info(f'Long-lived token obtained, expires_in={expires_in}')
        
        # Get user pages
        logger.info('Getting user pages from Facebook API...')
        pages_response = oauth_client.get_user_pages(user_access_token)
        
        if not pages_response.get('success'):
            error_msg = pages_response.get('error') or 'Failed to get user pages'
            logger.error(f'Failed to get user pages: {error_msg}')
            return None, f'Failed to get user pages: {error_msg}'
        
        pages = pages_response.get('pages', [])
        if not pages:
            logger.error('No pages found for user')
            return None, 'No pages found. Please make sure you have a Facebook Page and granted page permissions.'
        
        # Use specified page_id or first page
        selected_page = None
        if page_id:
            for page in pages:
                if page.get('id') == page_id:
                    selected_page = page
                    break
            if not selected_page:
                return None, f'Page {page_id} not found in user pages'
        else:
            selected_page = pages[0]
        
        page_id = selected_page.get('id')
        page_name = selected_page.get('name', '')
        page_access_token = selected_page.get('access_token', '')
        picture = selected_page.get('picture', {})
        page_avatar = picture.get('data', {}).get('url') if picture else None
        
        if not page_id:
            logger.error('Page ID is None after getting pages')
            return None, 'Page ID is None after getting pages'
        
        logger.info(f'Page info obtained: page_id={page_id}, name={page_name}')
        
        # Create or update Page
        logger.info(f'Creating/updating Page in database: page_id={page_id}')
        try:
            page, created = FacebookPage.objects.update_or_create(
                page_id=page_id,
                defaults={
                    'page_name': page_name,
                    'page_avatar': page_avatar,
                    'app_id': app_id,
                    'app_secret': app_secret,
                    'page_access_token': page_access_token,
                    'user_access_token': user_access_token,
                    'token_expires_at': timezone.now() + timedelta(seconds=expires_in),
                    'status': 'active',
                    'is_active': True,
                    'metadata': {
                        'pages_count': len(pages),
                    },
                    'last_sync_at': timezone.now(),
                }
            )
            logger.info(f'Page saved successfully: page_id={page.page_id}, created={created}')
            return page, None
        except Exception as db_error:
            logger.error(f'Database error when saving Page: {str(db_error)}')
            logger.error(traceback.format_exc())
            return None, f'Database error: {str(db_error)}'
        
    except Exception as e:
        logger.error(f'Unexpected error in create_or_update_page_from_oauth: {str(e)}')
        logger.error(traceback.format_exc())
        return None, f'Unexpected error: {str(e)}'

