"""
Facebook Page Integration Models
Supports multiple Facebook Pages with OAuth authentication
"""
import uuid
import json
import requests
import logging
from datetime import timedelta
from django.db import models
from django.utils import timezone
from django.core.exceptions import ValidationError
from django.contrib.auth.models import User

from core.facebook_oauth import facebook_graph_url


class FacebookPage(models.Model):
    """
    Represents a Facebook Page connection
    Supports multiple Pages with OAuth 2.0
    Each user can connect multiple Pages
    """
    STATUS_CHOICES = [
        ('active', 'Active'),
        ('expired', 'Token Expired'),
        ('revoked', 'Revoked'),
        ('error', 'Error'),
    ]
    
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    
    # User ownership - mỗi user có thể có nhiều Page
    user = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        related_name='facebook_pages',
        help_text='User who owns this Page connection',
        null=True,  # Allow null for backward compatibility với dữ liệu cũ
        blank=True
    )
    
    # Company ownership - mỗi công ty có thể có nhiều Page
    company = models.ForeignKey(
        'core.Company',
        on_delete=models.CASCADE,
        related_name='facebook_pages',
        help_text='Company that owns this Page connection',
        null=True,  # Allow null for backward compatibility
        blank=True
    )
    
    # Page Information
    # Bỏ unique=True để cho phép nhiều user có thể kết nối cùng 1 Page
    page_id = models.CharField(max_length=255, db_index=True,
                                help_text='Facebook Page ID')
    page_name = models.CharField(max_length=255, blank=True,
                                help_text='Display name of the Page')
    page_avatar = models.URLField(max_length=1024, blank=True, null=True,
                                  help_text='Avatar URL of the Page')

    # Lĩnh vực của riêng Page này, không phải của cả tài khoản: một chủ tài
    # khoản có thể chạy song song Page phòng khám và Page nhà hàng, mỗi Page
    # cần bộ intent khác nhau. Khớp tên file trong core/industry_packs/.
    industry = models.SlugField(
        max_length=100, blank=True, db_index=True,
        help_text="Slug lĩnh vực của Page, khớp file trong core/industry_packs/ (ví dụ 'healthcare')",
    )

    # OAuth Credentials
    app_id = models.CharField(max_length=255,
                              help_text='Facebook App ID')
    app_secret = models.CharField(max_length=255,
                                  help_text='Facebook App Secret Key')
    
    # Access Token (Page Access Token)
    page_access_token = models.TextField(blank=True,
                                         help_text='Page Access Token for sending messages')
    user_access_token = models.TextField(blank=True,
                                         help_text='User Access Token (for getting Page token)')
    token_expires_at = models.DateTimeField(null=True, blank=True,
                                            help_text='When the access token expires')
    
    # Webhook Configuration
    webhook_verify_token = models.CharField(max_length=255, blank=True,
                                            help_text='Verify token for webhook verification')
    
    # Status
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='active')
    is_active = models.BooleanField(default=True,
                                    help_text='Enable/disable this Page')
    
    # Metadata
    metadata = models.JSONField(default=dict, blank=True,
                                help_text='Additional Page information')
    
    # Timestamps
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    last_sync_at = models.DateTimeField(null=True, blank=True,
                                         help_text='Last time Page info was synced')
    
    class Meta:
        ordering = ['-created_at']
        verbose_name = 'Facebook Page'
        verbose_name_plural = 'Facebook Pages'
        # Mỗi company chỉ có thể kết nối 1 lần với cùng 1 Page
        # Note: Có thể có cả user và company, hoặc chỉ một trong hai
        unique_together = [['company', 'page_id']]  # Company + page_id là unique
        indexes = [
            models.Index(fields=['page_id']),
            models.Index(fields=['status', 'is_active']),
            models.Index(fields=['user', 'is_active']),
        ]
    
    def __str__(self):
        return f"{self.page_name or self.page_id} ({self.get_status_display()})"
    
    def is_token_valid(self):
        """Check if page access token is still valid"""
        if not self.page_access_token:
            return False
        if not self.token_expires_at:
            return True  # No expiry set, assume valid
        return timezone.now() < self.token_expires_at
    
    def needs_refresh(self):
        """
        Check if token needs refresh (expires in less than 20 days)
        Refresh sớm để đảm bảo user access token luôn còn hiệu lực
        Facebook token hết hạn sau 60 ngày, nên refresh trước 20 ngày để an toàn
        """
        if not self.token_expires_at:
            return False
        # Refresh trước 20 ngày khi hết hạn để đảm bảo token luôn còn hiệu lực
        return timezone.now() >= (self.token_expires_at - timedelta(days=20))
    
    def refresh_access_token(self):
        """
        Refresh the access token using user access token
        Returns tuple: (success: bool, error_message: str)
        """
        import logging
        logger = logging.getLogger(__name__)
        
        if not self.user_access_token:
            error_msg = 'No user access token available'
            logger.error(f"❌ Facebook Page {self.page_id}: {error_msg}")
            self.status = 'expired'
            self.save()
            return False, error_msg
        
        try:
            # Exchange user access token for long-lived token
            response = requests.get(
                facebook_graph_url('oauth/access_token'),
                params={
                    'grant_type': 'fb_exchange_token',
                    'client_id': self.app_id,
                    'client_secret': self.app_secret,
                    'fb_exchange_token': self.user_access_token
                },
                timeout=10
            )
            
            if response.status_code == 200:
                data = response.json()
                
                # Check for Facebook API error
                if 'error' in data:
                    error_code = data.get('error', {}).get('code', 'Unknown')
                    error_msg = data.get('error', {}).get('message', 'Unknown error')
                    error_type = data.get('error', {}).get('type', 'Unknown')
                    full_error = f"Facebook API error {error_code} ({error_type}): {error_msg}"
                    logger.error(f"❌ Facebook Page {self.page_id}: {full_error}")
                    self.status = 'expired' if error_code in [190, 463] else 'error'  # 190, 463 = token expired
                    self.save()
                    return False, full_error
                
                if data.get('access_token'):
                    self.user_access_token = data['access_token']
                    expires_in = data.get('expires_in', 5184000)  # 60 days default
                    self.token_expires_at = timezone.now() + timedelta(seconds=expires_in)
                    
                    # Get page access token
                    if self.get_page_access_token():
                        self.status = 'active'
                        self.save()
                        logger.info(f"✅ Facebook Page {self.page_id}: Token refreshed successfully, expires in {expires_in // 86400} days")
                        return True, None
                    else:
                        error_msg = 'Failed to get page access token'
                        logger.error(f"❌ Facebook Page {self.page_id}: {error_msg}")
                        self.status = 'error'
                        self.save()
                        return False, error_msg
                else:
                    error_msg = 'No access_token in response'
                    logger.error(f"❌ Facebook Page {self.page_id}: {error_msg}")
                    self.status = 'error'
                    self.save()
                    return False, error_msg
            
            error_msg = f"HTTP {response.status_code}: {response.text[:200]}"
            logger.error(f"❌ Facebook Page {self.page_id}: {error_msg}")
            self.status = 'error'
            self.save()
            return False, error_msg
            
        except requests.exceptions.Timeout:
            error_msg = 'Request timeout'
            logger.error(f"❌ Facebook Page {self.page_id}: {error_msg}")
            self.status = 'error'
            self.save()
            return False, error_msg
        except Exception as e:
            error_msg = f"Exception: {str(e)}"
            logger.error(f"❌ Facebook Page {self.page_id}: {error_msg}", exc_info=True)
            self.status = 'error'
            self.save()
            return False, error_msg
    
    def get_page_access_token(self):
        """
        Get page access token from user access token
        Returns True if successful, False otherwise
        """
        if not self.user_access_token:
            return False
        
        try:
            # Get pages that user manages
            response = requests.get(
                facebook_graph_url('me/accounts'),
                params={
                    'access_token': self.user_access_token
                },
                timeout=10
            )
            
            if response.status_code == 200:
                data = response.json()
                pages = data.get('data', [])
                
                # Find page matching page_id
                for page in pages:
                    if page.get('id') == self.page_id:
                        self.page_access_token = page.get('access_token', '')
                        self.page_name = page.get('name', self.page_name)
                        self.save()
                        return True

            direct_response = requests.get(
                facebook_graph_url(self.page_id),
                params={
                    'fields': 'id,name,access_token',
                    'access_token': self.user_access_token,
                },
                timeout=10
            )

            if direct_response.status_code == 200:
                page_data = direct_response.json()
                if page_data.get('id') == self.page_id and page_data.get('access_token'):
                    self.page_access_token = page_data.get('access_token', '')
                    self.page_name = page_data.get('name', self.page_name)
                    self.save()
                    return True
            
            return False
            
        except Exception as e:
            logger = logging.getLogger(__name__)
            logger.warning("Error getting page access token for %s: %s", self.page_id, e)
            return False
    
    def get_valid_token(self):
        """
        Get a valid page access token, refreshing if necessary
        Returns token string or None if unable to get valid token
        """
        if self.is_token_valid():
            if self.needs_refresh():
                success, error = self.refresh_access_token()
                if not success:
                    return None
            return self.page_access_token
        else:
            success, error = self.refresh_access_token()
            if success:
                return self.page_access_token
        return None

    def get_flowise_config(self):
        """
        Resolve Flowise configuration overrides for this Facebook Page.

        Supported metadata keys:
        - Nested object:
          metadata.flowise.api_base
          metadata.flowise.flow_id
          metadata.flowise.api_token
          metadata.flowise.request_timeout
          metadata.flowise.allowed_hosts
          metadata.flowise.allow_private_hosts
        - Flat keys:
          metadata.flowise_api_base
          metadata.flowise_flow_id
          metadata.flowise_api_token
          metadata.flowise_request_timeout
          metadata.flowise_allowed_hosts
          metadata.flowise_allow_private_hosts
        """
        metadata = self.metadata if isinstance(self.metadata, dict) else {}
        flowise_meta = metadata.get('flowise') if isinstance(metadata.get('flowise'), dict) else {}

        def _clean_string(value):
            if value is None:
                return ''
            return str(value).strip()

        def _parse_timeout(value):
            if value in (None, ''):
                return None
            try:
                parsed = int(value)
                return parsed if parsed > 0 else None
            except (TypeError, ValueError):
                return None

        def _parse_allowed_hosts(value):
            if value is None:
                return None
            if isinstance(value, str):
                hosts = [item.strip() for item in value.split(',') if item and item.strip()]
                return hosts
            if isinstance(value, (list, tuple, set)):
                hosts = []
                for item in value:
                    item_str = str(item).strip()
                    if item_str:
                        hosts.append(item_str)
                return hosts
            return None

        def _parse_optional_bool(value):
            if value is None or value == '':
                return None
            if isinstance(value, bool):
                return value
            if isinstance(value, (int, float)):
                return bool(value)
            if isinstance(value, str):
                normalized = value.strip().lower()
                if normalized in {'1', 'true', 'yes', 'y', 'on'}:
                    return True
                if normalized in {'0', 'false', 'no', 'n', 'off'}:
                    return False
            return None

        api_base = _clean_string(flowise_meta.get('api_base') or metadata.get('flowise_api_base'))
        flow_id = _clean_string(flowise_meta.get('flow_id') or metadata.get('flowise_flow_id'))
        api_token = _clean_string(flowise_meta.get('api_token') or metadata.get('flowise_api_token'))

        timeout_raw = flowise_meta.get('request_timeout')
        if timeout_raw in (None, ''):
            timeout_raw = metadata.get('flowise_request_timeout')
        request_timeout = _parse_timeout(timeout_raw)

        allowed_hosts_raw = flowise_meta.get('allowed_hosts')
        if allowed_hosts_raw is None:
            allowed_hosts_raw = metadata.get('flowise_allowed_hosts')
        allowed_hosts = _parse_allowed_hosts(allowed_hosts_raw)

        allow_private_raw = flowise_meta.get('allow_private_hosts')
        if allow_private_raw is None:
            allow_private_raw = metadata.get('flowise_allow_private_hosts')
        allow_private_hosts = _parse_optional_bool(allow_private_raw)

        has_overrides = bool(
            api_base
            or flow_id
            or api_token
            or request_timeout is not None
            or allowed_hosts is not None
            or allow_private_hosts is not None
        )

        return {
            'api_base': api_base,
            'flow_id': flow_id,
            'api_token': api_token,
            'request_timeout': request_timeout,
            'allowed_hosts': allowed_hosts,
            'allow_private_hosts': allow_private_hosts,
            'has_overrides': has_overrides,
        }
    
    def sync_page_info(self):
        """
        Sync Page information from Facebook Graph API
        Updates page_name, page_avatar, and other metadata
        """
        token = self.get_valid_token()
        if not token:
            return False
        
        try:
            response = requests.get(
                facebook_graph_url(self.page_id),
                params={
                    'access_token': token,
                    'fields': 'id,name,picture,about,fan_count'
                },
                timeout=10
            )
            
            if response.status_code == 200:
                data = response.json()
                self.page_name = data.get('name', self.page_name)
                picture = data.get('picture', {})
                if picture and picture.get('data', {}).get('url'):
                    self.page_avatar = picture['data']['url']
                self.metadata.update({
                    'about': data.get('about', ''),
                    'fan_count': data.get('fan_count', 0),
                })
                self.last_sync_at = timezone.now()
                self.save()
                return True
            
            return False
            
        except Exception as e:
            logger = logging.getLogger(__name__)
            logger.warning("Error syncing Page info for %s: %s", self.page_id, e)
            return False
    
    def send_text_message(self, psid, text, messaging_type=None):
        """
        Send a text message to a user via Facebook Messenger API
        
        Args:
            psid: Facebook Page-scoped user ID (from sender.id in webhook)
            text: Message text
            
        Returns:
            dict: Response from Facebook API or error dict
            {
                'success': bool,
                'error': str (if failed),
                'message_id': str (if successful),
                ... (other Facebook response fields)
            }
        """
        import logging
        logger = logging.getLogger(__name__)
        
        token = self.get_valid_token()
        if not token:
            error_msg = 'No valid page access token'
            logger.error(f"❌ Facebook send message failed: {error_msg}")
            return {'error': error_msg, 'success': False}
        
        try:
            url = facebook_graph_url('me/messages')
            params = {'access_token': token}
            payload = {
                'recipient': {
                    'id': psid
                },
                'message': {
                    'text': text
                }
            }
            # UPDATE = tin chủ động trong cửa sổ 24h (vd nhắc lại khách im lặng). Bỏ trống
            # thì Graph API coi là RESPONSE như trước.
            if messaging_type:
                payload['messaging_type'] = messaging_type
            
            logger.info(f"📤 Sending Facebook message: psid={psid}, text_length={len(text)}, page_id={self.page_id}")
            logger.debug(f"📤 Facebook API URL: {url}")
            logger.debug(f"📤 Facebook API payload: {json.dumps(payload, ensure_ascii=False)}")
            
            response = requests.post(
                url,
                params=params,
                json=payload,
                timeout=10
            )
            
            logger.info(f"📡 Facebook API response: status={response.status_code}")
            
            try:
                result = response.json()
            except ValueError:
                result = {'error': f'Invalid JSON response: {response.text[:200]}', 'success': False}
                logger.error(f"❌ Facebook API invalid JSON: {response.text[:200]}")
                return result
            
            # Check if successful
            is_success = response.status_code == 200 and 'error' not in result
            result['success'] = is_success
            
            if is_success:
                message_id = result.get('message_id')
                logger.info(f"✅ Facebook message sent successfully: psid={psid}, message_id={message_id}")
            else:
                error_code = result.get('error', {}).get('code', 'Unknown')
                error_msg = result.get('error', {}).get('message', 'No error message')
                error_type = result.get('error', {}).get('type', 'Unknown error')
                logger.error(f"❌ Facebook message failed: error={error_code}, type={error_type}, message={error_msg}")
                logger.error(f"❌ Full Facebook response: {json.dumps(result, ensure_ascii=False)}")
                result['error'] = f"Facebook API error {error_code}: {error_type} - {error_msg}"
            
            return result
            
        except requests.exceptions.Timeout:
            error_msg = 'Facebook API timeout'
            logger.error(f"❌ Facebook send message timeout: {error_msg}")
            return {'error': error_msg, 'success': False}
        except requests.exceptions.RequestException as e:
            error_msg = f'Facebook API request error: {str(e)}'
            logger.error(f"❌ Facebook send message request error: {error_msg}")
            return {'error': error_msg, 'success': False}
        except Exception as e:
            error_msg = f'Unexpected error: {str(e)}'
            logger.error(f"❌ Facebook send message unexpected error: {error_msg}", exc_info=True)
            return {'error': error_msg, 'success': False}
    
    def send_attachment(self, psid, media_url, media_type='image'):
        """Gửi file đính kèm (ảnh/video/audio/file) qua Messenger Send API.

        Facebook tự tải file từ ``media_url`` nên URL bắt buộc phải công khai
        trên internet — localhost hoặc host nội bộ sẽ bị Facebook báo lỗi.

        Args:
            psid: Page-scoped user ID
            media_url: URL công khai của file
            media_type: image | video | audio | file

        Returns:
            dict: phản hồi Facebook, thêm khoá ``success``
        """
        import logging
        logger = logging.getLogger(__name__)

        allowed_types = {'image', 'video', 'audio', 'file'}
        if media_type not in allowed_types:
            return {'error': f'Unsupported media_type: {media_type}', 'success': False}

        token = self.get_valid_token()
        if not token:
            error_msg = 'No valid page access token'
            logger.error(f"❌ Facebook send attachment failed: {error_msg}")
            return {'error': error_msg, 'success': False}

        try:
            url = facebook_graph_url('me/messages')
            payload = {
                'recipient': {'id': psid},
                'message': {
                    'attachment': {
                        'type': media_type,
                        'payload': {'url': media_url, 'is_reusable': True},
                    }
                },
            }

            logger.info(
                "📤 Sending Facebook attachment: psid=%s type=%s page_id=%s",
                psid, media_type, self.page_id,
            )

            response = requests.post(url, params={'access_token': token}, json=payload, timeout=20)

            try:
                result = response.json()
            except ValueError:
                logger.error(f"❌ Facebook API invalid JSON: {response.text[:200]}")
                return {'error': f'Invalid JSON response: {response.text[:200]}', 'success': False}

            is_success = response.status_code == 200 and 'error' not in result
            result['success'] = is_success

            if is_success:
                logger.info(f"✅ Facebook attachment sent: psid={psid}, message_id={result.get('message_id')}")
            else:
                error = result.get('error', {}) if isinstance(result.get('error'), dict) else {}
                result['error'] = (
                    f"Facebook API error {error.get('code', 'Unknown')}: "
                    f"{error.get('type', 'Unknown error')} - {error.get('message', 'No error message')}"
                )
                logger.error(f"❌ Facebook attachment failed: {result['error']}")

            return result

        except requests.exceptions.Timeout:
            logger.error("❌ Facebook send attachment timeout")
            return {'error': 'Facebook API timeout', 'success': False}
        except requests.exceptions.RequestException as e:
            logger.error(f"❌ Facebook send attachment request error: {e}")
            return {'error': f'Facebook API request error: {str(e)}', 'success': False}
        except Exception as e:
            logger.error(f"❌ Facebook send attachment unexpected error: {e}", exc_info=True)
            return {'error': f'Unexpected error: {str(e)}', 'success': False}

    def clean(self):
        """Validate model before saving"""
        # Allow saving without page_access_token initially (before OAuth)
        # Only enforce token requirement if Page is already connected (has page_id) and is_active
        if self.page_id and self.is_active and not self.page_access_token:
            raise ValidationError('Active Page must have a page access token. Please complete OAuth flow first.')
    
    @classmethod
    def get_by_page_id(cls, page_id, user=None):
        """Get active Page by page_id, optionally filtered by user"""
        try:
            queryset = cls.objects.filter(page_id=page_id, is_active=True)
            if user:
                queryset = queryset.filter(user=user)
            return queryset.first()
        except cls.DoesNotExist:
            return None
