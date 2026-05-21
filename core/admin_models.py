"""
Admin Console Models
Quản lý công ty, phân quyền, và audit logs
"""
import uuid
from django.db import models
from django.utils import timezone
from django.contrib.auth.models import User
from django.core.exceptions import ValidationError


class Company(models.Model):
    """
    Tài khoản công ty
    Mỗi công ty có thể có nhiều kênh kết nối và nhiều nhân viên
    """
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    
    # Thông tin công ty
    name = models.CharField(max_length=255, help_text='Tên công ty')
    code = models.CharField(max_length=100, unique=True, db_index=True,
                            help_text='Mã công ty (unique identifier)')
    slug = models.SlugField(max_length=100, unique=True, db_index=True, blank=True,
                            help_text='URL slug cho công ty (ví dụ: mobilecity)')
    description = models.TextField(blank=True, help_text='Mô tả công ty')
    
    # Thông tin liên hệ
    contact_email = models.EmailField(blank=True, help_text='Email liên hệ')
    contact_phone = models.CharField(max_length=50, blank=True, help_text='Số điện thoại')
    address = models.TextField(blank=True, help_text='Địa chỉ')
    
    # Trạng thái
    is_active = models.BooleanField(default=True, help_text='Công ty có đang hoạt động không')
    
    # Metadata
    metadata = models.JSONField(default=dict, blank=True,
                                help_text='Thông tin bổ sung')
    
    # Timestamps
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    created_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        related_name='created_companies',
        help_text='Người tạo công ty'
    )
    
    class Meta:
        ordering = ['-created_at']
        verbose_name = 'Công ty'
        verbose_name_plural = 'Các công ty'
        indexes = [
            models.Index(fields=['code']),
            models.Index(fields=['slug']),
            models.Index(fields=['is_active']),
        ]
    
    def __str__(self):
        return f"{self.name} ({self.code})"
    
    def save(self, *args, **kwargs):
        """Tự động tạo slug từ tên nếu chưa có"""
        if not self.slug:
            from django.utils.text import slugify
            base_slug = slugify(self.name)
            slug = base_slug
            counter = 1
            # Đảm bảo slug là unique
            while Company.objects.filter(slug=slug).exclude(pk=self.pk).exists():
                slug = f"{base_slug}-{counter}"
                counter += 1
            self.slug = slug
        super().save(*args, **kwargs)
    
    def get_connection_stats(self):
        """Lấy thống kê kết nối kênh"""
        from core.zalo_models import ZaloOfficialAccount
        from core.facebook_models import FacebookPage
        
        stats = {
            'zalo': {
                'total': ZaloOfficialAccount.objects.filter(company=self).count(),
                'active': ZaloOfficialAccount.objects.filter(company=self, is_active=True).count(),
                'expired': ZaloOfficialAccount.objects.filter(company=self, status='expired').count(),
            },
            'facebook': {
                'total': FacebookPage.objects.filter(company=self).count(),
                'active': FacebookPage.objects.filter(company=self, is_active=True).count(),
                'expired': FacebookPage.objects.filter(company=self, status='expired').count(),
            },
        }
        return stats


class UserRole(models.Model):
    """
    Phân quyền nhân viên trong công ty
    """
    ROLE_CHOICES = [
        ('admin', 'Admin - Toàn quyền trong công ty'),
        ('manager', 'Manager - Quản lý kênh & nhân viên'),
        ('agent', 'Agent - Thao tác với kênh được phép'),
        ('viewer', 'Viewer - Chỉ xem'),
    ]
    
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    
    # User và Company
    user = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        related_name='user_roles',
        help_text='Nhân viên'
    )
    company = models.ForeignKey(
        Company,
        on_delete=models.CASCADE,
        related_name='user_roles',
        help_text='Công ty'
    )
    
    # Role chính
    role = models.CharField(
        max_length=20,
        choices=ROLE_CHOICES,
        default='viewer',
        help_text='Vai trò chính'
    )
    
    # Trạng thái
    is_active = models.BooleanField(default=True, help_text='Quyền có đang hoạt động không')
    
    # Timestamps
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    created_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        related_name='created_user_roles',
        help_text='Người tạo quyền'
    )
    
    class Meta:
        unique_together = [['user', 'company']]
        ordering = ['-created_at']
        verbose_name = 'Phân quyền nhân viên'
        verbose_name_plural = 'Phân quyền nhân viên'
        indexes = [
            models.Index(fields=['user', 'company']),
            models.Index(fields=['company', 'role']),
        ]
    
    def __str__(self):
        return f"{self.user.username} - {self.company.name} ({self.get_role_display()})"
    
    def has_permission(self, action, channel=None):
        """
        Kiểm tra quyền thực hiện action trên channel
        
        Args:
            action: 'view', 'send', 'manage', 'delete'
            channel: 'zalo', 'facebook', 'web', hoặc None (tất cả)
        """
        # Admin có toàn quyền
        if self.role == 'admin':
            return True
        
        # Manager có quyền quản lý
        if self.role == 'manager':
            if action in ['view', 'send', 'manage']:
                return True
        
        # Agent chỉ có quyền gửi tin nhắn trên kênh được phép
        if self.role == 'agent':
            if action == 'view':
                return True
            if action == 'send':
                # Kiểm tra xem có permission chi tiết không
                if channel:
                    return self.channel_permissions.filter(
                        channel=channel,
                        can_send=True
                    ).exists()
                return False
        
        # Viewer chỉ xem
        if self.role == 'viewer':
            return action == 'view'
        
        return False


class ChannelPermission(models.Model):
    """
    Quyền chi tiết theo kênh cho Agent
    Agent có thể có quyền khác nhau trên từng kênh
    """
    CHANNEL_CHOICES = [
        ('zalo', 'Zalo OA'),
        ('facebook', 'Facebook Page'),
        ('web', 'Website'),
    ]
    
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    
    # Liên kết với UserRole
    user_role = models.ForeignKey(
        UserRole,
        on_delete=models.CASCADE,
        related_name='channel_permissions',
        help_text='Phân quyền nhân viên'
    )
    
    # Kênh
    channel = models.CharField(
        max_length=20,
        choices=CHANNEL_CHOICES,
        help_text='Kênh'
    )
    
    # Quyền chi tiết
    can_view = models.BooleanField(default=True, help_text='Có thể xem')
    can_send = models.BooleanField(default=False, help_text='Có thể gửi tin nhắn')
    can_manage = models.BooleanField(default=False, help_text='Có thể quản lý kết nối')
    
    # Timestamps
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    
    class Meta:
        unique_together = [['user_role', 'channel']]
        ordering = ['channel']
        verbose_name = 'Quyền theo kênh'
        verbose_name_plural = 'Quyền theo kênh'
        indexes = [
            models.Index(fields=['user_role', 'channel']),
        ]
    
    def __str__(self):
        return f"{self.user_role.user.username} - {self.get_channel_display()} ({self.user_role.company.name})"


class AuditLog(models.Model):
    """
    Log hành động của người dùng
    """
    ACTION_CHOICES = [
        ('company_create', 'Tạo công ty'),
        ('company_update', 'Cập nhật công ty'),
        ('company_delete', 'Xóa công ty'),
        ('connection_create', 'Tạo kết nối kênh'),
        ('connection_update', 'Cập nhật kết nối kênh'),
        ('connection_delete', 'Xóa kết nối kênh'),
        ('connection_refresh', 'Refresh token'),
        ('user_create', 'Tạo nhân viên'),
        ('user_update', 'Cập nhật nhân viên'),
        ('user_delete', 'Xóa nhân viên'),
        ('role_assign', 'Gán quyền'),
        ('role_update', 'Cập nhật quyền'),
        ('role_revoke', 'Thu hồi quyền'),
        ('permission_update', 'Cập nhật quyền chi tiết'),
        ('login', 'Đăng nhập'),
        ('logout', 'Đăng xuất'),
        ('token_refresh', 'Refresh token'),
    ]
    
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    
    # Người thực hiện
    user = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        related_name='audit_logs',
        help_text='Người thực hiện hành động'
    )
    
    # Công ty (nếu có)
    company = models.ForeignKey(
        Company,
        on_delete=models.SET_NULL,
        null=True,
        related_name='audit_logs',
        help_text='Công ty liên quan'
    )
    
    # Hành động
    action = models.CharField(
        max_length=50,
        choices=ACTION_CHOICES,
        help_text='Loại hành động'
    )
    
    # Chi tiết
    description = models.TextField(help_text='Mô tả hành động')
    metadata = models.JSONField(default=dict, blank=True,
                                help_text='Thông tin bổ sung (IP, user agent, etc.)')
    
    # Đối tượng bị ảnh hưởng
    target_type = models.CharField(max_length=100, blank=True,
                                   help_text='Loại đối tượng (Company, User, Connection, etc.)')
    target_id = models.CharField(max_length=255, blank=True,
                                 help_text='ID đối tượng')
    
    # Timestamp
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    
    class Meta:
        ordering = ['-created_at']
        verbose_name = 'Audit Log'
        verbose_name_plural = 'Audit Logs'
        indexes = [
            models.Index(fields=['-created_at']),
            models.Index(fields=['user', '-created_at']),
            models.Index(fields=['company', '-created_at']),
            models.Index(fields=['action', '-created_at']),
        ]
    
    def __str__(self):
        return f"{self.get_action_display()} - {self.user.username if self.user else 'System'} ({self.created_at})"


# Utility functions
def log_action(user, action, description, company=None, target_type=None, target_id=None, **metadata):
    """
    Helper function để tạo audit log
    
    Args:
        user: User thực hiện hành động
        action: Loại hành động (từ ACTION_CHOICES)
        description: Mô tả hành động
        company: Company liên quan (optional)
        target_type: Loại đối tượng bị ảnh hưởng (optional)
        target_id: ID đối tượng (optional)
        **metadata: Thông tin bổ sung
    """
    AuditLog.objects.create(
        user=user,
        company=company,
        action=action,
        description=description,
        target_type=target_type,
        target_id=str(target_id) if target_id else '',
        metadata=metadata
    )


def get_user_company(user):
    """Trả về company mà user đang hoạt động, nếu có"""
    if not user or not getattr(user, 'is_authenticated', False):
        return None

    user_role = (
        UserRole.objects.filter(user=user, is_active=True)
        .select_related('company')
        .first()
    )
    if user_role:
        return user_role.company
    return None


def get_or_create_default_company():
    """
    Lấy hoặc tạo công ty mặc định (Mobile City)
    Dùng để gán mặc định cho Facebook/Zalo connections
    
    Returns:
        Company: Company mặc định Mobile City
    """
    try:
        # Tìm company với slug 'mobilecity'
        company = Company.objects.filter(slug='mobilecity').first()
        
        if not company:
            # Tạo mới nếu chưa có
            company = Company.objects.create(
                name='Mobile City',
                code='MOBILECITY',
                slug='mobilecity',
                description='Công ty mặc định cho tất cả kết nối',
                is_active=True,
                metadata={
                    'is_default': True,
                    'created_by': 'system'
                }
            )
            import logging
            logger = logging.getLogger(__name__)
            logger.info(f'✅ Created default company: {company.name} (ID: {company.id})')
        
        return company
    except Exception as e:
        import logging
        logger = logging.getLogger(__name__)
        logger.error(f'❌ Error getting/creating default company: {str(e)}')
        return None

