"""
Django Admin for Facebook Integration
"""
from urllib.parse import urlencode

from django.contrib import admin
from django.utils.html import format_html
from django.urls import reverse
from django.utils import timezone
from core.admin_security import PreserveSensitiveFieldsAdminMixin
from core.facebook_models import FacebookPage


@admin.register(FacebookPage)
class FacebookPageAdmin(PreserveSensitiveFieldsAdminMixin, admin.ModelAdmin):
    """Admin interface for Facebook Pages"""

    sensitive_fields = (
        'app_secret',
        'page_access_token',
        'user_access_token',
        'webhook_verify_token',
    )
    
    list_display = [
        'page_name_display',
        'page_id',
        'company',
        'user',
        'status_badge',
        'token_status',
        'is_active',
        'last_sync_at',
        'created_at',
        'actions_column'
    ]
    
    list_filter = [
        'status',
        'is_active',
        'created_at',
        'company',
    ]
    
    search_fields = [
        'page_id',
        'page_name',
        'app_id',
        'company__name',
    ]
    
    readonly_fields = [
        'id',
        'page_id',
        'page_avatar_display',
        'token_status_detail',
        'oauth_connect_button',
        'created_at',
        'updated_at',
        'last_sync_at',
    ]
    
    fieldsets = (
        ('Page Information', {
            'fields': (
                'id',
                'page_id',
                'page_name',
                'page_avatar',
                'page_avatar_display',
            )
        }),
        ('App Credentials', {
            'fields': (
                'app_id',
                'app_secret',
                'oauth_connect_button',
            ),
            'classes': ('collapse',),
            'description': 'Nhập App ID và App Secret, sau đó click nút "Connect OAuth" để lấy access token.',
        }),
        ('OAuth Tokens', {
            'fields': (
                'page_access_token',
                'user_access_token',
                'token_expires_at',
                'token_status_detail',
            ),
            'classes': ('collapse',),
        }),
        ('Webhook Configuration', {
            'fields': (
                'webhook_verify_token',
            ),
            'classes': ('collapse',),
        }),
        ('Status & Metadata', {
            'fields': (
                'status',
                'is_active',
                'company',
                'user',
                'metadata',
            ),
            'description': (
                'Có thể cấu hình Flowise riêng theo từng Page trong `metadata`.<br>'
                'Ví dụ:<pre>{'
                '"flowise": {'
                '"api_base": "https://flowise-1.example.com/api/v1/prediction/", '
                '"flow_id": "flow-id-1", '
                '"api_token": "token-1", '
                '"request_timeout": 60'
                '}'
                '}</pre>'
                'Hoặc dùng key phẳng: '
                '`flowise_api_base`, `flowise_flow_id`, `flowise_api_token`, '
                '`flowise_request_timeout`, `flowise_allowed_hosts`, `flowise_allow_private_hosts`.'
            ),
        }),
        ('Timestamps', {
            'fields': (
                'created_at',
                'updated_at',
                'last_sync_at',
            ),
            'classes': ('collapse',),
        }),
    )
    
    actions = [
        'refresh_tokens',
        'sync_page_info',
        'activate_pages',
        'deactivate_pages',
    ]
    
    def page_name_display(self, obj):
        """Display Page name with avatar"""
        if obj.page_avatar:
            return format_html(
                '<img src="{}" style="width: 30px; height: 30px; border-radius: 50%; vertical-align: middle; margin-right: 10px;">'
                '<strong>{}</strong>',
                obj.page_avatar,
                obj.page_name or obj.page_id
            )
        return obj.page_name or obj.page_id
    page_name_display.short_description = 'Page Name'
    
    def page_avatar_display(self, obj):
        """Display Page avatar"""
        if obj.page_avatar:
            return format_html(
                '<img src="{}" style="max-width: 200px; max-height: 200px; border-radius: 10px;">',
                obj.page_avatar
            )
        return '-'
    page_avatar_display.short_description = 'Avatar'
    
    def status_badge(self, obj):
        """Display status as colored badge"""
        colors = {
            'active': 'green',
            'expired': 'orange',
            'revoked': 'red',
            'error': 'red',
        }
        color = colors.get(obj.status, 'gray')
        return format_html(
            '<span style="background-color: {}; color: white; padding: 3px 10px; border-radius: 3px;">{}</span>',
            color,
            obj.get_status_display()
        )
    status_badge.short_description = 'Status'
    
    def token_status(self, obj):
        """Display token validity status"""
        if obj.is_token_valid():
            if obj.needs_refresh():
                return format_html(
                    '<span style="color: orange;">⚠️ Needs Refresh</span>'
                )
            return format_html(
                '<span style="color: green;">✅ Valid</span>'
            )
        return format_html(
            '<span style="color: red;">❌ Invalid/Expired</span>'
        )
    token_status.short_description = 'Token'
    
    def token_status_detail(self, obj):
        """Detailed token status"""
        if not obj.page_access_token:
            return format_html('<span style="color: red;">No page access token</span>')
        
        if not obj.token_expires_at:
            return format_html('<span style="color: green;">Token set (no expiry)</span>')
        
        now = timezone.now()
        if now < obj.token_expires_at:
            time_left = obj.token_expires_at - now
            days_left = time_left.days
            hours_left = time_left.seconds // 3600
            
            if days_left > 7:
                return format_html(
                    '<span style="color: green;">✅ Valid for {} days</span>',
                    days_left
                )
            elif days_left > 0:
                return format_html(
                    '<span style="color: orange;">⚠️ Expires in {} days {} hours</span>',
                    days_left, hours_left
                )
            else:
                return format_html(
                    '<span style="color: orange;">⚠️ Expires in {} hours</span>',
                    hours_left
                )
        else:
            return format_html('<span style="color: red;">❌ Expired</span>')
    token_status_detail.short_description = 'Token Status'
    
    def oauth_connect_button(self, obj):
        """OAuth Connect Button"""
        if not obj.app_id or not obj.app_secret:
            return format_html(
                '<span style="color: orange;">⚠️ Vui lòng nhập App ID và App Secret trước</span>'
            )
        
        from django.conf import settings
        
        # Get base URL - Prefer production domain
        base_url = None
        
        if settings.ALLOWED_HOSTS:
            # Check for production domain first (priority order)
            production_domains = ['chat.mobilecity.vn', 'www.chat.mobilecity.vn']
            for domain in production_domains:
                if domain in settings.ALLOWED_HOSTS:
                    base_url = f'https://{domain}'
                    break
            
            # If no production domain found, check other hosts
            if not base_url:
                # Skip localhost and prefer other domains
                for host in settings.ALLOWED_HOSTS:
                    if host != '*' and host not in ['localhost', '127.0.0.1']:
                        # Use HTTPS for production domains
                        base_url = f'https://{host}'
                        break
                
                # If still no domain found, use localhost
                if not base_url:
                    host = 'localhost'
                    protocol = 'http'
                    port = ':8000' if settings.DEBUG else ''
                    base_url = f'{protocol}://{host}{port}'
        
        # Fallback to localhost
        if not base_url:
            base_url = 'http://localhost:8000'

        oauth_query = urlencode({
            'app_id': obj.app_id,
            'page_id': obj.page_id,
            'target_id': str(obj.id),
        })
        oauth_url = f'{base_url}/facebook/oauth/start/?{oauth_query}'
        connect_all_query = {
            'app_id': obj.app_id,
        }
        if obj.company_id:
            connect_all_query['company_id'] = str(obj.company_id)
        connect_all_url = f'{base_url}/facebook/oauth/start/?{urlencode(connect_all_query)}'
        
        # Use JavaScript to get current domain from browser (most reliable)
        js_fix = format_html(
            '<script>'
            '(function() {{'
            '  var appId = "{}";'
            '  var pageId = "{}";'
            '  var targetId = "{}";'
            '  var currentHost = window.location.host;'
            '  var currentProtocol = window.location.protocol;'
            '  var baseUrl = currentProtocol + "//" + currentHost;'
            '  var params = new URLSearchParams({{app_id: appId, page_id: pageId, target_id: targetId}});'
            '  var oauthUrl = baseUrl + "/facebook/oauth/start/?" + params.toString();'
            '  setTimeout(function() {{'
            '    var links = document.querySelectorAll("a[href*=\'/facebook/oauth/start/\']");'
            '    links.forEach(function(link) {{'
            '      if (link.href.includes("localhost") && currentHost !== "localhost") {{'
            '        link.href = oauthUrl;'
            '      }}'
            '    }});'
            '  }}, 100);'
            '}})();'
            '</script>',
            obj.app_id,
            obj.page_id,
            str(obj.id),
        )
        js_fix = ''
        
        if obj.page_access_token:
            return format_html(
                '{}'
                '<a href="{}" target="_blank" class="button" style="background-color: #4CAF50; color: white; padding: 10px 20px; text-decoration: none; border-radius: 5px; display: inline-block; margin-top: 10px;">'
                '🔄 Refresh OAuth Token</a>'
                '<a href="{}" target="_blank" class="button" style="background-color: #2196F3; color: white; padding: 10px 20px; text-decoration: none; border-radius: 5px; display: inline-block; margin: 10px 0 0 8px;">'
                '➕ Kết nối thêm Page</a>'
                '<br><small style="color: #666; margin-top: 5px; display: block;">Click để refresh token nếu cần</small>',
                js_fix, oauth_url, connect_all_url
            )
        else:
            return format_html(
                '{}'
                '<a href="{}" target="_blank" class="button" style="background-color: #2196F3; color: white; padding: 10px 20px; text-decoration: none; border-radius: 5px; display: inline-block; margin-top: 10px; font-weight: bold;">'
                '🔐 Connect OAuth (Lấy Access Token)</a>'
                '<a href="{}" target="_blank" class="button" style="background-color: #4CAF50; color: white; padding: 10px 20px; text-decoration: none; border-radius: 5px; display: inline-block; margin: 10px 0 0 8px;">'
                '➕ Kết nối thêm Page</a>'
                '<br><small style="color: #666; margin-top: 5px; display: block;">Click để kết nối Page và lấy access token</small>',
                js_fix, oauth_url, connect_all_url
            )
    oauth_connect_button.short_description = 'OAuth Connection'
    
    def actions_column(self, obj):
        """Action buttons"""
        return format_html(
            '<a class="button" href="#" onclick="refreshToken(\'{}\'); return false;">🔄 Refresh</a> '
            '<a class="button" href="#" onclick="syncPage(\'{}\'); return false;">🔃 Sync</a>',
            obj.page_id,
            obj.page_id
        )
    actions_column.short_description = 'Actions'
    
    def refresh_tokens(self, request, queryset):
        """Admin action to refresh tokens"""
        success_count = 0
        for page in queryset:
            success, error = page.refresh_access_token()
            if success:
                success_count += 1
        
        self.message_user(
            request,
            f'Successfully refreshed {success_count} out of {queryset.count()} tokens.'
        )
    refresh_tokens.short_description = 'Refresh access tokens'
    
    def sync_page_info(self, request, queryset):
        """Admin action to sync Page info"""
        success_count = 0
        for page in queryset:
            if page.sync_page_info():
                success_count += 1
        
        self.message_user(
            request,
            f'Successfully synced {success_count} out of {queryset.count()} Pages.'
        )
    sync_page_info.short_description = 'Sync Page information'
    
    def activate_pages(self, request, queryset):
        """Admin action to activate Pages"""
        count = queryset.update(is_active=True)
        self.message_user(request, f'Activated {count} Pages.')
    activate_pages.short_description = 'Activate selected Pages'
    
    def deactivate_pages(self, request, queryset):
        """Admin action to deactivate Pages"""
        count = queryset.update(is_active=False)
        self.message_user(request, f'Deactivated {count} Pages.')
    deactivate_pages.short_description = 'Deactivate selected Pages'
    
    def save_model(self, request, obj, form, change):
        """Override save to handle initial setup"""
        self.preserve_sensitive_fields(obj, form, change)

        # If this is a new Page without page_access_token, ensure it's not active yet
        if not change and not obj.page_access_token:
            # New Page without token - set to inactive
            obj.is_active = False
            obj.status = 'active'  # Will be updated after OAuth
        
        super().save_model(request, obj, form, change)
        
        # Show helpful message if Page was created without token
        if not change and not obj.page_access_token:
            self.message_user(
                request,
                '✅ Page created successfully! Please complete OAuth flow to get access token. '
                'Visit: /facebook/oauth/start/?app_id={}'.format(obj.app_id),
                level='info'
            )
