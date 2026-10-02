"""
Zalo OA Integration Models
Supports multiple Zalo Official Accounts with OAuth authentication
"""
import uuid
import json
import requests
import logging
from django.db import models
from django.utils import timezone
from django.core.exceptions import ValidationError
from django.contrib.auth.models import User


class ZaloOfficialAccount(models.Model):
    """
    Represents a Zalo Official Account connection
    Supports multiple OA accounts with OAuth 2.0
    Each user can connect multiple OAs
    """
    STATUS_CHOICES = [
        ('active', 'Active'),
        ('expired', 'Token Expired'),
        ('revoked', 'Revoked'),
        ('error', 'Error'),
    ]
    
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    
    # User ownership - mỗi user có thể có nhiều OA
    user = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        related_name='zalo_official_accounts',
        help_text='User who owns this OA connection',
        null=True,  # Allow null for backward compatibility với dữ liệu cũ
        blank=True
    )
    
    # Company ownership - mỗi công ty có thể có nhiều OA
    company = models.ForeignKey(
        'core.Company',
        on_delete=models.CASCADE,
        related_name='zalo_official_accounts',
        help_text='Company that owns this OA connection',
        null=True,  # Allow null for backward compatibility
        blank=True
    )
    
    # OA Information
    # Bỏ unique=True để cho phép nhiều user có thể kết nối cùng 1 OA
    oa_id = models.CharField(max_length=255, db_index=True,
                             help_text='Zalo Official Account ID')
    oa_name = models.CharField(max_length=255, blank=True,
                               help_text='Display name of the OA')
    oa_avatar = models.URLField(blank=True, null=True,
                                help_text='Avatar URL of the OA')
    
    # OAuth Credentials
    app_id = models.CharField(max_length=255,
                              help_text='Zalo App ID')
    app_secret = models.CharField(max_length=255,
                                  help_text='Zalo App Secret Key')
    
    # Access Token (from OAuth)
    access_token = models.TextField(blank=True,
                                    help_text='OAuth Access Token')
    refresh_token = models.TextField(blank=True,
                                     help_text='OAuth Refresh Token')
    token_expires_at = models.DateTimeField(null=True, blank=True,
                                            help_text='When the access token expires')
    
    # Webhook Configuration
    webhook_secret = models.CharField(max_length=255, blank=True,
                                      help_text='Secret key for webhook signature verification')
    
    # Status
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='active')
    is_active = models.BooleanField(default=True,
                                    help_text='Enable/disable this OA')
    
    # Metadata
    metadata = models.JSONField(default=dict, blank=True,
                                help_text='Additional OA information')
    
    # Timestamps
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    last_sync_at = models.DateTimeField(null=True, blank=True,
                                        help_text='Last time OA info was synced')
    
    class Meta:
        ordering = ['-created_at']
        verbose_name = 'Zalo Official Account'
        verbose_name_plural = 'Zalo Official Accounts'
        # Mỗi user hoặc company chỉ có thể kết nối 1 lần với cùng 1 OA
        # Note: Có thể có cả user và company, hoặc chỉ một trong hai
        unique_together = [['company', 'oa_id']]  # Company + oa_id là unique
        indexes = [
            models.Index(fields=['oa_id']),
            models.Index(fields=['status', 'is_active']),
            models.Index(fields=['user', 'is_active']),
        ]
    
    def __str__(self):
        return f"{self.oa_name or self.oa_id} ({self.get_status_display()})"
    
    def is_token_valid(self):
        """Check if access token is still valid"""
        if not self.access_token:
            return False
        if not self.token_expires_at:
            return True  # No expiry set, assume valid
        return timezone.now() < self.token_expires_at
    
    def needs_refresh(self):
        """
        Check if token needs refresh
        
        Theo tài liệu Zalo OAuth V4:
        - Access Token: 1 giờ
        - Refresh Token: Tối đa 30 ngày (720 giờ)
        - Refresh Token mới kế thừa thời hạn còn lại của Refresh Token cũ
        
        Logic:
        - Nếu token còn > 1 ngày: refresh trước 1 ngày (Refresh Token, tối đa 30 ngày)
        - Nếu token còn <= 1 ngày: refresh trước 5 phút (Access Token 1 giờ hoặc Refresh Token sắp hết hạn)
        - Access Token sẽ tự động refresh khi gọi get_valid_token() nếu hết hạn
        """
        if not self.token_expires_at:
            return False
        
        time_until_expiry = self.token_expires_at - timezone.now()
        days_until_expiry = time_until_expiry.days
        
        # Nếu token còn > 1 ngày: refresh trước 1 ngày (Refresh Token, tối đa 30 ngày)
        if days_until_expiry > 1:
            # Refresh trước 1 ngày khi hết hạn để đảm bảo refresh token luôn còn hiệu lực
            return timezone.now() >= (self.token_expires_at - timezone.timedelta(days=1))
        else:
            # Token ngắn hạn (Access Token 1 giờ hoặc Refresh Token sắp hết hạn): refresh trước 5 phút
            return timezone.now() >= (self.token_expires_at - timezone.timedelta(minutes=5))
    
    def refresh_access_token(self):
        """
        Refresh the access token using refresh token
        Returns tuple: (success: bool, error_message: str)
        """
        import logging
        logger = logging.getLogger(__name__)
        
        if not self.refresh_token:
            error_msg = 'No refresh token available'
            logger.error(f"❌ Zalo OA {self.oa_id}: {error_msg}")
            self.status = 'expired'
            self.save()
            return False, error_msg
        
        try:
            response = requests.post(
                'https://oauth.zaloapp.com/v4/oa/access_token',
                json={
                    'app_id': self.app_id,
                    'refresh_token': self.refresh_token,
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
                
                # Check for Zalo API error
                if data.get('error') != 0:
                    error_code = data.get('error', 'Unknown')
                    error_msg = data.get('message', 'Unknown error')
                    full_error = f"Zalo API error {error_code}: {error_msg}"
                    logger.error(f"❌ Zalo OA {self.oa_id}: {full_error}")
                    self.status = 'expired' if error_code in [-124, -125] else 'error'  # -124, -125 = token expired
                    self.save()
                    return False, full_error
                
                if data.get('access_token'):
                    self.access_token = data['access_token']
                    if data.get('refresh_token'):
                        self.refresh_token = data['refresh_token']
                    
                    # Set expiry (Zalo tokens typically expire in 90 days)
                    expires_in = data.get('expires_in', 7776000)  # 90 days default
                    expires_in_days = expires_in // 86400 if expires_in else 0
                    self.token_expires_at = timezone.now() + timezone.timedelta(seconds=expires_in)
                    
                    self.status = 'active'
                    self.save()
                    logger.info(f"✅ Zalo OA {self.oa_id}: Token refreshed successfully, expires in {expires_in_days} days ({expires_in} seconds)")
                    if expires_in < 7776000:  # Cảnh báo nếu expires_in < 90 ngày
                        logger.warning(f"⚠️  WARNING: Token expires_in={expires_in} seconds ({expires_in_days} days) is less than expected 90 days!")
                    return True, None
                else:
                    error_msg = 'No access_token in response'
                    logger.error(f"❌ Zalo OA {self.oa_id}: {error_msg}")
                    self.status = 'error'
                    self.save()
                    return False, error_msg
            else:
                error_msg = f"HTTP {response.status_code}: {response.text[:200]}"
                logger.error(f"❌ Zalo OA {self.oa_id}: {error_msg}")
                self.status = 'error'
                self.save()
                return False, error_msg
            
        except requests.exceptions.Timeout:
            error_msg = 'Request timeout'
            logger.error(f"❌ Zalo OA {self.oa_id}: {error_msg}")
            self.status = 'error'
            self.save()
            return False, error_msg
        except Exception as e:
            error_msg = f"Exception: {str(e)}"
            logger.error(f"❌ Zalo OA {self.oa_id}: {error_msg}", exc_info=True)
            self.status = 'error'
            self.save()
            return False, error_msg
    
    def get_valid_token(self):
        """
        Get a valid access token, refreshing if necessary
        Returns token string or None if unable to get valid token
        """
        if self.is_token_valid():
            if self.needs_refresh():
                success, error = self.refresh_access_token()
                if not success:
                    return None
            return self.access_token
        else:
            success, error = self.refresh_access_token()
            if success:
                return self.access_token
        return None

    def get_flowise_config(self):
        """
        Resolve Flowise configuration overrides for this Zalo OA.

        Supported metadata keys match FacebookPage:
        - metadata.flowise.api_base
        - metadata.flowise.flow_id
        - metadata.flowise.api_token
        - metadata.flowise.request_timeout
        - metadata.flowise.allowed_hosts
        - metadata.flowise.allow_private_hosts
        - flat metadata.flowise_* variants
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
                return [item.strip() for item in value.split(',') if item and item.strip()]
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
    
    def sync_oa_info(self):
        """
        Sync OA information from Zalo API
        Updates oa_name, oa_avatar, and other metadata
        """
        token = self.get_valid_token()
        if not token:
            return False
        
        try:
            response = requests.get(
                'https://openapi.zalo.me/v2.0/oa/getoa',
                headers={'access_token': token},
                timeout=10
            )
            
            if response.status_code == 200:
                data = response.json().get('data', {})
                self.oa_name = data.get('name', self.oa_name)
                self.oa_avatar = data.get('avatar', self.oa_avatar)
                self.metadata.update({
                    'description': data.get('description', ''),
                    'num_follower': data.get('num_follower', 0),
                    'oa_type': data.get('oa_type', 0),
                })
                self.last_sync_at = timezone.now()
                self.save()
                return True
            
            return False
            
        except Exception as e:
            logger = logging.getLogger(__name__)
            logger.warning("Error syncing OA info for %s: %s", self.oa_id, e)
            return False
    
    def send_text_message(self, user_id, text):
        """
        Send a text message to a user via Zalo Official Account API
        
        Args:
            user_id: Zalo user ID (from sender.id in webhook)
            text: Message text
            
        Returns:
            dict: Response from Zalo API or error dict
            {
                'success': bool,
                'error': str (if failed),
                'error_name': str (Zalo error code name),
                'message': str (Zalo error message),
                ... (other Zalo response fields)
            }
        """
        import logging
        logger = logging.getLogger(__name__)
        
        token = self.get_valid_token()
        if not token:
            error_msg = 'No valid access token'
            logger.error(f"❌ Zalo send message failed: {error_msg}")
            logger.error(
                "OA status=%s is_active=%s token_expires_at=%s has_refresh_token=%s",
                self.status,
                self.is_active,
                self.token_expires_at,
                bool(self.refresh_token),
            )
            return {'error': error_msg, 'success': False}
        
        # Log token preview for debugging (hide middle part)
        token_preview = f"{token[:10]}...{token[-10:]}" if len(token) > 20 else "***"
        logger.debug(f"🔑 Using token: {token_preview}")
        
        try:
            url = 'https://openapi.zalo.me/v3.0/oa/message/cs'
            headers = {
                'access_token': token,
                'Content-Type': 'application/json'
            }
            payload = {
                'recipient': {
                    'user_id': user_id
                },
                'message': {
                    'text': text
                }
            }
            
            logger.info(f"📤 Sending Zalo message: user_id={user_id}, text_length={len(text)}, oa_id={self.oa_id}")
            logger.debug(f"📤 Zalo API URL: {url}")
            logger.debug(f"📤 Zalo API payload: {json.dumps(payload, ensure_ascii=False)}")
            
            response = requests.post(
                url,
                headers=headers,
                json=payload,
                timeout=10
            )
            
            logger.info(f"📡 Zalo API response: status={response.status_code}")
            
            try:
                result = response.json()
                logger.debug(f"📋 Zalo API response body: {json.dumps(result, ensure_ascii=False)[:500]}")
            except ValueError:
                result = {'error': f'Invalid JSON response: {response.text[:200]}', 'success': False}
                logger.error(f"❌ Zalo API invalid JSON: {response.text[:200]}")
                return result
            
            # Check if successful
            is_success = response.status_code == 200 and result.get('error') == 0
            result['success'] = is_success
            
            if is_success:
                logger.info(f"✅ Zalo message sent successfully: user_id={user_id}, message_id={result.get('message_id', 'N/A')}")
            else:
                error_code = result.get('error', 'Unknown')
                error_name = result.get('error_name', 'Unknown error')
                error_msg = result.get('message', 'No error message')
                logger.error(f"❌ Zalo message failed: error={error_code}, error_name={error_name}, message={error_msg}")
                logger.error(f"❌ Full Zalo response: {json.dumps(result, ensure_ascii=False)}")
                result['error'] = f"Zalo API error {error_code}: {error_name} - {error_msg}"
            
            return result
            
        except requests.exceptions.Timeout:
            error_msg = 'Zalo API timeout'
            logger.error(f"❌ Zalo send message timeout: {error_msg}")
            return {'error': error_msg, 'success': False}
        except requests.exceptions.RequestException as e:
            error_msg = f'Zalo API request error: {str(e)}'
            logger.error(f"❌ Zalo send message request error: {error_msg}")
            return {'error': error_msg, 'success': False}
        except Exception as e:
            error_msg = f'Unexpected error: {str(e)}'
            logger.error(f"❌ Zalo send message unexpected error: {error_msg}", exc_info=True)
            return {'error': error_msg, 'success': False}
    
    def send_image_message(self, user_id, image_url):
        """Gửi ảnh cho khách qua Zalo OA (message/cs, template media).

        Zalo tự tải ảnh từ ``image_url`` nên URL phải công khai trên internet.

        Args:
            user_id: Zalo user ID
            image_url: URL công khai của ảnh

        Returns:
            dict: phản hồi Zalo, thêm khoá ``success``
        """
        import logging
        logger = logging.getLogger(__name__)

        token = self.get_valid_token()
        if not token:
            error_msg = 'No valid access token'
            logger.error(f"❌ Zalo send image failed: {error_msg}")
            return {'error': error_msg, 'success': False}

        try:
            url = 'https://openapi.zalo.me/v3.0/oa/message/cs'
            headers = {'access_token': token, 'Content-Type': 'application/json'}
            payload = {
                'recipient': {'user_id': user_id},
                'message': {
                    'attachment': {
                        'type': 'template',
                        'payload': {
                            'template_type': 'media',
                            'elements': [{'media_type': 'image', 'url': image_url}],
                        },
                    }
                },
            }

            logger.info(f"📤 Sending Zalo image: user_id={user_id}, oa_id={self.oa_id}")

            response = requests.post(url, headers=headers, json=payload, timeout=20)

            try:
                result = response.json()
            except ValueError:
                logger.error(f"❌ Zalo API invalid JSON: {response.text[:200]}")
                return {'error': f'Invalid JSON response: {response.text[:200]}', 'success': False}

            is_success = response.status_code == 200 and result.get('error') == 0
            result['success'] = is_success

            if is_success:
                logger.info(f"✅ Zalo image sent: user_id={user_id}")
            else:
                result['error'] = (
                    f"Zalo API error {result.get('error', 'Unknown')}: "
                    f"{result.get('error_name', 'Unknown error')} - {result.get('message', 'No error message')}"
                )
                logger.error(f"❌ Zalo image failed: {result['error']}")

            return result

        except requests.exceptions.Timeout:
            logger.error("❌ Zalo send image timeout")
            return {'error': 'Zalo API timeout', 'success': False}
        except requests.exceptions.RequestException as e:
            logger.error(f"❌ Zalo send image request error: {e}")
            return {'error': f'Zalo API request error: {str(e)}', 'success': False}
        except Exception as e:
            logger.error(f"❌ Zalo send image unexpected error: {e}", exc_info=True)
            return {'error': f'Unexpected error: {str(e)}', 'success': False}

    def send_template_message(self, user_id, template_id, template_data):
        """
        Send a template message to a user
        
        Args:
            user_id: Zalo user ID
            template_id: Template ID from Zalo
            template_data: Dict of template parameters
            
        Returns:
            dict: Response from Zalo API or error dict
        """
        token = self.get_valid_token()
        if not token:
            return {'error': 'No valid access token', 'success': False}
        
        try:
            response = requests.post(
                'https://openapi.zalo.me/v3.0/oa/message/template',
                headers={
                    'access_token': token,
                    'Content-Type': 'application/json'
                },
                json={
                    'recipient': {
                        'user_id': user_id
                    },
                    'message': {
                        'attachment': {
                            'type': 'template',
                            'payload': {
                                'template_id': template_id,
                                'template_data': template_data
                            }
                        }
                    }
                },
                timeout=10
            )
            
            result = response.json()
            result['success'] = response.status_code == 200 and result.get('error') == 0
            return result
            
        except Exception as e:
            return {'error': str(e), 'success': False}
    
    def clean(self):
        """Validate model before saving"""
        # Allow saving without access_token initially (before OAuth)
        # Only enforce token requirement if OA is already connected (has oa_id) and is_active
        if self.oa_id and self.is_active and not self.access_token:
            raise ValidationError('Active OA must have an access token. Please complete OAuth flow first.')
    
    @classmethod
    def get_by_oa_id(cls, oa_id, user=None):
        """Get active OA by oa_id, optionally filtered by user"""
        try:
            queryset = cls.objects.filter(oa_id=oa_id, is_active=True)
            if user:
                queryset = queryset.filter(user=user)
            return queryset.first()
        except cls.DoesNotExist:
            return None
