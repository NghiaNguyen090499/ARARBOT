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


DEFAULT_WEBHOOK_SUBSCRIBED_FIELDS = (
    'messages',
    'message_echoes',
    'messaging_postbacks',
    'message_template_status_update',
)


def get_facebook_graph_api_version():
    version = str(getattr(settings, 'FACEBOOK_GRAPH_API_VERSION', 'v25.0') or 'v25.0').strip()
    return version if version.startswith('v') else f'v{version}'


def facebook_graph_url(path):
    return f"https://graph.facebook.com/{get_facebook_graph_api_version()}/{str(path).lstrip('/')}"


def facebook_dialog_url(path):
    return f"https://www.facebook.com/{get_facebook_graph_api_version()}/{str(path).lstrip('/')}"


class FacebookOAuthClient:
    """
    Facebook OAuth 2.0 Client
    Handles authorization flow and token management
    """
    
    DEFAULT_PAGE_MESSAGING_SCOPES = (
        'public_profile',
        'pages_show_list',
        'pages_manage_metadata',
        'pages_messaging',
    )

    GRANULAR_PAGE_SCOPES = {
        'pages_show_list',
        'pages_manage_metadata',
        'pages_messaging',
        'pages_read_engagement',
        'pages_read_user_content',
        'pages_utility_messaging',
    }
    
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
        if settings.ALLOWED_HOSTS:
            # Check for production domain first
            production_domains = ['chat.mobilecity.vn', 'www.chat.mobilecity.vn']
            for domain in production_domains:
                if domain in settings.ALLOWED_HOSTS:
                    return f'https://{domain}/facebook/oauth/callback/'
            
            # Skip localhost and use other domains
            for host in settings.ALLOWED_HOSTS:
                if host != '*' and host not in ['localhost', '127.0.0.1']:
                    return f'https://{host}/facebook/oauth/callback/'
            
            # Only use localhost if no other domain available
            host = settings.ALLOWED_HOSTS[0]
            if host != '*' and host in ['localhost', '127.0.0.1']:
                protocol = 'http'
                port = ':8000' if settings.DEBUG else ''
                return f'{protocol}://{host}{port}/facebook/oauth/callback/'
        
        # Fallback to localhost for development
        return 'http://localhost:8000/facebook/oauth/callback/'
    
    def get_authorization_url(self, state=None):
        """
        Generate OAuth authorization URL
        
        Args:
            state: Optional state parameter for CSRF protection
            
        Returns:
            tuple: (authorization_url, state)
        """
        if state is None:
            state = secrets.token_urlsafe(32)
        
        scopes = getattr(settings, 'FACEBOOK_OAUTH_SCOPES', self.DEFAULT_PAGE_MESSAGING_SCOPES)
        if isinstance(scopes, str):
            scopes = [scope.strip() for scope in scopes.split(',')]
        scopes = [str(scope).strip() for scope in scopes if str(scope).strip()]

        params = {
            'client_id': self.app_id,
            'redirect_uri': self.redirect_uri,
            'state': state,
            'scope': ','.join(scopes),
            'response_type': 'code',
        }
        
        url = f"{facebook_dialog_url('dialog/oauth')}?{urlencode(params)}"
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
            params = {
                'client_id': self.app_id,
                'client_secret': self.app_secret,
                'redirect_uri': self.redirect_uri,
                'code': code,
            }
            
            response = requests.get(facebook_graph_url('oauth/access_token'), params=params, timeout=10)
            
            if response.status_code == 200:
                data = response.json()
                
                if 'error' in data:
                    error_msg = data.get('error_description', data.get('error', {}).get('message', 'Unknown error'))
                    logger.error(f'Facebook API error: {error_msg}')
                    return {
                        'success': False,
                        'error': error_msg,
                        'error_code': data.get('error', {}).get('code')
                    }
                
                return {
                    'success': True,
                    'access_token': data.get('access_token'),
                    'expires_in': data.get('expires_in', 5184000),  # 60 days default
                }
            else:
                logger.error(f'HTTP error: status={response.status_code}, response={response.text[:200]}')
                return {
                    'success': False,
                    'error': f'HTTP {response.status_code}: {response.text[:200]}',
                }
                
        except Exception as e:
            logger.error(f'Exception in exchange_code_for_token: {str(e)}')
            import traceback
            logger.error(traceback.format_exc())
            return {
                'success': False,
                'error': str(e)
            }
    
    def get_user_pages(self, access_token):
        """
        Get list of Facebook Pages that user manages
        
        Args:
            access_token: User access token
            
        Returns:
            dict: List of pages or error dict
        """
        import logging
        logger = logging.getLogger(__name__)
        
        try:
            response = requests.get(
                facebook_graph_url('me/accounts'),
                params={'access_token': access_token},
                timeout=10
            )
            
            if response.status_code == 200:
                data = response.json()
                
                if 'error' in data:
                    error_msg = data.get('error', {}).get('message', 'Unknown error')
                    logger.error(f'Facebook API error: {error_msg}')
                    return {
                        'success': False,
                        'error': error_msg
                    }
                
                pages = data.get('data', [])
                return {
                    'success': True,
                    'pages': pages
                }
            else:
                logger.error(f'HTTP error: status={response.status_code}, response={response.text[:200]}')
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

    def debug_user_token(self, access_token):
        """
        Inspect a user token and return token metadata, including granular page targets.

        Facebook can grant a page in granular permissions without returning that page
        from /me/accounts. The debug_token endpoint exposes those target page IDs.
        """
        import logging
        logger = logging.getLogger(__name__)

        try:
            response = requests.get(
                facebook_graph_url('debug_token'),
                params={
                    'input_token': access_token,
                    'access_token': f'{self.app_id}|{self.app_secret}',
                },
                timeout=10,
            )

            try:
                data = response.json()
            except ValueError:
                data = {'raw': response.text[:200]}

            if response.status_code == 200 and 'error' not in data:
                return {
                    'success': True,
                    'data': data.get('data') or {},
                }

            error_msg = data.get('error', {}).get('message') if isinstance(data.get('error'), dict) else data
            logger.warning(
                'Failed to debug Facebook user token: status=%s response=%s',
                response.status_code,
                data,
            )
            return {
                'success': False,
                'error': error_msg or f'HTTP {response.status_code}',
            }
        except Exception as e:
            logger.warning('Exception in debug_user_token: %s', e)
            return {
                'success': False,
                'error': str(e),
            }

    def get_pages_from_granular_scopes(self, access_token):
        """
        Fetch pages listed in debug_token granular_scopes target_ids.

        This fills the gap where a user ticks a Page in Meta's granular permissions
        dialog but Facebook does not include that Page in /me/accounts.
        """
        import logging
        logger = logging.getLogger(__name__)

        debug_response = self.debug_user_token(access_token)
        if not debug_response.get('success'):
            return {
                'success': False,
                'error': debug_response.get('error') or 'Failed to inspect token',
                'pages': [],
                'target_ids': [],
            }

        token_data = debug_response.get('data') or {}
        granular_scopes = token_data.get('granular_scopes') or []
        target_ids = []
        seen_target_ids = set()

        for scope_data in granular_scopes:
            if not isinstance(scope_data, dict):
                continue
            scope_name = scope_data.get('scope')
            if scope_name not in self.GRANULAR_PAGE_SCOPES:
                continue
            for target_id in scope_data.get('target_ids') or []:
                target_id = str(target_id).strip()
                if target_id and target_id not in seen_target_ids:
                    seen_target_ids.add(target_id)
                    target_ids.append(target_id)

        if not target_ids:
            return {
                'success': True,
                'pages': [],
                'target_ids': [],
                'failed_targets': [],
            }

        pages = []
        failed_targets = []
        for target_id in target_ids:
            try:
                response = requests.get(
                    facebook_graph_url(target_id),
                    params={
                        'fields': 'id,name,access_token',
                        'access_token': access_token,
                    },
                    timeout=10,
                )
                try:
                    data = response.json()
                except ValueError:
                    data = {'raw': response.text[:200]}

                if response.status_code == 200 and 'error' not in data:
                    if data.get('id'):
                        pages.append(data)
                    else:
                        failed_targets.append({
                            'target_id': target_id,
                            'error': 'Missing page id in response',
                        })
                    continue

                error_msg = data.get('error', {}).get('message') if isinstance(data.get('error'), dict) else data
                failed_targets.append({
                    'target_id': target_id,
                    'error': error_msg or f'HTTP {response.status_code}',
                })
            except Exception as e:
                failed_targets.append({
                    'target_id': target_id,
                    'error': str(e),
                })

        if failed_targets:
            logger.warning('Failed to fetch some granular Facebook pages: %s', failed_targets)

        return {
            'success': True,
            'pages': pages,
            'target_ids': target_ids,
            'failed_targets': failed_targets,
        }

    def subscribe_page_to_webhooks(self, page_id, page_access_token, fields=None):
        """
        Subscribe this app to Page webhook fields required for Messenger realtime.
        """
        import logging
        logger = logging.getLogger(__name__)

        subscribed_fields = fields or DEFAULT_WEBHOOK_SUBSCRIBED_FIELDS
        try:
            response = requests.post(
                facebook_graph_url(f'{page_id}/subscribed_apps'),
                data={
                    'subscribed_fields': ','.join(subscribed_fields),
                    'access_token': page_access_token,
                },
                timeout=15,
            )
            try:
                data = response.json()
            except ValueError:
                data = {'raw': response.text[:200]}

            if response.status_code == 200 and data.get('success'):
                logger.info('Subscribed Facebook Page %s to webhook fields=%s', page_id, subscribed_fields)
                return {'success': True, 'fields': list(subscribed_fields)}

            error_msg = data.get('error', {}).get('message') if isinstance(data.get('error'), dict) else data
            logger.warning(
                'Failed to subscribe Facebook Page %s to webhooks: status=%s response=%s',
                page_id,
                response.status_code,
                data,
            )
            return {
                'success': False,
                'error': error_msg or f'HTTP {response.status_code}',
                'response': data,
            }
        except Exception as e:
            logger.warning('Exception subscribing Facebook Page %s to webhooks: %s', page_id, e)
            return {'success': False, 'error': str(e)}


    def get_user_permissions(self, access_token):
        """
        Get list of permissions granted to the user access token
        
        Args:
            access_token: User access token
            
        Returns:
            dict: List of permissions or error dict
        """
        import logging
        logger = logging.getLogger(__name__)
        
        try:
            response = requests.get(
                facebook_graph_url('me/permissions'),
                params={'access_token': access_token},
                timeout=10
            )
            
            if response.status_code == 200:
                data = response.json()
                
                if 'error' in data:
                    error_msg = data.get('error', {}).get('message', 'Unknown error')
                    logger.error(f'Facebook API error getting permissions: {error_msg}')
                    return {
                        'success': False,
                        'error': error_msg
                    }
                
                permissions_data = data.get('data', [])
                # Format: [{'permission': 'pages_messaging', 'status': 'granted'}, ...]
                granted_permissions = [
                    p.get('permission') for p in permissions_data 
                    if p.get('status') == 'granted'
                ]
                declined_permissions = [
                    p.get('permission') for p in permissions_data 
                    if p.get('status') == 'declined'
                ]
                
                logger.info(f'Permissions granted: {granted_permissions}')
                if declined_permissions:
                    logger.warning(f'Permissions declined: {declined_permissions}')
                
                return {
                    'success': True,
                    'granted': granted_permissions,
                    'declined': declined_permissions,
                    'raw': permissions_data
                }
            else:
                logger.error(f'HTTP error getting permissions: status={response.status_code}, response={response.text[:200]}')
                return {
                    'success': False,
                    'error': f'HTTP {response.status_code}: {response.text[:200]}'
                }
                
        except Exception as e:
            logger.error(f'Exception in get_user_permissions: {str(e)}')
            import traceback
            logger.error(traceback.format_exc())
            return {
                'success': False,
                'error': str(e)
            }


def create_or_update_page_from_oauth(app_id, app_secret, code, page_id=None, user=None, company=None):
    """
    Helper function to create or update FacebookPage from OAuth code
    
    Args:
        app_id: Facebook App ID
        app_secret: Facebook App Secret
        code: Authorization code from OAuth callback
        page_id: Optional specific page ID to connect (if None, uses first page)
        user: Optional user who owns this connection
        
    Returns:
        tuple: (FacebookPage instance or None, error message or None)
    """
    import logging
    import traceback
    logger = logging.getLogger(__name__)
    
    logger.info(f'[DEBUG] create_or_update_page_from_oauth called: app_id={app_id}, code_length={len(code) if code else 0}, page_id={page_id}, user={user}')
    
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

        oauth_user = {}
        try:
            user_response = requests.get(
                facebook_graph_url('me'),
                params={'fields': 'id,name', 'access_token': user_access_token},
                timeout=10
            )
            if user_response.status_code == 200:
                oauth_user = user_response.json()
            else:
                logger.warning(
                    'Could not fetch Facebook OAuth user profile: status=%s response=%s',
                    user_response.status_code,
                    user_response.text[:200],
                )
        except Exception as user_error:
            logger.warning('Could not fetch Facebook OAuth user profile: %s', user_error)
        
        # Get user's pages from both /me/accounts and granular permission targets.
        # Meta can expose a ticked Page only through debug_token.granular_scopes.
        logger.info('Getting user pages...')
        pages_response = oauth_client.get_user_pages(user_access_token)

        account_pages = []
        pages_error = None
        if pages_response.get('success'):
            account_pages = pages_response.get('pages', [])
        else:
            pages_error = pages_response.get('error') or 'Failed to get pages'
            logger.warning(f'Failed to get pages from me/accounts: {pages_error}')

        granular_pages_response = oauth_client.get_pages_from_granular_scopes(user_access_token)
        granular_pages = []
        granular_target_ids = []
        granular_failed_targets = []
        if granular_pages_response.get('success'):
            granular_pages = granular_pages_response.get('pages', [])
            granular_target_ids = granular_pages_response.get('target_ids', [])
            granular_failed_targets = granular_pages_response.get('failed_targets', [])
        else:
            logger.warning(
                'Could not get granular Facebook Page targets: %s',
                granular_pages_response.get('error'),
            )

        pages = []
        pages_by_id = {}
        for source_pages in (account_pages, granular_pages):
            for page_data in source_pages:
                current_page_id = str(page_data.get('id') or '').strip()
                if not current_page_id:
                    continue
                existing_page = pages_by_id.get(current_page_id)
                if existing_page:
                    if page_data.get('access_token') and not existing_page.get('access_token'):
                        existing_page['access_token'] = page_data.get('access_token')
                    if page_data.get('name') and not existing_page.get('name'):
                        existing_page['name'] = page_data.get('name')
                    continue

                merged_page = dict(page_data)
                pages_by_id[current_page_id] = merged_page
                pages.append(merged_page)

        if not pages and pages_error:
            logger.error(f'Failed to get pages: {pages_error}')
            return None, f'Failed to get pages: {pages_error}'

        if not pages:
            logger.error('No pages found for user')
            return None, 'No pages found. Please make sure you have at least one Facebook Page.'

        logger.info(
            'Found %s Facebook Page(s) for user: %s (me/accounts=%s, granular=%s, granular_targets=%s)',
            len(pages),
            [p.get('name', p.get('id')) for p in pages],
            len(account_pages),
            len(granular_pages),
            len(granular_target_ids),
        )

        # Get user permissions
        logger.info('Getting user permissions...')
        permissions_response = oauth_client.get_user_permissions(user_access_token)
        granted_permissions = []
        declined_permissions = []
        if permissions_response.get('success'):
            granted_permissions = permissions_response.get('granted', [])
            declined_permissions = permissions_response.get('declined', [])
            logger.info(f'Permissions - Granted: {granted_permissions}, Declined: {declined_permissions}')
        else:
            logger.warning(f'Could not get permissions: {permissions_response.get("error")}')

        # Determine which pages to process
        target_pages = []
        if page_id:
            target_pages = [p for p in pages if p.get('id') == page_id]
            if not target_pages:
                logger.warning(f'Page {page_id} not found in user pages')
                return None, f'Page {page_id} not found in your pages'
        else:
            # Nếu không chỉ định page_id, xử lý TẤT CẢ pages
            target_pages = pages
            logger.info(f'Processing all {len(target_pages)} pages (no specific page_id provided)')

        processed_pages = []
        skipped_pages = []

        for page_data in target_pages:
            current_page_id = page_data.get('id')
            page_name = page_data.get('name', '')
            page_access_token = page_data.get('access_token', '')

            if not current_page_id:
                logger.warning('Skipping page with missing ID')
                continue
            if not page_access_token:
                logger.warning('Skipping page %s because no page access token was returned', current_page_id)
                skipped_pages.append({
                    'page_id': current_page_id,
                    'page_name': page_name or current_page_id,
                    'reason': 'Missing page access token',
                })
                continue

            # Get page picture
            try:
                picture_response = requests.get(
                    facebook_graph_url(f'{current_page_id}/picture'),
                    params={'access_token': page_access_token, 'redirect': 'false'},
                    timeout=10
                )
                picture = picture_response.json() if picture_response.status_code == 200 else {}
            except Exception as pic_error:
                logger.warning(f'Error getting picture for page {current_page_id}: {pic_error}')
                picture = {}

            page_avatar = picture.get('data', {}).get('url') if picture else None

            logger.info(f'Page info obtained: page_id={current_page_id}, name={page_name}')

            # Create or update Page
            logger.info(f'Creating/updating Page in database: page_id={current_page_id}, name={page_name}, company={company.name if company else None}')
            try:
                lookup_kwargs = {'page_id': current_page_id}
                if company:
                    lookup_kwargs['company'] = company
                elif user:
                    lookup_kwargs['user'] = user

                # Kiểm tra xem page đã tồn tại chưa (để log thông tin)
                existing_page = FacebookPage.objects.filter(**lookup_kwargs).first()
                if existing_page:
                    logger.info(f'Page {current_page_id} already exists for company {company.name if company else "N/A"}, updating...')
                else:
                    logger.info(f'Creating new Page {current_page_id} for company {company.name if company else "N/A"}')

                page_obj, created = FacebookPage.objects.update_or_create(
                    **lookup_kwargs,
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
                        'user': user,
                        'company': company,
                        'metadata': {
                            'pages_count': len(pages),
                            'total_pages_available': len(pages),
                            'account_pages_count': len(account_pages),
                            'granular_pages_count': len(granular_pages),
                            'granular_page_target_ids_count': len(granular_target_ids),
                            'granular_failed_targets_count': len(granular_failed_targets),
                            'oauth_user_id': oauth_user.get('id', ''),
                            'oauth_user_name': oauth_user.get('name', ''),
                            'granted_permissions': granted_permissions,
                            'declined_permissions': declined_permissions,
                        },
                        'last_sync_at': timezone.now(),
                    }
                )
                action = 'Created' if created else 'Updated'
                logger.info(f'✅ {action} Page successfully: page_id={page_obj.page_id}, name={page_obj.page_name}, company={page_obj.company.name if page_obj.company else "N/A"}')

                subscribe_result = oauth_client.subscribe_page_to_webhooks(
                    current_page_id,
                    page_access_token,
                )
                metadata = page_obj.metadata or {}
                metadata['webhook_subscription'] = {
                    'success': bool(subscribe_result.get('success')),
                    'fields': subscribe_result.get('fields') or list(DEFAULT_WEBHOOK_SUBSCRIBED_FIELDS),
                    'updated_at': timezone.now().isoformat(),
                }
                if not subscribe_result.get('success'):
                    metadata['webhook_subscription']['error'] = str(subscribe_result.get('error') or 'Unknown error')[:300]
                page_obj.metadata = metadata
                page_obj.save(update_fields=['metadata'])

                processed_pages.append(page_obj)
            except Exception as db_error:
                error_str = str(db_error)
                logger.error(f'❌ Database error when saving Page {current_page_id}: {error_str}')
                logger.error(traceback.format_exc())
                
                # Kiểm tra nếu là lỗi unique constraint
                if 'unique' in error_str.lower() or 'duplicate' in error_str.lower():
                    logger.warning(f'⚠️ Page {current_page_id} already exists for this company, skipping...')
                    skipped_pages.append({'page_id': current_page_id, 'page_name': page_name, 'reason': 'Already exists'})
                else:
                    return None, f'Database error when saving Page {page_name} ({current_page_id}): {error_str}'

        if not processed_pages:
            if skipped_pages:
                skipped_info = ', '.join([
                    f"{p['page_name']} ({p['page_id']}): {p.get('reason', 'Skipped')}"
                    for p in skipped_pages
                ])
                return None, f'No Facebook Pages were connected. Skipped pages: {skipped_info}.'
            return None, 'No Facebook Pages were connected. Please check permissions and try again.'

        # Log summary
        logger.info(f'✅ Successfully processed {len(processed_pages)} page(s): {[p.page_name for p in processed_pages]}')
        if skipped_pages:
            logger.info(f'⚠️ Skipped {len(skipped_pages)} page(s) (already exist): {[p["page_name"] for p in skipped_pages]}')

        # Trả về trang đầu tiên như kết quả chính (giữ tương thích cũ)
        # Nhưng log thông tin về tất cả pages đã xử lý
        return processed_pages[0], None
        
    except Exception as e:
        logger.error(f'Unexpected error in create_or_update_page_from_oauth: {str(e)}')
        logger.error(traceback.format_exc())
        return None, f'Unexpected error: {str(e)}'
