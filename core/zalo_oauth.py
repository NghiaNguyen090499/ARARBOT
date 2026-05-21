"""
Zalo OAuth 2.0 Flow Implementation
Handles OAuth authentication for Zalo Official Accounts
Supports PKCE (Proof Key for Code Exchange) for enhanced security
"""
import requests
import secrets
import hashlib
import base64
from urllib.parse import urlencode
from django.conf import settings
from django.utils import timezone
from datetime import timedelta


class ZaloOAuthClient:
    """
    Zalo OAuth 2.0 Client
    Handles authorization flow and token management
    """
    
    # Zalo OAuth endpoints
    AUTHORIZE_URL = 'https://oauth.zaloapp.com/v4/oa/permission'
    TOKEN_URL = 'https://oauth.zaloapp.com/v4/oa/access_token'
    
    def __init__(self, app_id, app_secret, redirect_uri=None):
        """
        Initialize OAuth client
        
        Args:
            app_id: Zalo App ID
            app_secret: Zalo App Secret
            redirect_uri: OAuth callback URL (optional, can be set later)
        """
        self.app_id = app_id
        self.app_secret = app_secret
        self.redirect_uri = redirect_uri or self._get_default_redirect_uri()
    
    def _get_default_redirect_uri(self):
        """Get default redirect URI from settings or construct from site domain"""
        # Try to get from settings
        redirect_uri = getattr(settings, 'ZALO_OAUTH_REDIRECT_URI', None)
        if redirect_uri:
            return redirect_uri
        
        # Construct from ALLOWED_HOSTS
        # Prefer production domain if available (skip localhost)
        if settings.ALLOWED_HOSTS:
            # Check for production domain first (priority order)
            production_domains = ['chat.mobilecity.vn', 'www.chat.mobilecity.vn']
            for domain in production_domains:
                if domain in settings.ALLOWED_HOSTS:
                    return f'https://{domain}/zalo/oauth/callback/'
            
            # Skip localhost and use other domains
            for host in settings.ALLOWED_HOSTS:
                if host != '*' and host not in ['localhost', '127.0.0.1']:
                    # Use HTTPS for production domains
                    return f'https://{host}/zalo/oauth/callback/'
            
            # Only use localhost if no other domain available
            host = settings.ALLOWED_HOSTS[0]
            if host != '*' and host in ['localhost', '127.0.0.1']:
                protocol = 'http'
                port = ':8000' if settings.DEBUG else ''
                return f'{protocol}://{host}{port}/zalo/oauth/callback/'
        
        # Fallback to localhost for development
        return 'http://localhost:8000/zalo/oauth/callback/'
    
    def generate_code_verifier_and_challenge(self):
        """
        Generate PKCE code verifier and code challenge
        
        Returns:
            tuple: (code_verifier, code_challenge)
        """
        # Generate code verifier: 43 characters, alphanumeric + '-' + '_'
        code_verifier = secrets.token_urlsafe(32)[:43]
        
        # Generate code challenge: SHA256 hash of code_verifier, then base64url encode
        code_verifier_bytes = code_verifier.encode('ascii')
        sha256_hash = hashlib.sha256(code_verifier_bytes).digest()
        code_challenge = base64.urlsafe_b64encode(sha256_hash).decode('ascii').rstrip('=')
        
        return code_verifier, code_challenge
    
    def get_authorization_url(self, state=None, code_challenge=None, code_verifier=None):
        """
        Generate OAuth authorization URL with PKCE support
        
        Args:
            state: Optional state parameter for CSRF protection
            code_challenge: Optional code challenge for PKCE (will be generated if not provided)
            code_verifier: Optional code verifier for PKCE (will be generated if not provided)
            
        Returns:
            tuple: (authorization_url, state, code_verifier)
        """
        if state is None:
            state = secrets.token_urlsafe(32)
        
        # Generate PKCE parameters if not provided
        if code_verifier is None or code_challenge is None:
            code_verifier, code_challenge = self.generate_code_verifier_and_challenge()
        
        params = {
            'app_id': self.app_id,
            'redirect_uri': self.redirect_uri,
            'state': state,
            'code_challenge': code_challenge,  # Add PKCE code challenge
        }
        
        url = f"{self.AUTHORIZE_URL}?{urlencode(params)}"
        return url, state, code_verifier
    
    def exchange_code_for_token(self, code, code_verifier=None):
        """
        Exchange authorization code for access token with PKCE support
        
        Args:
            code: Authorization code from OAuth callback
            code_verifier: Code verifier for PKCE (required if PKCE was used)
            
        Returns:
            dict: Token response with access_token, refresh_token, expires_in
                  or error dict if failed
        """
        import logging
        logger = logging.getLogger(__name__)
        
        try:
            logger.info(f'Exchanging code for token: app_id={self.app_id}, app_id_type={type(self.app_id)}, code_length={len(code) if code else 0}')
            
            # Ensure app_id is string (Zalo API may require string format)
            app_id_str = str(self.app_id).strip()
            app_secret_str = str(self.app_secret).strip() if self.app_secret else ''
            
            # Log app_secret preview for verification (first 4 + last 4 chars)
            app_secret_preview = f"{app_secret_str[:4]}...{app_secret_str[-4:]}" if len(app_secret_str) > 8 else "***"
            logger.info(f'[DEBUG] Sending token request: app_id={app_id_str}, app_secret_length={len(app_secret_str)}, app_secret_preview={app_secret_preview}')
            logger.info(f'[DEBUG] Token URL: {self.TOKEN_URL}')
            logger.info(f'[DEBUG] Request data: app_id={app_id_str}, app_secret={app_secret_preview}, grant_type=authorization_code, code_length={len(code) if code else 0}')
            logger.info(f'[DEBUG] Request headers: Content-Type=application/x-www-form-urlencoded, secret_key={app_secret_preview}')
            
            # Prepare request data (URL-encoded format as per Zalo API docs)
            request_data = {
                'app_id': app_id_str,
                'code': code,
                'grant_type': 'authorization_code'
            }
            
            # Add code_verifier if PKCE is used
            if code_verifier:
                request_data['code_verifier'] = code_verifier
                logger.info(f'[DEBUG] Using PKCE: code_verifier_length={len(code_verifier)}')
            
            # Zalo API requires application/x-www-form-urlencoded, not JSON!
            # According to Zalo docs: Content-Type: application/x-www-form-urlencoded
            response = requests.post(
                self.TOKEN_URL,
                data=request_data,  # Use data= instead of json= for URL-encoded
                headers={
                    'secret_key': app_secret_str,  # In header (standard format)
                    'Content-Type': 'application/x-www-form-urlencoded'
                },
                timeout=10
            )
            
            # Log the actual request payload for debugging
            logger.info(f'[DEBUG] Request payload: app_id={app_id_str}, app_secret_length={len(app_secret_str)}, code_length={len(code) if code else 0}, content_type=application/x-www-form-urlencoded')
            
            logger.info(f'Token exchange response: status={response.status_code}')
            logger.info(f'[DEBUG] Token exchange response: status={response.status_code}')
            
            if response.status_code == 200:
                data = response.json()
                logger.info(f'Token response data: {data}')
                logger.info(f'[DEBUG] Token response data: {data}')
                
                # Check for error in response
                error_code = data.get('error', 0)
                if error_code != 0:
                    error_msg = data.get('message') or data.get('error_description') or f'Zalo API error code: {error_code}'
                    logger.error(f'Zalo API error: {error_msg} (code: {error_code}), full response: {data}')
                    logger.error(f'[DEBUG] Zalo API error: {error_msg} (code: {error_code})')
                    logger.error(f'[DEBUG] Full response: {data}')
                    return {
                        'success': False,
                        'error': error_msg,
                        'error_code': error_code,
                        'full_response': data
                    }
                
                # Success
                access_token = data.get('access_token')
                refresh_token = data.get('refresh_token')
                # Zalo API returns expires_in as string, convert to int
                expires_in_str = data.get('expires_in', '7776000')
                expires_in = int(expires_in_str) if isinstance(expires_in_str, str) else expires_in_str
                
                # Log expires_in chi tiết để debug
                expires_in_days = expires_in // 86400 if expires_in else 0
                expires_in_hours = (expires_in % 86400) // 3600 if expires_in else 0
                logger.info(f'Token exchange successful: has_access_token={access_token is not None}, has_refresh_token={refresh_token is not None}, expires_in={expires_in} seconds ({expires_in_days} days {expires_in_hours} hours)')
                if expires_in < 7776000:  # Cảnh báo nếu expires_in < 90 ngày
                    logger.warning(f'⚠️  WARNING: expires_in={expires_in} seconds ({expires_in_days} days) is less than expected 90 days (7776000 seconds)!')
                
                return {
                    'success': True,
                    'access_token': access_token,
                    'refresh_token': refresh_token,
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
    
    def refresh_access_token(self, refresh_token):
        """
        Refresh access token using refresh token
        
        Args:
            refresh_token: Refresh token from previous OAuth flow
            
        Returns:
            dict: New token response or error dict
        """
        try:
            response = requests.post(
                self.TOKEN_URL,
                json={
                    'app_id': self.app_id,
                    'refresh_token': refresh_token,
                    'grant_type': 'refresh_token'
                },
                headers={
                    'secret_key': self.app_secret,
                    'Content-Type': 'application/json'
                },
                timeout=10
            )
            
            if response.status_code == 200:
                data = response.json()
                
                if data.get('error') != 0:
                    return {
                        'success': False,
                        'error': data.get('message', 'Unknown error'),
                        'error_code': data.get('error')
                    }
                
                return {
                    'success': True,
                    'access_token': data.get('access_token'),
                    'refresh_token': data.get('refresh_token'),
                    'expires_in': data.get('expires_in', 7776000),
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
    
    def get_oa_info(self, access_token):
        """
        Get OA information using access token
        
        Args:
            access_token: Valid access token
            
        Returns:
            dict: OA information or error dict
        """
        import logging
        logger = logging.getLogger(__name__)
        
        try:
            logger.info('Getting OA info from Zalo API...')
            
            response = requests.get(
                'https://openapi.zalo.me/v2.0/oa/getoa',
                headers={'access_token': access_token},
                timeout=10
            )
            
            logger.info(f'OA info response: status={response.status_code}')
            logger.info(f'[DEBUG] OA info response: status={response.status_code}')
            
            if response.status_code == 200:
                data = response.json()
                logger.info(f'OA info response data: {data}')
                logger.info(f'[DEBUG] OA info response data: {data}')
                
                if data.get('error') != 0:
                    error_msg = data.get('message', 'Unknown error')
                    error_code = data.get('error')
                    logger.error(f'Zalo API error when getting OA info: {error_msg} (code: {error_code})')
                    return {
                        'success': False,
                        'error': error_msg,
                        'error_code': error_code
                    }
                
                oa_data = data.get('data', {})
                oa_id = oa_data.get('oa_id')
                logger.info(f'OA info obtained: oa_id={oa_id}, name={oa_data.get("name", "N/A")}')
                
                return {
                    'success': True,
                    'oa_id': oa_id,
                    'name': oa_data.get('name'),
                    'avatar': oa_data.get('avatar'),
                    'description': oa_data.get('description'),
                    'num_follower': oa_data.get('num_follower', 0),
                    'oa_type': oa_data.get('oa_type', 0),
                }
            else:
                logger.error(f'HTTP error when getting OA info: status={response.status_code}, response={response.text[:200]}')
                return {
                    'success': False,
                    'error': f'HTTP {response.status_code}: {response.text[:200]}'
                }
                
        except Exception as e:
            logger.error(f'Exception in get_oa_info: {str(e)}')
            import traceback
            logger.error(traceback.format_exc())
            return {
                'success': False,
                'error': str(e)
            }


def create_or_update_oa_from_oauth(app_id, app_secret, code, code_verifier=None, user=None, company=None):
    """
    Helper function to create or update ZaloOfficialAccount from OAuth code
    
    Args:
        app_id: Zalo App ID
        app_secret: Zalo App Secret
        code: Authorization code from OAuth callback
        code_verifier: PKCE code verifier (optional)
        
    Returns:
        tuple: (ZaloOfficialAccount instance or None, error message or None)
    """
    import logging
    import traceback
    import sys
    logger = logging.getLogger(__name__)
    
    logger.info(f'[DEBUG] create_or_update_oa_from_oauth called: app_id={app_id}, code_length={len(code) if code else 0}')
    
    try:
        from core.zalo_models import ZaloOfficialAccount
        
        logger.info(f'Creating/updating OA from OAuth: app_id={app_id}, code_length={len(code) if code else 0}')
        logger.info('[DEBUG] Imported ZaloOfficialAccount model')
        
        # Initialize OAuth client
        oauth_client = ZaloOAuthClient(app_id, app_secret)
        
        # Exchange code for token
        logger.info('Exchanging authorization code for access token...')
        logger.info(f'[DEBUG] Exchanging code for token: app_id={app_id}, code_length={len(code) if code else 0}, code_verifier={code_verifier is not None}')
        token_response = oauth_client.exchange_code_for_token(code, code_verifier)
        logger.info(f'[DEBUG] Token response: success={token_response.get("success")}, error={token_response.get("error")}, full_response={token_response}')
        
        if not token_response.get('success'):
            error_msg = token_response.get('error') or 'Failed to get access token'
            error_code = token_response.get('error_code', 'N/A')
            full_response = token_response.get('full_response', token_response)
            logger.error(f'Failed to exchange code for token: {error_msg} (code: {error_code}), full_response={full_response}')
            return None, f'Failed to get access token: {error_msg} (error code: {error_code})'
        
        access_token = token_response.get('access_token')
        refresh_token = token_response.get('refresh_token')
        # Zalo API returns expires_in as string, convert to int
        expires_in_value = token_response.get('expires_in', 7776000)
        expires_in = int(expires_in_value) if isinstance(expires_in_value, str) else expires_in_value
        
        # Log expires_in chi tiết để debug
        expires_in_days = expires_in // 86400 if expires_in else 0
        expires_in_hours = (expires_in % 86400) // 3600 if expires_in else 0
        logger.info(f'[DEBUG] Access token: has_token={access_token is not None}, expires_in={expires_in} seconds ({expires_in_days} days {expires_in_hours} hours)')
        if expires_in < 7776000:  # Cảnh báo nếu expires_in < 90 ngày
            logger.warning(f'⚠️  WARNING: expires_in={expires_in} seconds ({expires_in_days} days) is less than expected 90 days (7776000 seconds)!')
        
        if not access_token:
            logger.error('Access token is None after exchange')
            return None, 'Access token is None after exchange'
        
        logger.info(f'Access token obtained successfully, expires_in={expires_in}')
        
        # Get OA information
        logger.info('Getting OA information from Zalo API...')
        logger.info('[DEBUG] Getting OA info from Zalo API...')
        oa_info = oauth_client.get_oa_info(access_token)
        logger.info(f'[DEBUG] OA info response: success={oa_info.get("success")}, error={oa_info.get("error")}, oa_id={oa_info.get("oa_id")}, full_response={oa_info}')
        
        if not oa_info.get('success'):
            error_msg = oa_info.get('error') or 'Failed to get OA information'
            error_code = oa_info.get('error_code', 'N/A')
            logger.error(f'Failed to get OA info: {error_msg} (code: {error_code})')
            return None, f'Failed to get OA information: {error_msg} (error code: {error_code})'
        
        oa_id = oa_info.get('oa_id')
        if not oa_id:
            logger.error('OA ID is None after getting OA info')
            return None, 'OA ID is None after getting OA information'
        
        logger.info(f'OA info obtained: oa_id={oa_id}, name={oa_info.get("name", "N/A")}')
        
        # Create or update OA
        logger.info(f'Creating/updating OA in database: oa_id={oa_id}')
        logger.info(f'[DEBUG] Creating/updating OA in database: oa_id={oa_id}')
        try:
            # Use company and oa_id for unique lookup (ưu tiên company)
            lookup_kwargs = {'oa_id': oa_id}
            if company:
                lookup_kwargs['company'] = company
            elif user:
                lookup_kwargs['user'] = user
            
            oa, created = ZaloOfficialAccount.objects.update_or_create(
                **lookup_kwargs,
                defaults={
                    'oa_name': oa_info.get('name', ''),
                    'oa_avatar': oa_info.get('avatar'),
                    'app_id': app_id,
                    'app_secret': app_secret,
                    'access_token': access_token,
                    'refresh_token': refresh_token,
                    'token_expires_at': timezone.now() + timedelta(seconds=expires_in),
                    'status': 'active',
                    'is_active': True,
                    'user': user,  # Set user in defaults
                    'company': company,  # Set company in defaults
                    'metadata': {
                        'description': oa_info.get('description', ''),
                        'num_follower': oa_info.get('num_follower', 0),
                        'oa_type': oa_info.get('oa_type', 0),
                    },
                    'last_sync_at': timezone.now(),
                }
            )
            logger.info(f'OA saved successfully: oa_id={oa.oa_id}, created={created}')
            logger.info(f'[DEBUG] OA saved successfully: oa_id={oa.oa_id}, created={created}')
            return oa, None
        except Exception as db_error:
            logger.error(f'Database error when saving OA: {str(db_error)}')
            logger.error(traceback.format_exc())
            return None, f'Database error: {str(db_error)}'
        
    except Exception as e:
        logger.error(f'Unexpected error in create_or_update_oa_from_oauth: {str(e)}')
        logger.error(traceback.format_exc())
        return None, f'Unexpected error: {str(e)}'

