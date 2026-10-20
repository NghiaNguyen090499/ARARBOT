"""
Django admin configuration for core models
"""
import json
from datetime import datetime, timedelta
from django.contrib import admin, messages
from django.core.exceptions import PermissionDenied
from django.http import HttpResponse
from django.db.models import Count, Q, F
from django.utils.html import format_html
from django.urls import path
from django.shortcuts import render
from .models import (
    AIUsageCost,
    CannedResponse,
    Conversation,
    MarketingLead,
    FanpagePost,
    Article,
    ContentTopic,
    ContentAIRun,
    ConversationKPIEvent,
    Message,
    MessageDraft,
    ApiToken,
    Label,
    Customer,
    FlowiseLog,
    FlowiseIntentRecord,
    CompanyIntent,
    IntentExample,
    IntentVersion,
)
from .admin_models import Company, UserRole, ChannelPermission, ExternalIntegration, AuditLog
from .admin_security import PreserveSensitiveFieldsAdminMixin
from .product_models import Product, ProductConfig, ProductSpec, CustomerProductInterest
from .utils import exclude_hidden_duplicate_messages
# Import Zalo admin
from .zalo_admin import ZaloOfficialAccountAdmin

# Import Facebook admin
from .facebook_admin import FacebookPageAdmin


@admin.register(CompanyIntent)
class CompanyIntentAdmin(admin.ModelAdmin):
    list_display = ('name', 'company', 'domain', 'action_type', 'status', 'enabled', 'version', 'updated_at')
    list_filter = ('company', 'domain', 'action_type', 'status', 'enabled')
    search_fields = ('name', 'key', 'description', 'company__name')
    readonly_fields = ('id', 'version', 'published_at', 'created_at', 'updated_at')


@admin.register(IntentExample)
class IntentExampleAdmin(admin.ModelAdmin):
    list_display = ('intent', 'language', 'source', 'approved', 'created_at')
    list_filter = ('language', 'source', 'approved')
    search_fields = ('text', 'intent__name', 'intent__company__name')


@admin.register(IntentVersion)
class IntentVersionAdmin(admin.ModelAdmin):
    list_display = ('company', 'version', 'note', 'created_by', 'created_at')
    list_filter = ('company', 'created_at')
    readonly_fields = ('id', 'snapshot', 'created_at')


class ChannelFilter(admin.SimpleListFilter):
    """Filter messages by channel (extracted from session_id)"""
    title = 'Kênh'
    parameter_name = 'channel'
    
    def lookups(self, request, model_admin):
        return [
            ('zalo', 'Zalo'),
            ('web', 'Web'),
            ('facebook', 'Facebook'),
        ]
    
    def queryset(self, request, queryset):
        if self.value():
            return queryset.filter(session_id__startswith=f"{self.value()}:")
        return queryset


@admin.register(Conversation)
class ConversationAdmin(admin.ModelAdmin):
    list_display = ('session_id_display', 'channel', 'mode', 'message_count_display', 'last_message_at_formatted', 'created_at_formatted', 'status_display')
    list_filter = ('channel', 'mode', 'created_at')
    search_fields = ('session_id', 'user_id', 'assignee')
    readonly_fields = ('id', 'created_at', 'message_count_display', 'status_display')
    date_hierarchy = 'created_at'
    list_per_page = 50
    
    def session_id_display(self, obj):
        return format_html('<code>{}</code>', obj.session_id[:50])
    session_id_display.short_description = 'Session ID'
    session_id_display.admin_order_field = 'session_id'
    
    def message_count_display(self, obj):
        count = Message.objects.filter(session_id=obj.session_id).count()
        return format_html('<strong style="color: #007bff;">{}</strong>', count)
    message_count_display.short_description = 'Số tin nhắn'
    
    def last_message_at_formatted(self, obj):
        """Format timestamp with timezone conversion"""
        from django.utils import timezone as tz
        if obj.last_message_at:
            local_time = tz.localtime(obj.last_message_at)
            return local_time.strftime('%d/%m/%Y %H:%M:%S')
        return '-'
    last_message_at_formatted.short_description = 'Tin nhắn cuối'
    last_message_at_formatted.admin_order_field = 'last_message_at'
    
    def created_at_formatted(self, obj):
        """Format timestamp with timezone conversion"""
        from django.utils import timezone as tz
        if obj.created_at:
            local_time = tz.localtime(obj.created_at)
            return local_time.strftime('%d/%m/%Y %H:%M:%S')
        return '-'
    created_at_formatted.short_description = 'Tạo lúc'
    created_at_formatted.admin_order_field = 'created_at'
    
    def status_display(self, obj):
        if obj.closed_at:
            return format_html('<span style="color: #dc3545;">❌ Đã đóng</span>')
        return format_html('<span style="color: #28a745;">✅ Đang mở</span>')
    status_display.short_description = 'Trạng thái'


@admin.register(Message)
class MessageAdmin(admin.ModelAdmin):
    list_display = ('session_id_display', 'channel_display', 'direction_display', 'type', 'text_preview', 'ts_formatted')
    list_filter = (ChannelFilter, 'direction', 'type', 'ts')
    search_fields = ('session_id', 'text')
    readonly_fields = ('id', 'created_at', 'ts', 'raw_data_display')
    date_hierarchy = 'ts'
    actions = ['export_selected_to_excel', 'export_filtered_to_excel']
    change_list_template = 'admin/core/message/change_list.html'
    
    def get_queryset(self, request):
        qs = exclude_hidden_duplicate_messages(super().get_queryset(request))
        # Order by timestamp descending (newest first)
        return qs.order_by('-ts')
    
    def session_id_display(self, obj):
        return format_html('<code>{}</code>', obj.session_id[:50])
    session_id_display.short_description = 'Session ID'
    session_id_display.admin_order_field = 'session_id'
    
    def channel_display(self, obj):
        if ':' in obj.session_id:
            channel = obj.session_id.split(':')[0]
            colors = {
                'zalo': '#0084FF',
                'web': '#6c757d',
                'facebook': '#1877F2'
            }
            color = colors.get(channel, '#000')
            icons = {
                'zalo': '💙',
                'web': '🌐',
                'facebook': '📘'
            }
            icon = icons.get(channel, '📱')
            return format_html(
                '<span style="color: {}; font-weight: bold;">{} {}</span>',
                color, icon, channel.upper()
            )
        return '-'
    channel_display.short_description = 'Kênh'
    channel_display.admin_order_field = 'session_id'
    
    def direction_display(self, obj):
        icons = {
            'in': '⬇️',
            'out': '⬆️',
            'agent': '👤'
        }
        colors = {
            'in': '#28a745',
            'out': '#007bff',
            'agent': '#ffc107'
        }
        icon = icons.get(obj.direction, '📨')
        color = colors.get(obj.direction, '#000')
        return format_html(
            '<span style="color: {}; font-weight: bold;">{} {}</span>',
            color, icon, obj.get_direction_display()
        )
    direction_display.short_description = 'Hướng'
    direction_display.admin_order_field = 'direction'
    
    def text_preview(self, obj):
        if obj.text:
            preview = obj.text[:100] + '...' if len(obj.text) > 100 else obj.text
            return format_html('<span title="{}">{}</span>', obj.text, preview)
        return format_html('<span style="color: #999;">[{}]</span>', obj.type)
    text_preview.short_description = 'Nội dung'
    
    def ts_formatted(self, obj):
        """Format timestamp with timezone conversion"""
        from django.utils import timezone as tz
        # Convert to local timezone if needed
        if obj.ts:
            local_time = tz.localtime(obj.ts)
            return local_time.strftime('%d/%m/%Y %H:%M:%S')
        return '-'
    ts_formatted.short_description = 'Thời gian'
    ts_formatted.admin_order_field = 'ts'
    
    def raw_data_display(self, obj):
        if obj.raw:
            return format_html('<pre style="max-height: 300px; overflow: auto;">{}</pre>', 
                             json.dumps(obj.raw, indent=2, ensure_ascii=False))
        return '-'
    raw_data_display.short_description = 'Dữ liệu thô'
    
    def export_selected_to_excel(self, request, queryset):
        """Export selected messages to Excel"""
        return self._export_to_excel(request, queryset, 'selected')
    export_selected_to_excel.short_description = '📥 Xuất Excel cho các tin nhắn đã chọn'
    
    def export_filtered_to_excel(self, request, queryset):
        """Export all filtered messages to Excel"""
        return self._export_to_excel(request, queryset, 'filtered')
    export_filtered_to_excel.short_description = '📥 Xuất Excel cho tất cả tin nhắn đã lọc'
    
    def _export_to_excel(self, request, queryset, export_type='selected'):
        """Helper method to export messages to Excel"""
        try:
            from openpyxl import Workbook
            from openpyxl.styles import Font, Alignment, PatternFill
            from openpyxl.utils import get_column_letter
        except ImportError:
            return HttpResponse(
                '❌ Vui lòng cài đặt openpyxl: pip install openpyxl',
                status=500
            )
        
        # Create workbook
        wb = Workbook()
        ws = wb.active
        ws.title = 'Tin nhắn'
        
        # Headers
        headers = ['STT', 'Thời gian', 'Kênh', 'Session ID', 'Hướng', 'Loại', 'Nội dung', 'Attachments']
        ws.append(headers)
        
        # Style headers
        header_fill = PatternFill(start_color='366092', end_color='366092', fill_type='solid')
        header_font = Font(bold=True, color='FFFFFF')
        for cell in ws[1]:
            cell.fill = header_fill
            cell.font = header_font
            cell.alignment = Alignment(horizontal='center', vertical='center')
        
        # Add data
        for idx, msg in enumerate(queryset.order_by('-ts'), 1):
            # Extract channel from session_id
            channel = '-'
            if ':' in msg.session_id:
                channel = msg.session_id.split(':')[0].upper()
            
            # Format attachments
            attachments_str = ''
            if msg.attachments:
                attachments_str = ', '.join([str(a) for a in msg.attachments[:3]])
                if len(msg.attachments) > 3:
                    attachments_str += f' (+{len(msg.attachments) - 3} more)'
            
            # Format text
            text = msg.text or f'[{msg.type}]'
            if len(text) > 500:
                text = text[:500] + '...'
            
            # Format timestamp with timezone conversion for Excel
            from django.utils import timezone as tz
            if msg.ts:
                local_time = tz.localtime(msg.ts)
                formatted_time = local_time.strftime('%d/%m/%Y %H:%M:%S')
            else:
                formatted_time = '-'
            
            row = [
                idx,
                formatted_time,
                channel,
                msg.session_id,
                msg.get_direction_display(),
                msg.get_type_display(),
                text,
                attachments_str
            ]
            ws.append(row)
        
        # Auto-adjust column widths
        for col in range(1, len(headers) + 1):
            col_letter = get_column_letter(col)
            max_length = 0
            for row in ws[col_letter]:
                try:
                    if len(str(row.value)) > max_length:
                        max_length = len(str(row.value))
                except:
                    pass
            adjusted_width = min(max_length + 2, 50)
            ws.column_dimensions[col_letter].width = adjusted_width
        
        # Create response
        filename = f'messages_export_{datetime.now().strftime("%Y%m%d_%H%M%S")}.xlsx'
        response = HttpResponse(
            content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
        )
        response['Content-Disposition'] = f'attachment; filename="{filename}"'
        
        wb.save(response)
        return response
    
    def changelist_view(self, request, extra_context=None):
        """Override to add statistics"""
        extra_context = extra_context or {}
        
        # Get statistics
        total_messages = Message.objects.count()
        zalo_messages = Message.objects.filter(session_id__startswith='zalo:').count()
        web_messages = Message.objects.filter(session_id__startswith='web:').count()
        facebook_messages = Message.objects.filter(session_id__startswith='facebook:').count()
        
        # Messages by direction
        incoming = Message.objects.filter(direction='in').count()
        outgoing = Message.objects.filter(direction='out').count()
        agent = Message.objects.filter(direction='agent').count()
        
        # Today's messages (using timezone-aware datetime)
        from django.utils import timezone as tz
        today_start = tz.now().replace(hour=0, minute=0, second=0, microsecond=0)
        today_messages = Message.objects.filter(ts__gte=today_start).count()
        
        # Messages by date (last 7 days)
        last_7_days = []
        max_count = 0
        now = tz.now()
        for i in range(6, -1, -1):
            date = now - timedelta(days=i)
            date_start = date.replace(hour=0, minute=0, second=0, microsecond=0)
            date_end = date.replace(hour=23, minute=59, second=59, microsecond=999999)
            count = Message.objects.filter(ts__gte=date_start, ts__lte=date_end).count()
            if count > max_count:
                max_count = count
            last_7_days.append({
                'date': date.strftime('%d/%m'),
                'count': count
            })
        
        extra_context['stats'] = {
            'total': total_messages,
            'zalo': zalo_messages,
            'web': web_messages,
            'facebook': facebook_messages,
            'incoming': incoming,
            'outgoing': outgoing,
            'agent': agent,
            'today': today_messages,
            'last_7_days': last_7_days,
            'max_count': max_count if max_count > 0 else 1  # Prevent division by zero
        }
        
        return super().changelist_view(request, extra_context)


@admin.register(Label)
class LabelAdmin(admin.ModelAdmin):
    list_display = ('name', 'keywords_count', 'priority', 'is_active', 'created_at')
    list_filter = ('is_active', 'created_at')
    search_fields = ('name', 'description', 'keywords')
    ordering = ('-priority', 'name')
    fieldsets = (
        ('Thông tin cơ bản', {
            'fields': ('name', 'description', 'is_active', 'priority')
        }),
        ('Từ khóa', {
            'fields': ('keywords',),
            'description': 'Nhập danh sách từ khóa dưới dạng JSON array, ví dụ: ["mua", "muốn mua", "cần mua"]'
        }),
    )
    
    def keywords_count(self, obj):
        return len(obj.keywords) if obj.keywords else 0
    keywords_count.short_description = 'Số từ khóa'
    
    def get_form(self, request, obj=None, **kwargs):
        form = super().get_form(request, obj, **kwargs)
        # Thêm help text cho keywords field
        if 'keywords' in form.base_fields:
            form.base_fields['keywords'].help_text = 'Danh sách từ khóa dưới dạng JSON array. Ví dụ: ["mua", "muốn mua", "cần mua", "tìm mua"]'
        return form


class CustomerProductInterestInline(admin.TabularInline):
    """Inline để quản lý sản phẩm quan tâm ngay trong trang Customer"""
    model = CustomerProductInterest
    extra = 0
    fields = ('product', 'interest_level', 'config_interested', 'mentioned_at', 'notes')
    readonly_fields = ('mentioned_at',)
    autocomplete_fields = ['product', 'config_interested']


@admin.register(Customer)
class CustomerAdmin(admin.ModelAdmin):
    list_display = ('id', 'name', 'phone', 'store', 'products_count', 'products_latest', 'chat_id', 'updated_at')
    list_filter = ('store', 'updated_at', 'source')
    search_fields = ('name', 'phone', 'chat_id', 'conversation__session_id', 'products_latest')
    readonly_fields = ('id', 'created_at', 'updated_at')
    inlines = [CustomerProductInterestInline]
    
    fieldsets = (
        ('Thông tin cơ bản', {
            'fields': ('conversation', 'name', 'phone', 'store', 'source', 'chat_id')
        }),
        ('Nhu cầu', {
            'fields': ('needs_latest', 'needs_list', 'products_latest', 'products_list', 'intent_event')
        }),
        ('Metadata', {
            'fields': ('id', 'created_at', 'updated_at'),
            'classes': ('collapse',)
        }),
    )
    
    def products_count(self, obj):
        count = obj.product_interests.count()
        if count > 0:
            return format_html('<span style="color: #28a745; font-weight: bold;">🛒 {}</span>', count)
        return format_html('<span style="color: #999;">0</span>')
    products_count.short_description = 'SP quan tâm'


@admin.register(ApiToken)
class ApiTokenAdmin(PreserveSensitiveFieldsAdminMixin, admin.ModelAdmin):
    sensitive_fields = ('token',)
    list_display = ('name', 'company', 'token_preview', 'is_active', 'created_at', 'last_used_at')
    list_filter = ('company', 'is_active', 'created_at')
    search_fields = ('name', 'token', 'company__name', 'company__code')
    readonly_fields = ('id', 'created_at', 'last_used_at')
    
    def token_preview(self, obj):
        if not obj.token:
            return '-'
        if len(obj.token) <= 10:
            return '***'
        return f"{obj.token[:6]}...{obj.token[-4:]}"
    token_preview.short_description = 'Token'


class UserRoleInline(admin.TabularInline):
    """Inline form để thêm user vào công ty ngay trong trang chi tiết công ty"""
    model = UserRole
    extra = 1
    fields = ('user', 'role', 'is_active', 'created_by')
    raw_id_fields = ('user', 'created_by')
    verbose_name = 'Nhân viên'
    verbose_name_plural = 'Danh sách nhân viên'


@admin.register(Company)
class CompanyAdmin(admin.ModelAdmin):
    list_display = ('name', 'code', 'is_active', 'connection_summary', 'created_at', 'updated_at')
    list_filter = ('is_active', 'created_at')
    search_fields = ('name', 'code', 'contact_email', 'contact_phone')
    readonly_fields = ('created_at', 'updated_at', 'created_by')
    ordering = ('-created_at',)
    inlines = [UserRoleInline]

    def connection_summary(self, obj):
        stats = obj.get_connection_stats()
        return f"Zalo {stats['zalo']['active']}/{stats['zalo']['total']} · FB {stats['facebook']['active']}/{stats['facebook']['total']}"
    connection_summary.short_description = 'Kết nối'


@admin.register(UserRole)
class UserRoleAdmin(admin.ModelAdmin):
    list_display = ('user', 'company', 'role', 'is_active', 'created_at')
    list_filter = ('role', 'is_active', 'company')
    search_fields = ('user__username', 'user__email', 'company__name')
    raw_id_fields = ('user', 'company', 'created_by')
    ordering = ('-created_at',)


@admin.register(ChannelPermission)
class ChannelPermissionAdmin(admin.ModelAdmin):
    list_display = ('user_role', 'channel', 'can_send', 'can_manage', 'created_at')
    list_filter = ('channel', 'can_send', 'can_manage')
    search_fields = ('user_role__user__username', 'user_role__company__name')
    raw_id_fields = ('user_role',)
    ordering = ('-created_at',)


@admin.register(ExternalIntegration)
class ExternalIntegrationAdmin(PreserveSensitiveFieldsAdminMixin, admin.ModelAdmin):
    sensitive_fields = ('auth_secret',)
    list_display = (
        'name',
        'company',
        'provider',
        'purpose',
        'auth_type',
        'is_active',
        'status',
        'last_status_code',
        'last_checked_at',
    )
    list_filter = ('provider', 'purpose', 'auth_type', 'is_active', 'status', 'company')
    search_fields = ('name', 'company__name', 'base_url', 'description')
    raw_id_fields = ('company', 'created_by')
    readonly_fields = ('id', 'status', 'last_checked_at', 'last_status_code', 'last_error', 'created_at', 'updated_at')
    ordering = ('company__name', 'provider', 'purpose', 'name')


@admin.register(AuditLog)
class AuditLogAdmin(admin.ModelAdmin):
    list_display = ('action', 'user', 'company', 'target_type', 'target_id', 'created_at')
    list_filter = ('action', 'company', 'user', 'created_at')
    search_fields = ('description', 'user__username', 'company__name', 'target_type', 'target_id')
    readonly_fields = ('user', 'company', 'action', 'description', 'metadata', 'target_type', 'target_id', 'created_at')
    date_hierarchy = 'created_at'
    ordering = ('-created_at',)


# ================================
# Product Admin Configuration
# ================================

class ProductConfigInline(admin.TabularInline):
    """Inline để quản lý cấu hình sản phẩm ngay trong trang Product"""
    model = ProductConfig
    extra = 1
    fields = ('ten_san_pham', 'ma_hang_hoa', 'cau_hinh', 'gia_ban', 'gia_text', 'is_available')
    readonly_fields = ('created_at',)


class ProductSpecInline(admin.StackedInline):
    """Inline để quản lý thông số kỹ thuật ngay trong trang Product"""
    model = ProductSpec
    extra = 0
    max_num = 1
    fieldsets = (
        ('Màn hình & Chip', {
            'fields': ('man_hinh', 'chip', 'chip_ranking')
        }),
        ('RAM & ROM', {
            'fields': ('ram', 'rom_specs')
        }),
        ('Camera', {
            'fields': ('camera_sau', 'camera_truoc', 'camera_ranking')
        }),
        ('Pin & Kết nối', {
            'fields': ('pin', 'ket_noi')
        }),
        ('Tính năng đặc biệt', {
            'fields': ('tinh_nang_dac_biet', 'thong_so_khac'),
            'classes': ('collapse',)
        }),
    )


@admin.register(Product)
class ProductAdmin(admin.ModelAdmin):
    list_display = ('base_name', 'brand', 'category', 'config_count', 'has_spec', 'is_active', 'created_at')
    list_filter = ('brand', 'category', 'is_active', 'created_at')
    search_fields = ('base_name', 'brand', 'category')
    readonly_fields = ('id', 'created_at', 'updated_at')
    date_hierarchy = 'created_at'
    list_per_page = 50
    inlines = [ProductSpecInline, ProductConfigInline]
    
    fieldsets = (
        ('Thông tin cơ bản', {
            'fields': ('base_name', 'brand', 'category', 'is_active')
        }),
        ('Hình ảnh & Links', {
            'fields': ('url', 'image_urls', 'fetched_at'),
            'classes': ('collapse',)
        }),
        ('Metadata', {
            'fields': ('id', 'created_at', 'updated_at'),
            'classes': ('collapse',)
        }),
    )
    
    def config_count(self, obj):
        count = obj.configs.count()
        return format_html('<span style="color: #007bff; font-weight: bold;">{}</span>', count)
    config_count.short_description = 'Số cấu hình'
    
    def has_spec(self, obj):
        has_it = hasattr(obj, 'spec') and obj.spec is not None
        if has_it:
            return format_html('<span style="color: #28a745;">✅</span>')
        return format_html('<span style="color: #dc3545;">❌</span>')
    has_spec.short_description = 'Có Specs'


@admin.register(ProductConfig)
class ProductConfigAdmin(admin.ModelAdmin):
    list_display = ('ten_san_pham', 'product_link', 'ma_hang_hoa', 'price_display', 'is_available', 'updated_at')
    list_filter = ('is_available', 'product__brand', 'created_at')
    search_fields = ('ten_san_pham', 'ma_hang_hoa', 'cau_hinh', 'product__base_name')
    readonly_fields = ('id', 'created_at', 'updated_at')
    autocomplete_fields = ['product']
    list_per_page = 50
    
    fieldsets = (
        ('Thông tin cấu hình', {
            'fields': ('product', 'ten_san_pham', 'ma_hang_hoa', 'cau_hinh')
        }),
        ('Giá bán', {
            'fields': ('gia_ban', 'gia_text', 'is_available')
        }),
        ('Metadata', {
            'fields': ('id', 'created_at', 'updated_at'),
            'classes': ('collapse',)
        }),
    )
    
    def product_link(self, obj):
        if obj.product:
            return format_html('<a href="/admin/core/product/{}/change/">{}</a>', 
                             obj.product.id, obj.product.base_name[:30])
        return '-'
    product_link.short_description = 'Sản phẩm'
    
    def price_display(self, obj):
        return obj.get_price_display()
    price_display.short_description = 'Giá'


@admin.register(ProductSpec)
class ProductSpecAdmin(admin.ModelAdmin):
    list_display = ('product', 'chip', 'ram', 'rom_specs', 'performance_tier', 'updated_at')
    list_filter = ('chip_ranking', 'created_at')
    search_fields = ('product__base_name', 'chip', 'man_hinh')
    readonly_fields = ('id', 'created_at', 'updated_at', 'performance_tier')
    autocomplete_fields = ['product']
    
    fieldsets = (
        ('Sản phẩm', {
            'fields': ('product',)
        }),
        ('Màn hình & Chip', {
            'fields': ('man_hinh', 'chip', 'chip_ranking', 'performance_tier')
        }),
        ('RAM & ROM', {
            'fields': ('ram', 'rom_specs')
        }),
        ('Camera', {
            'fields': ('camera_sau', 'camera_truoc', 'camera_ranking')
        }),
        ('Pin & Kết nối', {
            'fields': ('pin', 'ket_noi')
        }),
        ('Khác', {
            'fields': ('tinh_nang_dac_biet', 'thong_so_khac'),
            'classes': ('collapse',)
        }),
        ('Metadata', {
            'fields': ('id', 'created_at', 'updated_at'),
            'classes': ('collapse',)
        }),
    )
    
    def performance_tier(self, obj):
        tier = obj.get_performance_tier()
        colors = {
            'flagship': '#dc3545',
            'high-end': '#fd7e14',
            'mid-range': '#28a745',
            'budget': '#17a2b8',
            'entry-level': '#6c757d',
            'unknown': '#999'
        }
        labels = {
            'flagship': '🏆 Flagship',
            'high-end': '⭐ High-end',
            'mid-range': '👍 Mid-range',
            'budget': '💰 Budget',
            'entry-level': '📱 Entry-level',
            'unknown': '❓ Unknown'
        }
        return format_html('<span style="color: {}; font-weight: bold;">{}</span>', 
                          colors.get(tier, '#999'), labels.get(tier, tier))
    performance_tier.short_description = 'Phân khúc'


@admin.register(CustomerProductInterest)
class CustomerProductInterestAdmin(admin.ModelAdmin):
    list_display = ('customer', 'product', 'interest_level_display', 'config_interested', 'mentioned_at')
    list_filter = ('interest_level', 'mentioned_at', 'product__brand')
    search_fields = ('customer__name', 'customer__phone', 'product__base_name', 'notes')
    readonly_fields = ('id', 'created_at', 'updated_at')
    autocomplete_fields = ['customer', 'product', 'config_interested']
    date_hierarchy = 'mentioned_at'
    
    fieldsets = (
        ('Liên kết', {
            'fields': ('customer', 'product', 'config_interested')
        }),
        ('Mức độ quan tâm', {
            'fields': ('interest_level', 'mentioned_at')
        }),
        ('Khoảng giá', {
            'fields': ('price_range_min', 'price_range_max')
        }),
        ('Ghi chú', {
            'fields': ('notes',)
        }),
        ('Metadata', {
            'fields': ('id', 'created_at', 'updated_at'),
            'classes': ('collapse',)
        }),
    )
    
    def interest_level_display(self, obj):
        colors = {
            'browsing': '#6c757d',
            'interested': '#17a2b8',
            'considering': '#ffc107',
            'intent_to_buy': '#28a745',
            'purchased': '#007bff',
        }
        icons = {
            'browsing': '👀',
            'interested': '💡',
            'considering': '🤔',
            'intent_to_buy': '🛒',
            'purchased': '✅',
        }
        return format_html(
            '<span style="color: {}; font-weight: bold;">{} {}</span>',
            colors.get(obj.interest_level, '#000'),
            icons.get(obj.interest_level, ''),
            obj.get_interest_level_display()
        )
    interest_level_display.short_description = 'Mức độ quan tâm'


@admin.register(FlowiseLog)
class FlowiseLogAdmin(admin.ModelAdmin):
    list_display = (
        'created_at_formatted',
        'session_id_display',
        'channel',
        'response_status',
        'is_error',
        'response_time_display',
        'question_preview',
        'response_preview',
    )
    list_filter = ('channel', 'is_error', 'created_at')
    search_fields = ('session_id', 'zalo_user_id', 'question', 'response_text')
    readonly_fields = (
        'id',
        'created_at',
        'session_id',
        'zalo_user_id',
        'channel',
        'question',
        'response_text',
        'response_status',
        'response_time_ms',
        'response_keys',
        'source_documents',
        'sql_query',
        'sql_result',
        'agent_flow_data',
        'agent_reasoning',
        'chat_history_count',
        'token_usage',
        'full_response',
        'is_error',
        'error_message',
        'issue_flags',
        'analysis_summary',
    )
    date_hierarchy = 'created_at'
    list_per_page = 50

    def session_id_display(self, obj):
        return format_html('<code>{}</code>', obj.session_id[:50])
    session_id_display.short_description = 'Session ID'
    session_id_display.admin_order_field = 'session_id'

    def response_time_display(self, obj):
        return format_html('<span>{}ms</span>', obj.response_time_ms or 0)
    response_time_display.short_description = 'Time'
    response_time_display.admin_order_field = 'response_time_ms'

    def question_preview(self, obj):
        text = obj.question or ''
        preview = text[:80] + '...' if len(text) > 80 else text
        return format_html('<span title="{}">{}</span>', text, preview)
    question_preview.short_description = 'Cau hoi'

    def response_preview(self, obj):
        text = obj.response_text or ''
        preview = text[:80] + '...' if len(text) > 80 else text
        return format_html('<span title="{}">{}</span>', text, preview)
    response_preview.short_description = 'Response'

    def created_at_formatted(self, obj):
        from django.utils import timezone as tz
        if obj.created_at:
            local_time = tz.localtime(obj.created_at)
            return local_time.strftime('%d/%m/%Y %H:%M:%S')
        return '-'
    created_at_formatted.short_description = 'Thoi gian'
    created_at_formatted.admin_order_field = 'created_at'


@admin.register(ConversationKPIEvent)
class ConversationKPIEventAdmin(admin.ModelAdmin):
    list_display = ('created_at', 'event_type', 'actor_type', 'source', 'session_id', 'conversation', 'lead')
    list_filter = ('event_type', 'actor_type', 'source', 'created_at')
    search_fields = ('session_id', 'event_type', 'source')
    readonly_fields = (
        'id',
        'conversation',
        'customer',
        'sales_customer',
        'lead',
        'session_id',
        'event_type',
        'actor_type',
        'source',
        'metadata',
        'created_at',
    )
    date_hierarchy = 'created_at'
    list_per_page = 100


@admin.register(AIUsageCost)
class AIUsageCostAdmin(admin.ModelAdmin):
    list_display = (
        'created_at',
        'session_id',
        'provider',
        'model_name',
        'total_tokens',
        'api_cost_vnd',
        'infra_cost_vnd',
        'total_cost_vnd',
    )
    list_filter = ('provider', 'model_name', 'created_at')
    search_fields = ('session_id', 'provider', 'model_name')
    readonly_fields = (
        'id',
        'flowise_log',
        'conversation',
        'session_id',
        'provider',
        'model_name',
        'input_tokens',
        'output_tokens',
        'total_tokens',
        'api_cost_vnd',
        'infra_cost_vnd',
        'total_cost_vnd',
        'pricing_snapshot',
        'created_at',
    )
    date_hierarchy = 'created_at'
    list_per_page = 100


@admin.register(FlowiseIntentRecord)
class FlowiseIntentRecordAdmin(admin.ModelAdmin):
    list_display = (
        'created_at_formatted',
        'session_id_display',
        'channel',
        'intent_display',
        'stop_bot',
        'review_status',
        'auto_reply_acceptable',
    )
    list_filter = ('channel', 'review_status', 'stop_bot', 'created_at')
    search_fields = (
        'session_id',
        'chat_id',
        'intent',
        'event_type',
        'user_question',
        'bot_response',
    )
    readonly_fields = (
        'id',
        'created_at',
        'updated_at',
        'session_id',
        'chat_id',
        'channel',
        'conversation',
        'flowise_intent',
        'intent',
        'intent_detail',
        'intent_detail_user',
        'intent_detail_bot',
        'event_type',
        'event_text',
        'confidence',
        'entities',
        'stop_bot',
        'user_question',
        'bot_response',
        'reply_source',
        'original_mid',
        'payload',
        'reviewed_by',
        'reviewed_at',
    )
    date_hierarchy = 'created_at'
    list_per_page = 50

    def session_id_display(self, obj):
        return format_html('<code>{}</code>', obj.session_id[:60])
    session_id_display.short_description = 'Session ID'
    session_id_display.admin_order_field = 'session_id'

    def intent_display(self, obj):
        return obj.intent or obj.event_type or obj.flowise_intent or '-'
    intent_display.short_description = 'Intent'

    def created_at_formatted(self, obj):
        from django.utils import timezone as tz
        if obj.created_at:
            return tz.localtime(obj.created_at).strftime('%d/%m/%Y %H:%M:%S')
        return '-'
    created_at_formatted.short_description = 'Thoi gian'
    created_at_formatted.admin_order_field = 'created_at'


# ================================
# Sales Admin Configuration
# ================================

from .sales_models import SalesCustomer, SalesLead, SalesActivity, PriceQuote



class SalesLeadInline(admin.StackedInline):
    """Inline leads trong trang SalesCustomer - hiện đầy đủ Product + Spec + Giá"""
    model = SalesLead
    extra = 0
    show_change_link = True
    autocomplete_fields = ['product']
    fields = (
        ('need_type', 'status', 'priority'),
        ('product', 'product_interest_text', 'preferred_config'),
        'product_info_display',
        ('budget_min', 'budget_max'),
        'customer_need_detail',
        ('store', 'assigned_to'),
        ('source_channel', 'source_intent'),
        ('next_follow_up', 'updated_at'),
    )
    readonly_fields = ('updated_at', 'product_info_display')

    def product_info_display(self, obj):
        """Hiện thông tin Product: giá + specs tóm tắt"""
        if not obj.pk:
            return '-'

        parts = []

        # Lấy giá từ ProductConfig (nếu có product link)
        if obj.product:
            configs = obj.product.configs.filter(gia_ban__isnull=False).order_by('gia_ban')
            if configs.exists():
                prices = [f"{c.ten_san_pham}: {c.gia_ban:,.0f}d".replace(",", ".")
                          for c in configs[:5]]
                parts.append(
                    '<strong style="color:#28a745;">GIA:</strong><br>' +
                    '<br>'.join(prices)
                )
                if configs.count() > 5:
                    parts.append(f'<em>... +{configs.count()-5} configs</em>')

            # Lấy specs
            try:
                spec = obj.product.spec
                spec_items = []
                if spec.chip:
                    spec_items.append(f'Chip: {spec.chip}')
                if spec.ram:
                    spec_items.append(f'RAM: {spec.ram}')
                if spec.rom_specs:
                    spec_items.append(f'ROM: {spec.rom_specs}')
                if spec.man_hinh:
                    mh = spec.man_hinh[:80]
                    spec_items.append(f'Man hinh: {mh}')
                if spec.camera_sau:
                    cam = spec.camera_sau[:60]
                    spec_items.append(f'Camera: {cam}')
                if spec.pin:
                    pin = spec.pin[:60]
                    spec_items.append(f'Pin: {pin}')

                if spec_items:
                    tier = spec.get_performance_tier()
                    tier_colors = {
                        'flagship': '#dc3545', 'high-end': '#fd7e14',
                        'mid-range': '#28a745', 'budget': '#17a2b8',
                    }
                    tier_label = f'<span style="color:{tier_colors.get(tier, "#999")}; font-weight:bold;">[{tier.upper()}]</span>'
                    parts.append(
                        f'<strong style="color:#007bff;">SPECS {tier_label}:</strong><br>' +
                        ' | '.join(spec_items)
                    )
            except Exception:
                pass

        # Lấy báo giá đã tạo (nếu có)
        if obj.pk:
            quotes = obj.price_quotes.all().order_by('-created_at')[:3]
            if quotes.exists():
                q_items = []
                for q in quotes:
                    status_colors = {
                        'draft': '#6c757d', 'sent': '#17a2b8',
                        'accepted': '#28a745', 'rejected': '#dc3545',
                    }
                    color = status_colors.get(q.status, '#000')
                    q_items.append(
                        f'{q.product_name}: '
                        f'<strong>{q.final_price:,.0f}d</strong> '
                        f'<span style="color:{color};">[{q.get_status_display()}]</span>'
                        .replace(",", ".")
                    )
                parts.append(
                    '<strong style="color:#dc3545;">BAO GIA:</strong><br>' +
                    '<br>'.join(q_items)
                )

        if not parts:
            if obj.product:
                return format_html('<span style="color:#999;">Chưa có giá/thông số cho sản phẩm này</span>')
            return format_html('<span style="color:#999;">Chưa chọn sản phẩm (chỉ có nội dung text)</span>')

        html = '<div style="background:#f8f9fa; padding:8px 12px; border-radius:4px; border-left:3px solid #007bff; margin:4px 0; font-size:12px; line-height:1.6;">' + '<br><br>'.join(parts) + '</div>'
        return format_html(html)
    product_info_display.short_description = 'Thong tin san pham & gia'


@admin.register(SalesCustomer)
class SalesCustomerAdmin(admin.ModelAdmin):
    list_display = (
        'name', 'phone', 'source', 'preferred_store',
        'product_latest_display', 'need_latest_display',
        'budget_display', 'tier_display',
        'total_orders', 'total_spent_display',
        'last_contact_at_formatted', 'updated_at',
    )
    list_filter = ('source', 'preferred_store', 'need_type_latest', 'created_at')
    search_fields = (
        'name', 'phone', 'email', 'address', 'notes',
        'product_interest_latest', 'intent_detail_latest',
    )
    readonly_fields = ('id', 'created_at', 'updated_at')
    inlines = [SalesLeadInline]
    list_per_page = 30

    fieldsets = (
        ('Thong tin co ban', {
            'fields': ('name', 'phone', 'email', 'gender', 'address')
        }),
        ('Nguon & Kenh', {
            'fields': ('source', 'preferred_store', 'social_ids')
        }),
        ('San pham quan tam', {
            'fields': (
                'product_interest_latest', 'product_interest_list',
                'preferred_config',
            ),
            'description': 'SP KH dang quan tam va lich su SP da hoi'
        }),
        ('Ngan sach', {
            'fields': ('budget_min', 'budget_max'),
        }),
        ('Nhu cau & Intent', {
            'fields': (
                'need_type_latest', 'need_type_list',
                'intent_latest', 'intent_detail_latest',
                'intent_list', 'intent_detail_list',
            ),
            'description': 'Nhu cau moi nhat va lich su nhu cau / intent tu bot'
        }),

        ('Tong hop', {
            'fields': ('total_orders', 'total_spent', 'tags', 'notes')
        }),
        ('Timestamps', {
            'fields': ('last_contact_at', 'id', 'created_at', 'updated_at'),
            'classes': ('collapse',)
        }),
    )

    def product_latest_display(self, obj):
        text = obj.product_interest_latest
        if text:
            short = text[:30] + '...' if len(text) > 30 else text
            count = len(obj.product_interest_list) if obj.product_interest_list else 0
            if count > 1:
                return format_html(
                    '<span title="{}">📱 {} <small style="color:#999;">(+{})</small></span>',
                    text, short, count - 1
                )
            return format_html('<span title="{}">📱 {}</span>', text, short)
        return format_html('<span style="color:#ccc;">-</span>')
    product_latest_display.short_description = 'SP quan tam'

    def need_latest_display(self, obj):
        text = obj.need_type_latest
        if text:
            icons = {
                'mua_hang': '🛒', 'sua_chua': '🔧', 'hoi_gia': '❓',
                'dat_coc': '💰', 'tra_gop': '💳', 'thu_cu': '🔄',
                'phu_kien': '🎧', 'len_doi': '⬆️',
            }
            icon = icons.get(text.lower(), '📋')
            return format_html('{} {}', icon, text)
        return format_html('<span style="color:#ccc;">-</span>')
    need_latest_display.short_description = 'Nhu cau'

    def budget_display(self, obj):
        if obj.budget_min or obj.budget_max:
            parts = []
            if obj.budget_min:
                parts.append(f"{obj.budget_min / 1_000_000:.0f}tr")
            if obj.budget_max:
                parts.append(f"{obj.budget_max / 1_000_000:.0f}tr")
            return ' - '.join(parts)
        return '-'
    budget_display.short_description = 'Ngan sach'

    def open_leads_display(self, obj):
        count = obj.open_leads_count
        if count > 0:
            return format_html(
                '<span style="color: #28a745; font-weight: bold;">🔥 {}</span>', count
            )
        return format_html('<span style="color: #999;">0</span>')
    open_leads_display.short_description = 'Leads mo'

    def tier_display(self, obj):
        tier = obj.customer_tier
        styles = {
            'vip': ('💎', '#dc3545'),
            'gold': ('🥇', '#fd7e14'),
            'silver': ('🥈', '#6c757d'),
            'normal': ('👤', '#adb5bd'),
        }
        icon, color = styles.get(tier, ('👤', '#000'))
        return format_html(
            '<span style="color: {}; font-weight: bold;">{} {}</span>',
            color, icon, tier.upper()
        )
    tier_display.short_description = 'Hạng'

    def total_spent_display(self, obj):
        if obj.total_spent:
            return f"{obj.total_spent:,.0f}đ".replace(",", ".")
        return '0đ'
    total_spent_display.short_description = 'Chi tiêu'

    def last_contact_at_formatted(self, obj):
        from django.utils import timezone as tz
        if obj.last_contact_at:
            return tz.localtime(obj.last_contact_at).strftime('%d/%m/%Y %H:%M')
        return '-'
    last_contact_at_formatted.short_description = 'Liên hệ cuối'
    last_contact_at_formatted.admin_order_field = 'last_contact_at'



class SalesActivityInline(admin.TabularInline):
    """Inline timeline trong trang SalesLead"""
    model = SalesActivity
    extra = 0
    fields = ('activity_type', 'description', 'performed_by', 'created_at')
    readonly_fields = ('created_at',)
    ordering = ('-created_at',)


class PriceQuoteInline(admin.TabularInline):
    """Inline bao gia trong trang SalesLead"""
    model = PriceQuote
    extra = 0
    fields = (
        'product_name', 'quote_type', 'list_price',
        'discount_amount', 'trade_in_value', 'final_price',
        'status', 'created_at',
    )
    readonly_fields = ('created_at',)
    show_change_link = True


@admin.register(SalesLead)
class SalesLeadAdmin(admin.ModelAdmin):
    list_display = (
        'customer_display', 'need_type_display', 'product_interest_text',
        'status_display', 'priority_display', 'store',
        'assigned_to', 'days_open_display',
        'next_follow_up_formatted', 'updated_at',
    )
    list_filter = ('status', 'need_type', 'priority', 'store', 'source_channel', 'created_at')
    search_fields = (
        'customer__name', 'customer__phone',
        'product_interest_text', 'customer_need_detail',
    )
    readonly_fields = ('id', 'created_at', 'updated_at')
    autocomplete_fields = ['customer', 'product', 'assigned_to']
    inlines = [PriceQuoteInline, SalesActivityInline]
    list_per_page = 30
    date_hierarchy = 'created_at'

    fieldsets = (
        ('Khách hàng', {
            'fields': ('customer', 'conversation')
        }),
        ('Nhu cầu', {
            'fields': (
                'need_type', 'product', 'product_interest_text',
                'customer_need_detail', 'preferred_config',
                'budget_min', 'budget_max',
            )
        }),
        ('Pipeline', {
            'fields': ('status', 'priority', 'store', 'assigned_to')
        }),
        ('Kết quả', {
            'fields': ('deal_value', 'lost_reason', 'lost_note', 'closed_at')
        }),
        ('Follow-up', {
            'fields': ('next_follow_up',)
        }),
        ('Nguồn', {
            'fields': ('source_channel', 'source_intent')
        }),
        ('Metadata', {
            'fields': ('id', 'created_at', 'updated_at'),
            'classes': ('collapse',)
        }),
    )

    def customer_display(self, obj):
        return f"{obj.customer.name or 'N/A'} ({obj.customer.phone})"
    customer_display.short_description = 'Khách hàng'

    def need_type_display(self, obj):
        icons = {
            'buy_new': '🛒', 'upgrade': '⬆️', 'repair': '🔧',
            'accessory': '🎧', 'inquiry': '❓', 'trade_in': '🔄',
            'installment': '💳', 'other': '📋',
        }
        icon = icons.get(obj.need_type, '📋')
        return format_html('{} {}', icon, obj.get_need_type_display())
    need_type_display.short_description = 'Nhu cầu'

    def status_display(self, obj):
        colors = {
            'new': '#17a2b8', 'contacted': '#6c757d',
            'qualified': '#007bff', 'proposal': '#fd7e14',
            'negotiation': '#ffc107', 'deposit': '#20c997',
            'won': '#28a745', 'lost': '#dc3545', 'dormant': '#adb5bd',
        }
        color = colors.get(obj.status, '#000')
        return format_html(
            '<span style="color: {}; font-weight: bold;">{}</span>',
            color, obj.get_status_display()
        )
    status_display.short_description = 'Trạng thái'

    def priority_display(self, obj):
        icons = {'low': '🔵', 'medium': '🟡', 'high': '🟠', 'urgent': '🔴'}
        return format_html('{} {}', icons.get(obj.priority, ''), obj.get_priority_display())
    priority_display.short_description = 'Ưu tiên'

    def days_open_display(self, obj):
        days = obj.days_open
        if not obj.is_open:
            return format_html('<span style="color: #999;">{}d (closed)</span>', days)
        if days > 7:
            return format_html('<span style="color: #dc3545; font-weight: bold;">{}d ⚠️</span>', days)
        return f"{days}d"
    days_open_display.short_description = 'Ngày mở'

    def next_follow_up_formatted(self, obj):
        from django.utils import timezone as tz
        if obj.next_follow_up:
            local = tz.localtime(obj.next_follow_up)
            if obj.next_follow_up < tz.now():
                return format_html(
                    '<span style="color: #dc3545; font-weight: bold;">⏰ {}</span>',
                    local.strftime('%d/%m %H:%M')
                )
            return local.strftime('%d/%m %H:%M')
        return '-'
    next_follow_up_formatted.short_description = 'Follow-up'
    next_follow_up_formatted.admin_order_field = 'next_follow_up'


@admin.register(SalesActivity)
class SalesActivityAdmin(admin.ModelAdmin):
    list_display = ('lead', 'activity_type', 'description_preview', 'performed_by', 'created_at')
    list_filter = ('activity_type', 'created_at')
    search_fields = ('description', 'lead__customer__name', 'lead__customer__phone')
    readonly_fields = ('id', 'created_at')
    date_hierarchy = 'created_at'

    def description_preview(self, obj):
        text = obj.description or ''
        return text[:80] + '...' if len(text) > 80 else text
    description_preview.short_description = 'Nội dung'



@admin.register(PriceQuote)
class PriceQuoteAdmin(admin.ModelAdmin):
    list_display = (
        'product_name', 'quote_type',
        'list_price_display', 'discount_display',
        'trade_in_display', 'final_price_display',
        'status_display', 'lead_display', 'created_at',
    )
    list_filter = ('status', 'quote_type', 'created_at')
    search_fields = (
        'product_name', 'lead__customer__name',
        'lead__customer__phone', 'discount_note',
    )
    readonly_fields = ('id', 'created_at', 'updated_at')
    autocomplete_fields = ['lead', 'product', 'product_config']
    date_hierarchy = 'created_at'
    list_per_page = 30

    fieldsets = (
        ('Lead', {
            'fields': ('lead',)
        }),
        ('San pham', {
            'fields': ('product', 'product_config', 'product_name', 'product_config_text', 'quote_type')
        }),
        ('Gia', {
            'fields': (
                'list_price', 'discount_amount', 'discount_note',
                'trade_in_value', 'trade_in_device',
                'extra_fee', 'extra_fee_note', 'final_price',
            )
        }),
        ('Tra gop', {
            'fields': ('installment_months', 'installment_monthly', 'installment_provider'),
            'classes': ('collapse',)
        }),
        ('Status', {
            'fields': ('status', 'valid_until', 'notes', 'created_by')
        }),
        ('Metadata', {
            'fields': ('id', 'created_at', 'updated_at'),
            'classes': ('collapse',)
        }),
    )

    def _fmt(self, val):
        if val:
            return f"{val:,.0f}d".replace(",", ".")
        return '-'

    def list_price_display(self, obj):
        return self._fmt(obj.list_price)
    list_price_display.short_description = 'Gia niem yet'

    def discount_display(self, obj):
        if obj.discount_amount:
            return format_html(
                '<span style="color: #28a745;">-{} ({}%)</span>',
                self._fmt(obj.discount_amount), obj.discount_percent
            )
        return '-'
    discount_display.short_description = 'Giam gia'

    def trade_in_display(self, obj):
        if obj.trade_in_value:
            device = f' ({obj.trade_in_device})' if obj.trade_in_device else ''
            return format_html(
                '<span style="color: #007bff;">-{}{}</span>',
                self._fmt(obj.trade_in_value), device
            )
        return '-'
    trade_in_display.short_description = 'Thu cu'

    def final_price_display(self, obj):
        return format_html(
            '<strong style="color: #dc3545;">{}</strong>',
            self._fmt(obj.final_price)
        )
    final_price_display.short_description = 'Gia cuoi'

    def status_display(self, obj):
        colors = {
            'draft': '#6c757d', 'sent': '#17a2b8',
            'accepted': '#28a745', 'rejected': '#dc3545', 'expired': '#adb5bd',
        }
        return format_html(
            '<span style="color: {};">{}</span>',
            colors.get(obj.status, '#000'), obj.get_status_display()
        )
    status_display.short_description = 'Trang thai'

    def lead_display(self, obj):
        return f"{obj.lead.customer.name or obj.lead.customer.phone}"
    lead_display.short_description = 'Khach hang'


@admin.register(CannedResponse)
class CannedResponseAdmin(admin.ModelAdmin):
    list_display = ('shortcut', 'title', 'company', 'is_active', 'sort_order', 'usage_count', 'updated_at')
    list_filter = ('company', 'is_active')
    search_fields = ('shortcut', 'title', 'content')
    ordering = ('company', 'sort_order', 'shortcut')
    readonly_fields = ('usage_count', 'created_at', 'updated_at')
    fieldsets = (
        (None, {'fields': ('company', 'shortcut', 'title', 'content')}),
        ('Hiển thị', {'fields': ('is_active', 'sort_order')}),
        ('Thông tin', {'fields': ('created_by', 'usage_count', 'created_at', 'updated_at')}),
    )


@admin.register(MarketingLead)
class MarketingLeadAdmin(admin.ModelAdmin):
    list_display = ('created_at', 'name', 'phone', 'industry', 'volume', 'utm_source', 'status')
    list_filter = ('status', 'industry', 'volume', 'utm_source')
    search_fields = ('name', 'phone', 'email', 'business_name', 'note')
    date_hierarchy = 'created_at'
    ordering = ('-created_at',)
    list_editable = ('status',)
    readonly_fields = (
        'landing_path', 'referrer', 'utm_source', 'utm_medium', 'utm_campaign',
        'utm_term', 'utm_content', 'user_agent', 'ip_hash', 'created_at', 'updated_at',
    )
    fieldsets = (
        ('Khách', {'fields': ('name', 'phone', 'email', 'business_name', 'industry', 'volume', 'note')}),
        ('Xử lý', {'fields': ('status', 'handled_by', 'handled_note', 'contacted_at')}),
        ('Nguồn', {
            'description': 'Dùng để biết kênh nào ra khách. Chỉ đọc, ghi từ lúc gửi form.',
            'fields': (
                'landing_path', 'referrer', 'utm_source', 'utm_medium',
                'utm_campaign', 'utm_term', 'utm_content',
            ),
        }),
        ('Kỹ thuật', {'classes': ('collapse',), 'fields': ('user_agent', 'ip_hash', 'created_at', 'updated_at')}),
    )


@admin.register(Article)
class ArticleAdmin(admin.ModelAdmin):
    """Soạn và duyệt ở /bai-viet/ (có bảng kiểm SEO, phân quyền). Admin này để soi dữ liệu."""
    list_display = ('title', 'slug', 'status', 'published_on', 'updated_on', 'updated_by')
    list_filter = ('status',)
    search_fields = ('title', 'slug', 'keyword')
    readonly_fields = ('created_by', 'updated_by', 'approved_by', 'created_at', 'updated_at')


@admin.register(ContentAIRun)
class ContentAIRunAdmin(admin.ModelAdmin):
    """Nhật ký AI soạn nội dung: ai bấm, model nào, tốn bao nhiêu."""
    list_display = ('created_at', 'kind', 'status', 'model', 'cost_usd', 'created_by', 'article')
    list_filter = ('kind', 'status', 'model')
    readonly_fields = [f.name for f in ContentAIRun._meta.fields]

    def has_add_permission(self, request):
        return False


@admin.register(ContentTopic)
class ContentTopicAdmin(admin.ModelAdmin):
    list_display = ('title', 'keyword', 'audience', 'status', 'source', 'created_at')
    list_filter = ('status', 'source')


@admin.register(FanpagePost)
class FanpagePostAdmin(admin.ModelAdmin):
    """
    Giao diện chính là trang /fanpage/ trong console (có phân quyền soạn/duyệt);
    admin này giữ lại để soi dữ liệu khi có sự cố.

    Duyệt bài đăng Fanpage. Luồng: "Soạn nháp mới" -> sửa nội dung nếu cần ->
    chọn bài -> "Duyệt & hẹn giờ đăng". Facebook tự đăng đúng giờ hẹn (mặc định
    T2/T4/T6 20:00); muốn rút lại thì "Huỷ lịch" trước giờ đăng.
    """
    list_display = ('status', 'scheduled_for', 'kind', 'preview', 'link_short', 'approved_by')
    list_filter = ('status', 'kind')
    search_fields = ('message', 'source_key')
    ordering = ('status', 'scheduled_for', '-created_at')
    readonly_fields = (
        'kind', 'source_key', 'status', 'scheduled_for', 'published_at', 'fb_post_id',
        'permalink', 'error', 'stats', 'stats_updated_at', 'created_by', 'approved_by',
        'created_at', 'updated_at',
    )
    fields = ('message', 'link') + readonly_fields
    actions = ('approve_and_schedule', 'cancel_schedule', 'reject_drafts', 'sync_status')
    change_list_template = 'admin/core/fanpagepost/change_list.html'

    @admin.display(description='Nội dung')
    def preview(self, obj):
        return (obj.message or '').strip().splitlines()[0][:90] if obj.message.strip() else ''

    @admin.display(description='Link')
    def link_short(self, obj):
        return obj.link.split('?', 1)[0].replace('https://', '') if obj.link else '-'

    def get_readonly_fields(self, request, obj=None):
        # Bài đã gửi lên Facebook: sửa ở đây không đổi được bài bên đó, nên khoá lại.
        if obj and obj.status not in ('draft', 'failed'):
            return ('message', 'link') + self.readonly_fields
        return self.readonly_fields

    def has_add_permission(self, request):
        return False  # nháp sinh từ bài hướng dẫn qua nút "Soạn nháp mới"

    def get_urls(self):
        from django.urls import path

        custom = [
            path(
                'soan-nhap/',
                self.admin_site.admin_view(self.create_drafts_view),
                name='core_fanpagepost_create_drafts',
            ),
        ]
        return custom + super().get_urls()

    def create_drafts_view(self, request):
        from django.http import HttpResponseNotAllowed
        from django.shortcuts import redirect

        from . import fanpage

        if request.method != 'POST':
            return HttpResponseNotAllowed(['POST'])
        if not self.has_change_permission(request):
            raise PermissionDenied
        created = fanpage.create_drafts(limit=6)
        if created:
            self.message_user(request, f'Đã soạn {len(created)} nháp mới. Đọc, sửa nếu cần, rồi duyệt.')
        else:
            self.message_user(request, 'Không còn nội dung mới để soạn: mọi bài và mẹo đều đã có nháp.', level=messages.WARNING)
        return redirect('admin:core_fanpagepost_changelist')

    def changelist_view(self, request, extra_context=None):
        from . import fanpage

        # Bài đã quá giờ hẹn: hỏi Facebook xem đã lên chưa để danh sách đúng trạng thái.
        if fanpage.is_configured():
            fanpage.sync_due()
        extra_context = extra_context or {}
        extra_context['fanpage_configured'] = fanpage.is_configured()
        return super().changelist_view(request, extra_context=extra_context)

    def _run(self, request, queryset, func, done_label, statuses):
        from . import fanpage

        ok, errors = 0, []
        for post in queryset.order_by('created_at'):
            if post.status not in statuses:
                continue
            try:
                result = func(post)
            except fanpage.FanpageError as exc:
                errors.append(f'#{post.pk}: {exc}')
                continue
            if result is not False:
                ok += 1
        if ok:
            self.message_user(request, f'{done_label}: {ok} bài.')
        for error in errors:
            self.message_user(request, error, level=messages.ERROR)
        if not ok and not errors:
            self.message_user(request, 'Không có bài nào ở trạng thái phù hợp.', level=messages.WARNING)

    @admin.action(description='Duyệt & hẹn giờ đăng lên Fanpage')
    def approve_and_schedule(self, request, queryset):
        from . import fanpage

        self._run(request, queryset, lambda post: fanpage.schedule(post, user=request.user),
                  'Đã hẹn giờ trên Facebook', ('draft', 'failed'))

    @admin.action(description='Huỷ lịch (rút bài về nháp)')
    def cancel_schedule(self, request, queryset):
        from . import fanpage

        self._run(request, queryset, fanpage.cancel, 'Đã huỷ lịch', ('scheduled',))

    @admin.action(description='Bỏ nháp (không đăng)')
    def reject_drafts(self, request, queryset):
        count = queryset.filter(status__in=('draft', 'failed')).update(status='rejected')
        self.message_user(request, f'Đã bỏ {count} nháp.')

    @admin.action(description='Đồng bộ trạng thái với Facebook')
    def sync_status(self, request, queryset):
        from . import fanpage

        self._run(request, queryset, fanpage.sync, 'Đã đăng', ('scheduled',))


@admin.register(MessageDraft)
class MessageDraftAdmin(admin.ModelAdmin):
    """
    Chủ yếu để soi khi có sự cố: nháp nào chưa gửi, ai duyệt, AI soạn gì.

    Duyệt và gửi thì làm ở ``/duyet-tin/`` — sửa ``status`` tay ở đây chỉ đổi
    bản ghi chứ không gửi gì cho khách.
    """
    list_display = ('created_at', 'session_id', 'status', 'short_original', 'was_edited', 'reviewed_by')
    list_filter = ('status', 'channel', 'company', 'created_at')
    search_fields = ('session_id', 'source_text', 'original_text', 'edited_text')
    readonly_fields = (
        'id', 'session_id', 'channel', 'company', 'source_message', 'source_text',
        'original_text', 'ai_meta', 'sent_message', 'created_at', 'updated_at',
    )
    date_hierarchy = 'created_at'
    ordering = ('-created_at',)

    @admin.display(description='Câu AI soạn')
    def short_original(self, obj):
        text = obj.original_text or ''
        return text[:80] + ('…' if len(text) > 80 else '')

    @admin.display(description='Đã sửa', boolean=True)
    def was_edited(self, obj):
        return obj.was_edited
