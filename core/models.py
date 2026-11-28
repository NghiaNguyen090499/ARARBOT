"""
Models for chatdash core app
"""
import uuid
from django.conf import settings
from django.db import models
from django.utils import timezone

# Import admin models để Django nhận diện
from .admin_models import Company, UserRole, ChannelPermission, ExternalIntegration, AuditLog

# Import product models để Django nhận diện
from .product_models import (
    TimeStampedModel as ProductTimeStampedModel,
    Product, 
    ProductConfig, 
    ProductSpec,
    CustomerProductInterest
)

# Import sales models để Django nhận diện
from .sales_models import (
    SalesCustomer,
    SalesCustomerDailyActivity,
    SalesLead,
    SalesActivity,
    PriceQuote,
    SalesProductInterest,
)


class Conversation(models.Model):
    """
    Represents a conversation session with a user from a specific channel
    """
    MODE_CHOICES = [
        ('bot', 'Bot'),
        ('human', 'Human'),
    ]
    
    CHANNEL_CHOICES = [
        ('facebook', 'Facebook'),
        ('zalo', 'Zalo'),
        ('web', 'Web'),
    ]
    
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    company = models.ForeignKey(
        Company,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name='conversations',
        help_text='Công ty sở hữu hội thoại. Dùng để tách dữ liệu giữa các tenant.',
    )
    session_id = models.CharField(max_length=255, unique=True, db_index=True,
                                    help_text='Format: channel:user_id')
    channel = models.CharField(max_length=50, choices=CHANNEL_CHOICES)
    user_id = models.CharField(max_length=255, help_text='Platform-specific user ID')
    mode = models.CharField(max_length=10, choices=MODE_CHOICES, default='bot')
    assignee = models.CharField(max_length=255, null=True, blank=True,
                                 help_text='Agent who took over')
    last_message_at = models.DateTimeField(default=timezone.now)
    last_seen_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text='Last time an agent viewed this conversation'
    )
    last_agent_reply_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text='Last time an agent replied to this conversation'
    )
    first_escalated_to_human_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text='First time this conversation was escalated to a human agent'
    )
    escalation_reason = models.CharField(
        max_length=255,
        blank=True,
        help_text='Reason recorded for the first human escalation'
    )
    escalation_source = models.CharField(
        max_length=100,
        blank=True,
        help_text='Source that triggered the first human escalation'
    )
    created_at = models.DateTimeField(auto_now_add=True)
    closed_at = models.DateTimeField(null=True, blank=True)
    tags = models.JSONField(default=list, blank=True,
                            help_text='Optional tags for categorization')
    metadata = models.JSONField(default=dict, blank=True,
                                help_text='Additional metadata (customer name, phone, etc.)')
    
    class Meta:
        ordering = ['-last_message_at']
        indexes = [
            models.Index(fields=['-last_message_at']),
            models.Index(fields=['channel', 'user_id']),
            models.Index(fields=['company', '-last_message_at']),
        ]
    
    def __str__(self):
        return f"{self.session_id} ({self.get_mode_display()})"
    
    def is_active(self):
        """Check if conversation is still active (not closed)"""
        return self.closed_at is None

    @property
    def escalated_to_human_at(self):
        """Backward-compatible alias used by KPI exports."""
        return self.first_escalated_to_human_at


class Message(models.Model):
    """Cu
    Represents a single message in a conversation
    """
    DIRECTION_CHOICES = [
        ('in', 'Incoming'),      # From user
        ('out', 'Outgoing'),     # From bot to user
        ('agent', 'Agent'),      # From human agent
    ]
    
    TYPE_CHOICES = [
        ('text', 'Text'),
        ('image', 'Image'),
        ('file', 'File'),
        ('postback', 'Postback'),
    ]
    
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    company = models.ForeignKey(
        Company,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name='messages',
        help_text='Công ty sở hữu tin nhắn. Denormalize từ Conversation để lọc rẻ.',
    )
    session_id = models.CharField(max_length=255, db_index=True,
                                   help_text='FK to Conversation via session_id')
    direction = models.CharField(max_length=10, choices=DIRECTION_CHOICES)
    type = models.CharField(max_length=20, choices=TYPE_CHOICES, default='text')
    text = models.TextField(null=True, blank=True)
    attachments = models.JSONField(default=list, blank=True,
                                    help_text='List of attachment URLs or metadata')
    raw = models.JSONField(default=dict, blank=True,
                           help_text='Raw payload from channel')
    ts = models.DateTimeField(default=timezone.now, db_index=True,
                              help_text='Message timestamp')
    created_at = models.DateTimeField(auto_now_add=True)
    
    class Meta:
        ordering = ['ts']
        indexes = [
            models.Index(fields=['session_id', 'ts']),
            models.Index(fields=['-ts']),
            models.Index(fields=['company', '-ts']),
        ]

    def save(self, *args, **kwargs):
        """
        Lưới an toàn: tự lấy company từ Conversation cùng session_id nếu nơi tạo
        tin nhắn chưa gán. Nhờ vậy mọi điểm tạo Message (webhook, widget, API,
        management command) đều được scope đúng mà không phải sửa từng chỗ.
        """
        if self.company_id is None and self.session_id:
            self.company_id = (
                Conversation.objects.filter(session_id=self.session_id)
                .values_list('company_id', flat=True)
                .first()
            )
            update_fields = kwargs.get('update_fields')
            if self.company_id is not None and update_fields is not None:
                kwargs['update_fields'] = set(update_fields) | {'company'}
        super().save(*args, **kwargs)

    def __str__(self):
        preview = self.text[:50] if self.text else f'[{self.type}]'
        return f"{self.get_direction_display()}: {preview}"


class Customer(models.Model):
    """
    Normalized customer profile linked to a conversation.
    Liên kết với sản phẩm thông qua CustomerProductInterest để tracking nhu cầu
    """
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    company = models.ForeignKey(
        Company,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name='customers',
        help_text='Công ty sở hữu khách hàng. Denormalize từ Conversation để lọc rẻ.',
    )
    conversation = models.OneToOneField(
        Conversation,
        on_delete=models.CASCADE,
        related_name='customer_profile'
    )
    name = models.CharField(max_length=255, blank=True)
    phone = models.CharField(max_length=50, blank=True, db_index=True)
    address = models.TextField(blank=True)
    store = models.CharField(max_length=255, blank=True)
    preferred_store = models.CharField(max_length=255, blank=True)
    needs_latest = models.TextField(blank=True)
    needs_list = models.JSONField(default=list, blank=True)
    products_latest = models.TextField(blank=True)
    products_list = models.JSONField(default=list, blank=True)
    intent_event = models.JSONField(default=dict, blank=True)
    chat_id = models.CharField(max_length=255, blank=True, db_index=True)
    source = models.CharField(max_length=50, blank=True)
    phone_collected_at = models.DateTimeField(null=True, blank=True)
    need_collected_at = models.DateTimeField(null=True, blank=True)
    address_collected_at = models.DateTimeField(null=True, blank=True)
    full_db_at = models.DateTimeField(null=True, blank=True)
    sales_qualified_at = models.DateTimeField(null=True, blank=True)

    # Chủ đề của needs_latest, do LLM xếp vào bộ chủ đề của công ty
    # (core/need_topics.py). Lưu lại thay vì phân loại mỗi lần mở trang: trang
    # Khách hàng đếm và lọc theo chủ đề bằng SQL, và số liệu không tự đổi giữa
    # hai lần mở báo cáo.
    need_topic = models.CharField(max_length=50, blank=True, db_index=True)
    body_region = models.CharField(max_length=50, blank=True)
    need_topic_source = models.CharField(
        max_length=10, blank=True,
        help_text="'llm' hoặc 'rules' (dự phòng khi gọi mô hình lỗi — sẽ được phân loại lại)",
    )
    need_topic_hash = models.CharField(
        max_length=16, blank=True,
        help_text='Băm của needs_latest + bộ chủ đề lúc phân loại; lệch nghĩa là phải phân loại lại',
    )
    need_topic_at = models.DateTimeField(null=True, blank=True)

    # Tóm tắt lịch sử khách (core/customer_summary.py): bản hiện hành, viết
    # cuốn chiếu — mỗi lượt mô hình nhận bản cũ + tin nhắn mới kể từ
    # history_summary_until, nên hội thoại dài vài tháng không mất phần đầu.
    # Các bản cũ nằm ở CustomerSummarySnapshot.
    history_summary = models.JSONField(default=dict, blank=True)
    history_summary_at = models.DateTimeField(null=True, blank=True)
    history_summary_until = models.DateTimeField(
        null=True, blank=True,
        help_text='Mốc tin nhắn cuối cùng đã được đưa vào bản tóm tắt',
    )
    history_summary_messages = models.PositiveIntegerField(default=0)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    
    # ManyToMany relationship với Product thông qua CustomerProductInterest
    # Cho phép tracking sản phẩm khách hàng quan tâm với thông tin bổ sung
    products_interested = models.ManyToManyField(
        'Product',
        through='CustomerProductInterest',
        related_name='interested_customers',
        blank=True,
        help_text='Các sản phẩm khách hàng quan tâm'
    )

    class Meta:
        ordering = ['-updated_at']
        verbose_name = 'Khách hàng'
        verbose_name_plural = 'Khách hàng'
        indexes = [
            models.Index(fields=['company', '-updated_at']),
            models.Index(fields=['company', 'need_topic'], name='core_cust_company_topic_idx'),
        ]

    def save(self, *args, **kwargs):
        """Lưới an toàn: lấy company từ Conversation liên kết nếu chưa được gán."""
        if self.company_id is None and self.conversation_id:
            self.company_id = (
                Conversation.objects.filter(pk=self.conversation_id)
                .values_list('company_id', flat=True)
                .first()
            )
            update_fields = kwargs.get('update_fields')
            if self.company_id is not None and update_fields is not None:
                kwargs['update_fields'] = set(update_fields) | {'company'}
        super().save(*args, **kwargs)

    def __str__(self):
        identifier = self.phone or self.name or self.chat_id or str(self.id)
        return f"Customer {identifier}"

    def to_api_dict(self, include_interests: bool = True) -> dict:
        from .utils import to_iso

        interests = []
        if include_interests:
            interests = [
                {
                    'product_id': str(interest.product_id),
                    'product_name': interest.product.base_name if interest.product else '',
                    'interest_level': interest.interest_level,
                    'interest_level_display': interest.get_interest_level_display(),
                    'config': interest.config_interested.ten_san_pham if interest.config_interested else '',
                    'mentioned_at': to_iso(interest.mentioned_at),
                }
                for interest in self.product_interests.all()
            ]

        return {
            'id': str(self.id),
            'name': self.name,
            'phone': self.phone,
            'needs_latest': self.needs_latest,
            'needs_list': self.needs_list or [],
            'products_latest': self.products_latest,
            'products_list': self.products_list or [],
            'products_interested': interests,
            'updated_at': to_iso(self.updated_at),
        }
    
    def get_interested_products(self):
        """Lấy danh sách sản phẩm quan tâm với thông tin chi tiết"""
        return self.product_interests.select_related('product', 'config_interested').all()
    
    def add_product_interest(self, product, interest_level='browsing', config=None, notes=''):
        """
        Thêm sản phẩm vào danh sách quan tâm của khách hàng
        
        Args:
            product: Product instance
            interest_level: Mức độ quan tâm (browsing, interested, considering, intent_to_buy, purchased)
            config: ProductConfig instance (optional)
            notes: Ghi chú bổ sung
        
        Returns:
            CustomerProductInterest instance
        """
        from .product_models import CustomerProductInterest
        
        interest, created = CustomerProductInterest.objects.update_or_create(
            customer=self,
            product=product,
            defaults={
                'interest_level': interest_level,
                'config_interested': config,
                'notes': notes,
            }
        )
        return interest
    
    def sync_products_list(self, force_update: bool = False) -> int:
        """
        Đồng bộ products_list sang CustomerProductInterest
        
        Tự động match tên sản phẩm trong products_list với Product trong database
        và tạo CustomerProductInterest records tương ứng.
        
        Args:
            force_update: True để xóa interests cũ và tạo mới
            
        Returns:
            Số lượng interests được tạo
        """
        from .product_sync_service import sync_customer_products
        return sync_customer_products(self, force_update=force_update)



class CustomerSummarySnapshot(models.Model):
    """
    Một phiên bản tóm tắt lịch sử khách, để truy được bản nào dựa trên đoạn
    chat nào. Bản hiện hành nằm ngay trên Customer cho trang đọc nhanh.
    """
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    customer = models.ForeignKey(
        Customer, on_delete=models.CASCADE, related_name='summary_snapshots',
    )
    data = models.JSONField(default=dict)
    until = models.DateTimeField(null=True, blank=True,
                                 help_text='Tin nhắn cuối cùng có trong bản này')
    messages_added = models.PositiveIntegerField(default=0)
    model = models.CharField(max_length=120, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']
        indexes = [models.Index(fields=['customer', '-created_at'], name='core_custsum_cust_created_idx')]

    def __str__(self):
        return f'Tóm tắt {self.customer_id} @ {self.created_at:%Y-%m-%d %H:%M}'


class ApiToken(models.Model):
    """
    API tokens for webhook authentication
    """
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    name = models.CharField(max_length=255, help_text='Token name/description')
    company = models.ForeignKey(
        Company,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name='api_tokens',
        help_text='Công ty sở hữu token. Bắt buộc với API runtime theo tenant.',
    )
    token = models.CharField(max_length=255, unique=True, db_index=True)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    last_used_at = models.DateTimeField(null=True, blank=True)
    
    class Meta:
        ordering = ['-created_at']
    
    def __str__(self):
        return f"{self.name} ({'Active' if self.is_active else 'Inactive'})"
    
    def mark_used(self):
        """Update last_used_at timestamp"""
        now = timezone.now()
        try:
            update_interval = max(int(getattr(settings, 'API_TOKEN_LAST_USED_UPDATE_INTERVAL', 60)), 0)
        except (TypeError, ValueError):
            update_interval = 60

        if self.last_used_at and update_interval:
            elapsed = (now - self.last_used_at).total_seconds()
            if elapsed < update_interval:
                return False

        filters = models.Q()
        if update_interval:
            filters = models.Q(last_used_at__isnull=True)
            filters |= models.Q(last_used_at__lte=now - timezone.timedelta(seconds=update_interval))

        updated = type(self).objects.filter(pk=self.pk).filter(filters).update(last_used_at=now)
        if updated:
            self.last_used_at = now
            return True

        latest_used = type(self).objects.filter(pk=self.pk).values_list('last_used_at', flat=True).first()
        if latest_used:
            self.last_used_at = latest_used
        return False

    @classmethod
    def get_active_token_value(cls):
        """Return the newest active token value for authenticated UI requests."""
        active_token = cls.objects.filter(is_active=True).only('token').first()
        return active_token.token if active_token else ''


class Label(models.Model):
    """
    Model để lưu các label và từ khóa để phân loại nhu cầu khách hàng
    """
    company = models.ForeignKey(
        Company,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name='labels',
        help_text='Công ty sở hữu nhãn. Mỗi công ty có bộ nhãn riêng.',
    )
    name = models.CharField(max_length=100, help_text='Tên label (ví dụ: mua hàng, sửa chữa)')
    keywords = models.JSONField(
        default=list,
        help_text='Danh sách từ khóa để nhận diện label này (ví dụ: ["mua", "muốn mua", "cần mua"])'
    )
    description = models.TextField(blank=True, help_text='Mô tả về label này')
    is_active = models.BooleanField(default=True, help_text='Label có đang được sử dụng không')
    priority = models.IntegerField(
        default=0,
        help_text='Độ ưu tiên khi kiểm tra (số càng lớn càng ưu tiên)'
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    
    class Meta:
        ordering = ['-priority', 'name']
        verbose_name = 'Label'
        verbose_name_plural = 'Labels'
        # Tên nhãn chỉ cần duy nhất trong phạm vi một công ty — hai công ty đều
        # được có nhãn "mua hàng" riêng.
        constraints = [
            models.UniqueConstraint(fields=['company', 'name'], name='unique_company_label_name'),
        ]

    def __str__(self):
        return f"{self.name} ({len(self.keywords)} từ khóa)"
    
    def get_keywords_lower(self):
        """Trả về danh sách từ khóa đã chuyển về chữ thường"""
        return [kw.lower() for kw in self.keywords if kw]


class BotConfig(models.Model):
    """
    Model để lưu cấu hình bot prompt và settings
    """
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    company = models.ForeignKey(
        Company,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name='bot_configs',
        help_text='Công ty sở hữu cấu hình bot. Giữ lại trong giai đoạn chuyển đổi; owner mới là khoá.',
    )
    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name='bot_configs',
        help_text='Tài khoản sở hữu cấu hình. Danh tính đăng nhập là email.',
    )
    facebook_page = models.ForeignKey(
        'core.FacebookPage',
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name='bot_configs',
        help_text='Page áp dụng riêng. Bỏ trống = cấu hình mặc định của tài khoản.',
    )
    name = models.CharField(max_length=255, default='Default Bot', help_text='Tên bot')
    prompt = models.TextField(blank=True, help_text='Prompt/instructions cho bot')
    channel = models.CharField(max_length=50, choices=Conversation.CHANNEL_CHOICES,
                               default='web', help_text='Kênh áp dụng (web = tất cả)')
    is_active = models.BooleanField(default=True, help_text='Cấu hình có đang được sử dụng không')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-updated_at']
        verbose_name = 'Bot Configuration'
        verbose_name_plural = 'Bot Configurations'
        # Tên bot chỉ cần unique trong phạm vi một tài khoản và một Page — hai
        # tài khoản đều được có "Default Bot" riêng, và cùng một tài khoản được
        # có "Default Bot" khác nhau cho từng Page.
        unique_together = [['owner', 'facebook_page', 'name', 'channel']]
    
    def __str__(self):
        return f"{self.name} ({self.get_channel_display()})"


class BotDocument(models.Model):
    """
    Model để lưu documents/files được upload cho bot
    """
    TYPE_CHOICES = [
        ('image', 'Hình ảnh'),
        ('file', 'Tệp tải lên'),
        ('google_sheet', 'Google Sheet'),
        ('google_doc', 'Google Doc'),
        # Ghi chú gõ tay: nội dung nằm thẳng trong extracted_text, không qua
        # bước trích xuất — dùng cho chính sách/bảng giá ngắn.
        ('text', 'Ghi chú nhập tay'),
    ]
    
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    company = models.ForeignKey(
        Company,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name='bot_documents',
        help_text='Công ty sở hữu tài liệu. Denormalize từ BotConfig để lọc rẻ.',
    )
    bot_config = models.ForeignKey(BotConfig, on_delete=models.CASCADE, related_name='documents',
                                   null=True, blank=True, help_text='Bot config liên quan (null = global)')
    name = models.CharField(max_length=255, help_text='Tên document')
    file = models.FileField(upload_to='bot_documents/%Y/%m/', null=True, blank=True,
                           help_text='File đã upload')
    file_link = models.URLField(max_length=500, blank=True, 
                                help_text='Link đến Google Sheet/Doc hoặc external file')
    type = models.CharField(max_length=20, choices=TYPE_CHOICES, default='file')
    description = models.TextField(blank=True, help_text='Mô tả về document')
    extracted_text = models.TextField(blank=True, help_text='Nội dung text đã trích xuất để bot sử dụng')
    processing_status = models.CharField(
        max_length=20,
        choices=[('pending', 'Pending'), ('ready', 'Ready'), ('failed', 'Failed')],
        default='pending',
    )
    processing_error = models.TextField(blank=True)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    
    class Meta:
        ordering = ['-created_at']
        verbose_name = 'Bot Document'
        verbose_name_plural = 'Bot Documents'
    
    def __str__(self):
        return f"{self.name} ({self.get_type_display()})"
    
    def get_file_url(self):
        """Trả về URL của file (local hoặc external)"""
        if self.file:
            return self.file.url
        return self.file_link


class FlowiseLog(models.Model):
    """
    Lưu trữ log thực thi từ Flowise API
    Cho phép debug và theo dõi luồng xử lý chatbot
    """
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    company = models.ForeignKey(
        Company,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name='flowise_logs',
        help_text='Công ty sở hữu log. Suy từ hội thoại cùng session_id lúc ghi.',
    )

    # Liên kết với conversation
    session_id = models.CharField(max_length=255, db_index=True,
                                   help_text='Session ID (format: zalo:user_id)')
    zalo_user_id = models.CharField(max_length=255, db_index=True, blank=True,
                                     help_text='Zalo User ID để dễ tìm kiếm')
    channel = models.CharField(max_length=50, default='zalo',
                               help_text='Kênh: zalo, facebook, web')
    chatflow_id = models.CharField(max_length=255, blank=True, db_index=True)
    provider = models.CharField(max_length=100, blank=True)
    model_name = models.CharField(max_length=255, blank=True)
    
    # Input/Output
    question = models.TextField(help_text='Câu hỏi gửi đến Flowise')
    response_text = models.TextField(blank=True, help_text='Phản hồi từ Flowise')
    
    # Flowise Execution Data
    response_status = models.IntegerField(default=200,
                                          help_text='HTTP status code từ Flowise')
    response_keys = models.JSONField(default=list, blank=True,
                                     help_text='Các keys trong response')
    source_documents = models.JSONField(default=list, blank=True,
                                        help_text='Tài liệu nguồn từ RAG')
    sql_query = models.TextField(blank=True,
                                 help_text='SQL query nếu có sử dụng SQL Database')
    sql_result = models.JSONField(default=list, blank=True,
                                  help_text='Kết quả SQL query')
    agent_flow_data = models.JSONField(default=list, blank=True,
                                       help_text='Chi tiết luồng xử lý Agent')
    agent_reasoning = models.JSONField(default=list, blank=True,
                                       help_text='Agent reasoning steps')
    chat_history_count = models.IntegerField(default=0,
                                             help_text='Số tin nhắn trong context')
    token_usage = models.JSONField(default=dict, blank=True,
                                   help_text='Token usage metadata')
    estimated_cost_vnd = models.DecimalField(
        max_digits=15,
        decimal_places=4,
        default=0,
        help_text='Estimated AI API cost for this Flowise call in VND'
    )
    
    # Full response for debugging
    full_response = models.JSONField(default=dict, blank=True,
                                     help_text='Full response từ Flowise (để debug)')
    
    # Error handling
    is_error = models.BooleanField(default=False,
                                   help_text='Có lỗi trong quá trình xử lý')
    error_message = models.TextField(blank=True,
                                     help_text='Thông báo lỗi nếu có')
    
    # Analysis & flags
    issue_flags = models.JSONField(default=list, blank=True,
                                   help_text='Danh sách cờ cảnh báo (missing_tool_call, suggest_incomplete, policy_violation, ...)')
    analysis_summary = models.TextField(blank=True,
                                        help_text='Tóm tắt ngắn để dễ theo dõi')
    
    # Timing
    response_time_ms = models.IntegerField(default=0,
                                           help_text='Thời gian phản hồi (ms)')
    
    # Timestamps
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    
    class Meta:
        ordering = ['-created_at']
        verbose_name = 'Flowise Log'
        verbose_name_plural = 'Flowise Logs'
        indexes = [
            models.Index(fields=['session_id', '-created_at']),
            models.Index(fields=['zalo_user_id', '-created_at']),
            models.Index(fields=['-created_at']),
            models.Index(fields=['company', '-created_at']),
        ]
    
    def __str__(self):
        status = "❌" if self.is_error else "✅"
        return f"{status} {self.session_id} - {self.created_at.strftime('%H:%M:%S')}"
    
    def get_question_preview(self, max_length=100):
        """Trả về preview của câu hỏi"""
        if len(self.question) <= max_length:
            return self.question
        return self.question[:max_length] + "..."
    
    def get_response_preview(self, max_length=100):
        """Trả về preview của response"""
        if len(self.response_text) <= max_length:
            return self.response_text
        return self.response_text[:max_length] + "..."


class ConversationKPIEvent(models.Model):
    """
    Append-only KPI event stream for conversation, lead, quality, escalation,
    and sales follow-up analytics.
    """

    ACTOR_CHOICES = [
        ('bot', 'Bot'),
        ('human', 'Human'),
        ('system', 'System'),
        ('flowise', 'Flowise'),
    ]

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    conversation = models.ForeignKey(
        Conversation,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='kpi_events',
    )
    customer = models.ForeignKey(
        Customer,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='kpi_events',
    )
    sales_customer = models.ForeignKey(
        'SalesCustomer',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='kpi_events',
    )
    lead = models.ForeignKey(
        'SalesLead',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='kpi_events',
    )
    session_id = models.CharField(max_length=255, blank=True, db_index=True)
    event_type = models.CharField(max_length=80, db_index=True)
    actor_type = models.CharField(max_length=20, choices=ACTOR_CHOICES, default='system', db_index=True)
    source = models.CharField(max_length=100, blank=True, db_index=True)
    metadata = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(default=timezone.now, db_index=True)

    class Meta:
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['event_type', '-created_at']),
            models.Index(fields=['session_id', 'event_type', '-created_at']),
            models.Index(fields=['conversation', 'event_type', '-created_at']),
            models.Index(fields=['lead', 'event_type', '-created_at']),
        ]

    def __str__(self):
        target = self.session_id or self.conversation_id or self.lead_id or self.id
        return f"{self.event_type} - {target}"


class AIUsageCost(models.Model):
    """
    Normalized AI cost row derived from Flowise usage metadata.
    Keeps cost reporting independent from raw provider response shape.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    flowise_log = models.ForeignKey(
        FlowiseLog,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='usage_costs',
    )
    conversation = models.ForeignKey(
        Conversation,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='ai_usage_costs',
    )
    session_id = models.CharField(max_length=255, blank=True, db_index=True)
    provider = models.CharField(max_length=100, blank=True, db_index=True)
    model_name = models.CharField(max_length=255, blank=True, db_index=True)
    input_tokens = models.IntegerField(default=0)
    output_tokens = models.IntegerField(default=0)
    total_tokens = models.IntegerField(default=0)
    api_cost_vnd = models.DecimalField(max_digits=15, decimal_places=4, default=0)
    infra_cost_vnd = models.DecimalField(max_digits=15, decimal_places=4, default=0)
    total_cost_vnd = models.DecimalField(max_digits=15, decimal_places=4, default=0)
    pricing_snapshot = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(default=timezone.now, db_index=True)

    class Meta:
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['session_id', '-created_at']),
            models.Index(fields=['provider', 'model_name']),
            models.Index(fields=['-created_at']),
        ]

    def __str__(self):
        return f"{self.session_id} - {self.total_cost_vnd} VND"

class FlowiseIntentRecord(models.Model):
    """
    Store Flowise intent callback records and map them to user/bot message pairs
    for manual review of auto-reply quality.
    """
    REVIEW_STATUS_PENDING = 'pending'
    REVIEW_STATUS_APPROVED = 'approved'
    REVIEW_STATUS_NEEDS_HUMAN = 'needs_human'
    REVIEW_STATUS_REJECTED = 'rejected'

    REVIEW_STATUS_CHOICES = [
        (REVIEW_STATUS_PENDING, 'Chờ duyệt'),
        (REVIEW_STATUS_APPROVED, 'Đã duyệt'),
        (REVIEW_STATUS_NEEDS_HUMAN, 'Cần người xử lý'),
        (REVIEW_STATUS_REJECTED, 'Từ chối'),
    ]

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    company = models.ForeignKey(
        Company,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name='flowise_intent_records',
        help_text='Công ty sở hữu bản ghi. Denormalize từ hội thoại để lọc rẻ.',
    )

    conversation = models.ForeignKey(
        Conversation,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='flowise_intent_records'
    )
    session_id = models.CharField(max_length=255, db_index=True)
    chat_id = models.CharField(max_length=255, blank=True, db_index=True)
    channel = models.CharField(max_length=50, default='web', blank=True, db_index=True)

    flowise_intent = models.CharField(max_length=255, blank=True, db_index=True)
    intent = models.CharField(max_length=255, blank=True, db_index=True)
    intent_detail = models.CharField(max_length=255, blank=True, db_index=True)
    intent_detail_user = models.CharField(max_length=255, blank=True, db_index=True)
    intent_detail_bot = models.CharField(max_length=255, blank=True, db_index=True)
    event_type = models.CharField(max_length=255, blank=True, db_index=True)
    event_text = models.TextField(blank=True)
    confidence = models.FloatField(null=True, blank=True)
    entities = models.JSONField(default=dict, blank=True)
    stop_bot = models.BooleanField(null=True, blank=True)

    user_question = models.TextField(blank=True)
    bot_response = models.TextField(blank=True)
    reply_source = models.CharField(max_length=100, blank=True)
    original_mid = models.CharField(max_length=255, blank=True, db_index=True)

    payload = models.JSONField(default=dict, blank=True)

    review_status = models.CharField(
        max_length=20,
        choices=REVIEW_STATUS_CHOICES,
        default=REVIEW_STATUS_PENDING,
        db_index=True
    )
    auto_reply_acceptable = models.BooleanField(null=True, blank=True)
    review_note = models.TextField(blank=True)
    reviewed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='reviewed_flowise_intent_records'
    )
    reviewed_at = models.DateTimeField(null=True, blank=True)

    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-created_at']
        verbose_name = 'Flowise Intent Record'
        verbose_name_plural = 'Flowise Intent Records'
        indexes = [
            models.Index(fields=['session_id', '-created_at']),
            models.Index(fields=['channel', '-created_at']),
            models.Index(fields=['review_status', '-created_at']),
            models.Index(fields=['intent', 'event_type']),
            models.Index(fields=['company', '-created_at']),
        ]

    def __str__(self):
        label = self.event_type or self.intent_detail or self.intent or self.flowise_intent or 'N/A'
        return f"{self.session_id} - {label}"

    def get_question_preview(self, max_length=120):
        question = self.user_question or ''
        if len(question) <= max_length:
            return question
        return question[:max_length] + "..."

    def get_response_preview(self, max_length=120):
        response = self.bot_response or ''
        if len(response) <= max_length:
            return response
        return response[:max_length] + "..."


class CompanyIntent(models.Model):
    """Tenant-scoped intent configuration consumed by the external bot core."""

    STATUS_DRAFT = 'draft'
    STATUS_PUBLISHED = 'published'
    STATUS_ARCHIVED = 'archived'
    STATUS_CHOICES = [
        (STATUS_DRAFT, 'Bản nháp'),
        (STATUS_PUBLISHED, 'Đang áp dụng'),
        (STATUS_ARCHIVED, 'Đã lưu trữ'),
    ]
    ACTION_CHOICES = [
        ('bot_reply', 'Bot trả lời'),
        ('ask_clarification', 'Hỏi thêm thông tin'),
        ('human_handoff', 'Chuyển nhân viên'),
        ('create_lead', 'Tạo cơ hội bán hàng'),
        ('ignore', 'Không phản hồi'),
    ]
    # Nguồn gốc quyết định intent nào được phép dọn tự động khi đổi lĩnh vực:
    # chỉ intent do pack sinh ra mới bị archive, bản người dùng tự viết thì không.
    SOURCE_PACK = 'pack'
    SOURCE_MANUAL = 'manual'
    SOURCE_GENERATED = 'generated'
    SOURCE_CHOICES = [
        (SOURCE_PACK, 'Từ bộ lĩnh vực'),
        (SOURCE_MANUAL, 'Người dùng tự tạo'),
        (SOURCE_GENERATED, 'Máy đề xuất'),
    ]

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    company = models.ForeignKey(
        Company, on_delete=models.CASCADE, related_name='intent_catalog',
        null=True, blank=True,
        help_text='Giữ lại trong giai đoạn chuyển đổi; owner mới là khoá.',
    )
    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='intent_catalog',
        null=True, blank=True,
        help_text='Tài khoản sở hữu intent. Danh tính đăng nhập là email.',
    )
    facebook_page = models.ForeignKey(
        'core.FacebookPage', on_delete=models.CASCADE, related_name='intent_catalog',
        null=True, blank=True,
        help_text='Page áp dụng riêng. Bỏ trống = bộ intent mặc định của tài khoản.',
    )
    key = models.SlugField(max_length=100)
    name = models.CharField(max_length=160)
    description = models.TextField(blank=True)
    domain = models.CharField(max_length=100, blank=True, db_index=True)
    action_type = models.CharField(max_length=32, choices=ACTION_CHOICES, default='ask_clarification')
    action_config = models.JSONField(default=dict, blank=True)
    required_entities = models.JSONField(default=list, blank=True)
    confidence_threshold = models.FloatField(default=0.72)
    priority = models.PositiveIntegerField(default=100)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default=STATUS_DRAFT, db_index=True)
    source = models.CharField(max_length=20, choices=SOURCE_CHOICES, default=SOURCE_MANUAL, db_index=True)
    enabled = models.BooleanField(default=True, db_index=True)
    version = models.PositiveIntegerField(default=1)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='created_company_intents')
    published_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='published_company_intents')
    published_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['priority', 'name']
        constraints = [
            # Postgres coi mỗi NULL là một giá trị khác nhau, nên một ràng buộc
            # gộp cả facebook_page sẽ không chặn được trùng ở bộ mặc định.
            # Tách làm hai: một cho intent gắn Page, một cho bộ mặc định.
            models.UniqueConstraint(
                fields=['owner', 'facebook_page', 'key'],
                name='unique_owner_page_intent_key',
            ),
            models.UniqueConstraint(
                fields=['owner', 'key'],
                condition=models.Q(facebook_page__isnull=True),
                name='unique_owner_default_intent_key',
            ),
        ]
        indexes = [
            models.Index(fields=['owner', 'facebook_page', 'status', 'enabled']),
            models.Index(fields=['company', 'status', 'enabled']),
        ]

    def __str__(self):
        return f'{self.company.name}: {self.name}'


class IntentExample(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    intent = models.ForeignKey(CompanyIntent, on_delete=models.CASCADE, related_name='examples')
    text = models.TextField()
    language = models.CharField(max_length=10, default='vi')
    source = models.CharField(max_length=30, default='manual')
    approved = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['created_at']
        constraints = [models.UniqueConstraint(fields=['intent', 'text'], name='unique_intent_example_text')]


class IntentVersion(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    company = models.ForeignKey(
        Company, on_delete=models.CASCADE, related_name='intent_versions',
        null=True, blank=True,
        help_text='Giữ lại trong giai đoạn chuyển đổi; owner mới là khoá.',
    )
    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='intent_versions',
        null=True, blank=True,
    )
    facebook_page = models.ForeignKey(
        'core.FacebookPage', on_delete=models.CASCADE, related_name='intent_versions',
        null=True, blank=True,
        help_text='Mỗi Page có dòng phiên bản riêng.',
    )
    version = models.PositiveIntegerField()
    snapshot = models.JSONField(default=dict)
    note = models.CharField(max_length=255, blank=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-version']
        constraints = [
            models.UniqueConstraint(
                fields=['owner', 'facebook_page', 'version'],
                name='unique_owner_page_intent_version',
            ),
            models.UniqueConstraint(
                fields=['owner', 'version'],
                condition=models.Q(facebook_page__isnull=True),
                name='unique_owner_default_intent_version',
            ),
        ]


class AutomationRule(models.Model):
    """
    Luật tự động hoá: *khi* có sự kiện nào đó, *nếu* thoả điều kiện thì *làm* gì.

    Điều kiện và hành động lưu dạng JSON thay vì bảng riêng vì bộ trường thay
    đổi theo từng loại action; engine ở ``core/automation.py`` là nơi duy nhất
    hiểu cấu trúc này, còn UI chỉ dựng form theo mô tả trong ``ACTION_SPECS``.
    """

    TRIGGER_MESSAGE_IN = 'message_in'
    TRIGGER_INTENT_MATCHED = 'intent_matched'
    TRIGGER_BOT_UNSURE = 'bot_unsure'
    TRIGGER_CONVERSATION_CLOSED = 'conversation_closed'
    TRIGGER_CHOICES = [
        (TRIGGER_MESSAGE_IN, 'Khách gửi tin nhắn'),
        (TRIGGER_INTENT_MATCHED, 'Nhận diện được ý định'),
        (TRIGGER_BOT_UNSURE, 'Bot không đủ tự tin'),
        (TRIGGER_CONVERSATION_CLOSED, 'Hội thoại kết thúc'),
    ]

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name='automation_rules')
    name = models.CharField(max_length=160)
    description = models.TextField(blank=True)
    trigger = models.CharField(max_length=40, choices=TRIGGER_CHOICES, default=TRIGGER_MESSAGE_IN, db_index=True)
    conditions = models.JSONField(
        default=list,
        blank=True,
        help_text='Danh sách {field, op, value}. Rỗng = luôn khớp. Tất cả điều kiện phải đúng (AND).',
    )
    actions = models.JSONField(
        default=list,
        blank=True,
        help_text='Danh sách {type, ...tham số}. Chạy tuần tự, lỗi một hành động không chặn hành động sau.',
    )
    priority = models.PositiveIntegerField(default=100, help_text='Số nhỏ chạy trước')
    stop_after_match = models.BooleanField(
        default=False,
        help_text='Khớp luật này thì bỏ qua các luật cùng trigger còn lại',
    )
    is_active = models.BooleanField(default=True, db_index=True)
    run_count = models.PositiveIntegerField(default=0)
    last_run_at = models.DateTimeField(null=True, blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='created_automation_rules',
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['priority', 'name']
        verbose_name = 'Automation Rule'
        verbose_name_plural = 'Automation Rules'
        indexes = [models.Index(fields=['company', 'trigger', 'is_active'])]

    def __str__(self):
        return f'{self.name} ({self.get_trigger_display()})'


class AutomationRun(models.Model):
    """Một lần luật khớp và chạy — để người dùng thấy automation thực sự làm gì."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name='automation_runs')
    rule = models.ForeignKey(AutomationRule, on_delete=models.CASCADE, related_name='runs')
    conversation = models.ForeignKey(
        Conversation, on_delete=models.SET_NULL, null=True, blank=True, related_name='automation_runs',
    )
    session_id = models.CharField(max_length=255, blank=True, db_index=True)
    trigger = models.CharField(max_length=40, blank=True)
    matched = models.BooleanField(default=True)
    results = models.JSONField(default=list, blank=True, help_text='[{type, ok, detail}]')
    error = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ['-created_at']
        verbose_name = 'Automation Run'
        verbose_name_plural = 'Automation Runs'
        indexes = [models.Index(fields=['company', '-created_at'])]

    def __str__(self):
        return f'{self.rule_id} @ {self.created_at:%d/%m %H:%M}'


class CannedResponse(models.Model):
    """Câu trả lời nhanh cho nhân viên sale — gõ ``/<shortcut>`` trong ô chat.

    Phạm vi theo công ty: mỗi công ty có bộ mẫu riêng. ``company=None`` là mẫu
    dùng chung do quản trị hệ thống tạo, mọi công ty đều thấy.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    company = models.ForeignKey(
        Company,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name='canned_responses',
        help_text='Công ty sở hữu mẫu. Để trống nghĩa là mẫu dùng chung.',
    )
    shortcut = models.CharField(
        max_length=40,
        help_text='Từ khoá gõ sau dấu "/" (ví dụ: gia, baohanh). Không dấu, không khoảng trắng.',
    )
    title = models.CharField(max_length=120, help_text='Tên hiển thị trong danh sách gợi ý')
    content = models.TextField(
        help_text='Nội dung chèn vào ô chat. Hỗ trợ {ten_khach} để thay bằng tên khách.',
    )
    is_active = models.BooleanField(default=True)
    sort_order = models.IntegerField(default=0, help_text='Số nhỏ hiện trước')
    usage_count = models.PositiveIntegerField(default=0)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='canned_responses',
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['sort_order', 'shortcut']
        verbose_name = 'Câu trả lời nhanh'
        verbose_name_plural = 'Câu trả lời nhanh'
        constraints = [
            models.UniqueConstraint(
                fields=['company', 'shortcut'],
                name='unique_company_canned_shortcut',
            ),
        ]
        indexes = [models.Index(fields=['company', 'is_active', 'sort_order'])]

    def __str__(self):
        return f'/{self.shortcut} — {self.title}'


class MarketingLead(models.Model):
    """Yêu cầu tư vấn gửi từ trang public (trang chủ, trang theo lĩnh vực).

    Cố ý KHÔNG ghi thẳng vào ``SalesLead``: ``SalesLead.customer`` là bắt buộc và
    trỏ tới ``SalesCustomer`` của một công ty cụ thể, còn form public là khách của
    chính ARARBOT, chưa thuộc công ty nào và chưa được xác thực. Tách bảng riêng
    giữ CRM của khách hàng sạch, đồng thời khoanh spam vào một chỗ. Khi một yêu
    cầu đã được xác nhận, sale chuyển nó thành ``SalesLead`` thủ công.
    """

    STATUS_CHOICES = [
        ('new', 'Mới'),
        ('contacted', 'Đã liên hệ'),
        ('qualified', 'Đủ điều kiện'),
        ('won', 'Đã thành khách'),
        ('lost', 'Không theo nữa'),
        ('spam', 'Spam'),
    ]

    VOLUME_CHOICES = [
        ('under_50', 'Dưới 50 tin/ngày'),
        ('50_200', '50 - 200 tin/ngày'),
        ('200_1000', '200 - 1.000 tin/ngày'),
        ('over_1000', 'Trên 1.000 tin/ngày'),
        ('unknown', 'Chưa rõ'),
    ]

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)

    name = models.CharField(max_length=120, help_text='Tên người liên hệ')
    phone = models.CharField(max_length=20, db_index=True, help_text='Số điện thoại đã chuẩn hoá')
    email = models.EmailField(blank=True)
    business_name = models.CharField(max_length=160, blank=True, help_text='Tên cửa hàng / doanh nghiệp')
    industry = models.CharField(
        max_length=80,
        blank=True,
        help_text='Slug lĩnh vực khớp core/industry_packs (ví dụ: spa-tham-my)',
    )
    volume = models.CharField(max_length=20, choices=VOLUME_CHOICES, default='unknown')
    note = models.TextField(blank=True, max_length=2000)

    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='new', db_index=True)
    handled_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='marketing_leads',
    )
    handled_note = models.TextField(blank=True)
    contacted_at = models.DateTimeField(null=True, blank=True)

    # === NGUỒN: để trả lời được câu "SEO có ra tiền không" ===
    landing_path = models.CharField(max_length=255, blank=True, help_text='Trang khách gửi form')
    referrer = models.CharField(max_length=500, blank=True)
    utm_source = models.CharField(max_length=120, blank=True, db_index=True)
    utm_medium = models.CharField(max_length=120, blank=True)
    utm_campaign = models.CharField(max_length=160, blank=True)
    utm_term = models.CharField(max_length=160, blank=True)
    utm_content = models.CharField(max_length=160, blank=True)

    user_agent = models.CharField(max_length=400, blank=True)
    # Băm thay vì lưu IP thô: đủ để soi lạm dụng, không giữ dữ liệu định danh.
    ip_hash = models.CharField(max_length=64, blank=True, db_index=True)

    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-created_at']
        verbose_name = 'Yêu cầu tư vấn (website)'
        verbose_name_plural = 'Yêu cầu tư vấn (website)'
        indexes = [
            models.Index(fields=['status', '-created_at']),
            models.Index(fields=['utm_source', '-created_at']),
        ]

    def __str__(self):
        return f'{self.name} · {self.phone} · {self.get_status_display()}'


class ContactClick(models.Model):
    """Một lượt bấm nút "Nhắn Zalo" / "Nhắn Messenger" / "Để lại số" trên trang public.

    Lead qua form chỉ là một phần: phần lớn khách Việt thích nhắn Zalo/Messenger
    hơn điền form, và cuộc trò chuyện đó nằm ở Zalo/Facebook chứ không ở đây.
    Ghi lại lượt bấm (kèm trang và nguồn) để trang Hiệu quả marketing đếm được
    "bài nào khiến người ta muốn liên hệ" mà không phụ thuộc GA4/Pixel.
    """

    CHANNEL_CHOICES = [('zalo', 'Zalo'), ('messenger', 'Messenger'), ('form', 'Để lại số'), ('phone', 'Gọi điện')]

    channel = models.CharField(max_length=20, choices=CHANNEL_CHOICES, db_index=True)
    placement = models.CharField(max_length=20, blank=True, help_text='float | inline')
    path = models.CharField(max_length=255, blank=True, db_index=True)
    utm_source = models.CharField(max_length=120, blank=True)
    utm_medium = models.CharField(max_length=120, blank=True)
    utm_campaign = models.CharField(max_length=160, blank=True)
    utm_content = models.CharField(max_length=160, blank=True)
    referrer = models.CharField(max_length=300, blank=True)
    ip_hash = models.CharField(max_length=64, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ['-created_at']
        verbose_name = 'Lượt bấm liên hệ'
        verbose_name_plural = 'Lượt bấm liên hệ'


class FanpagePost(models.Model):
    """Bài đăng lên Fanpage của ARARBOT, soạn từ bài hướng dẫn và chờ người duyệt.

    Không bài nào lên Fanpage mà chưa có người bấm duyệt: đây là trang chính của
    công ty. Lịch đăng giao cho chính Facebook (``scheduled_publish_time``) nên
    không cần tiến trình nền; bài đã hẹn hiện trong Meta Business Suite và huỷ
    được ở cả hai phía. Logic nằm ở ``core/fanpage.py``.
    """

    KIND_CHOICES = [
        ('article', 'Chia sẻ bài hướng dẫn'),
        ('tip', 'Mẹo ngắn'),
        ('custom', 'Bài tự viết'),
    ]
    STATUS_CHOICES = [
        ('draft', 'Nháp - chờ duyệt'),
        ('scheduled', 'Đã hẹn giờ trên Facebook'),
        ('published', 'Đã đăng'),
        ('rejected', 'Bỏ'),
        ('failed', 'Lỗi'),
    ]

    kind = models.CharField(max_length=20, choices=KIND_CHOICES)
    # Khoá nguồn để không soạn trùng một nội dung hai lần, ví dụ "article:<slug>",
    # "tip:<slug>:<vị trí khối>".
    source_key = models.CharField(max_length=200, unique=True)
    message = models.TextField(help_text='Nội dung đăng. Sửa thoải mái trước khi duyệt.')
    link = models.URLField(max_length=500, blank=True, help_text='Link kèm bài (đã gắn UTM). Trống = bài chỉ có chữ.')

    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='draft', db_index=True)
    scheduled_for = models.DateTimeField(null=True, blank=True, db_index=True)
    published_at = models.DateTimeField(null=True, blank=True)
    fb_post_id = models.CharField(max_length=100, blank=True)
    permalink = models.URLField(max_length=500, blank=True)
    error = models.TextField(blank=True)
    ai_generated = models.BooleanField(default=False)
    # Lượt cảm xúc / bình luận / chia sẻ lấy từ Graph API, cập nhật khi bấm làm mới.
    stats = models.JSONField(default=dict, blank=True)
    stats_updated_at = models.DateTimeField(null=True, blank=True)

    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='created_fanpage_posts',
    )
    approved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='approved_fanpage_posts',
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['status', 'scheduled_for', '-created_at']
        verbose_name = 'Bài đăng Fanpage'
        verbose_name_plural = 'Bài đăng Fanpage'

    def __str__(self):
        return f'{self.get_kind_display()} · {self.headline[:60]}'

    @property
    def headline(self):
        text = (self.message or '').strip()
        return text.splitlines()[0] if text else ''

    @property
    def utm_content(self):
        """Khoá UTM của bài — dùng để đếm lead website đến từ đúng bài này."""
        from urllib.parse import parse_qs, urlparse

        values = parse_qs(urlparse(self.link or '').query).get('utm_content')
        return values[0] if values else ''


class Article(models.Model):
    """Bài hướng dẫn công khai ở ``/huong-dan/<slug>/``, soạn và duyệt trong console.

    Trước đây bài là file ``core/articles/*.json`` và mỗi lần thêm bài phải
    deploy. Các file đó giờ chỉ là dữ liệu khởi tạo (migration 0057 nạp vào
    bảng này); nguồn thật là bảng này. Nội dung lưu theo khối (``blocks``) và
    luôn render qua template nên không có đường chèn HTML/script.

    Luồng: manager soạn -> "Gửi duyệt" -> admin xuất bản. Bài đã xuất bản chỉ
    admin sửa được, và slug bị khoá để không làm gãy URL đã lên Google.
    """

    STATUS_CHOICES = [
        ('draft', 'Nháp'),
        ('review', 'Chờ duyệt'),
        ('published', 'Đã xuất bản'),
        ('archived', 'Đã gỡ'),
    ]

    slug = models.SlugField(max_length=120, unique=True)
    title = models.CharField(max_length=200)
    description = models.CharField(max_length=300, blank=True, help_text='Meta description')
    lead = models.TextField(blank=True, help_text='Đoạn mở đầu dưới tiêu đề')
    keyword = models.CharField(max_length=120, blank=True, help_text='Từ khoá chính')
    related_industries = models.JSONField(default=list, blank=True)
    blocks = models.JSONField(default=list, blank=True)
    # Ảnh bìa: og:image khi chia sẻ Facebook/Zalo + ảnh đầu bài. Đường dẫn trong
    # MEDIA_URL/articles/, do core/article_images.py tạo ra.
    cover_image = models.CharField(max_length=300, blank=True)
    cover_alt = models.CharField(max_length=200, blank=True)
    # Bài do AI soạn nháp (core/content_ai.py): trình soạn hiện các chỗ cần kiểm
    # chứng (số liệu, trích dẫn) cho tới khi người duyệt xuất bản.
    ai_generated = models.BooleanField(default=False)

    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='draft', db_index=True)
    published_on = models.DateField(null=True, blank=True)
    # Ngày nội dung đổi thật (datePublished/dateModified trong JSON-LD), không phải
    # updated_at — đổi trạng thái không được tính là "cập nhật bài".
    updated_on = models.DateField(null=True, blank=True)

    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='created_articles',
    )
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='updated_articles',
    )
    approved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='approved_articles',
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-published_on', '-updated_at']
        verbose_name = 'Bài hướng dẫn (SEO)'
        verbose_name_plural = 'Bài hướng dẫn (SEO)'

    def __str__(self):
        return self.title


class ArticleImage(models.Model):
    """Ảnh đã tải lên cho bài viết — luôn là WebP do server tự mã hoá lại.

    Giữ bản ghi để biết ai tải, kích thước thật (ghi width/height vào thẻ img để
    trang không nhảy bố cục), và để sau này dọn ảnh không còn bài nào dùng.
    """

    path = models.CharField(max_length=300, unique=True, help_text='Đường dẫn trong MEDIA_ROOT')
    width = models.PositiveIntegerField()
    height = models.PositiveIntegerField()
    bytes = models.PositiveIntegerField(default=0)
    original_name = models.CharField(max_length=200, blank=True)
    uploaded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='article_images',
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']
        verbose_name = 'Ảnh bài viết'
        verbose_name_plural = 'Ảnh bài viết'

    def __str__(self):
        return self.path

    @property
    def url(self):
        return f'{settings.MEDIA_URL}{self.path}'


class ContentTopic(models.Model):
    """Hàng chờ chủ đề cho bài SEO. Lịch tuần lấy chủ đề đầu hàng để AI soạn nháp."""

    STATUS_CHOICES = [('pending', 'Chờ viết'), ('drafted', 'Đã có nháp'), ('skipped', 'Bỏ qua')]
    SOURCE_CHOICES = [('manual', 'Người nhập'), ('ai', 'AI gợi ý')]

    title = models.CharField(max_length=200)
    keyword = models.CharField(max_length=120, blank=True)
    audience = models.CharField(max_length=120, blank=True, help_text='Nhóm khách: chủ shop, trung tâm PHCN, bán sỉ…')
    notes = models.TextField(blank=True, help_text='Ý chính muốn có, nguồn câu hỏi thật…')
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='pending', db_index=True)
    source = models.CharField(max_length=20, choices=SOURCE_CHOICES, default='manual')
    article = models.ForeignKey('Article', on_delete=models.SET_NULL, null=True, blank=True, related_name='topics')
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='content_topics',
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['status', 'created_at']
        verbose_name = 'Chủ đề nội dung'
        verbose_name_plural = 'Chủ đề nội dung'

    def __str__(self):
        return self.title


class ContentAIRun(models.Model):
    """Một lượt gọi AI soạn nội dung: để tính hạn mức tháng và truy vết ai bấm gì, tốn bao nhiêu."""

    STATUS_CHOICES = [('running', 'Đang chạy'), ('done', 'Xong'), ('failed', 'Lỗi')]

    kind = models.CharField(max_length=40)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='running', db_index=True)
    model = models.CharField(max_length=120, blank=True)
    params = models.JSONField(default=dict, blank=True)
    output = models.JSONField(default=dict, blank=True)
    error = models.TextField(blank=True)
    prompt_tokens = models.PositiveIntegerField(default=0)
    completion_tokens = models.PositiveIntegerField(default=0)
    cost_usd = models.DecimalField(max_digits=10, decimal_places=6, default=0)
    article = models.ForeignKey('Article', on_delete=models.SET_NULL, null=True, blank=True, related_name='ai_runs')
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='content_ai_runs',
    )
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    finished_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ['-created_at']
        verbose_name = 'Lượt AI soạn nội dung'
        verbose_name_plural = 'Lượt AI soạn nội dung'

    def __str__(self):
        return f'{self.kind} · {self.status} · ${self.cost_usd}'


class MessageDraft(models.Model):
    """
    Câu trả lời AI đang chờ người duyệt trước khi gửi cho khách.

    Tách khỏi ``Message`` có chủ đích: nháp chưa phải tin nhắn, nên nó không
    được lọt vào export, KPI, hay lịch sử hội thoại gửi ngược lên Flowise. Giữ
    song song ``original_text`` (AI sinh) và ``edited_text`` (người sửa) để đo
    tỉ lệ duyệt thẳng không sửa — chỉ số quyết định khi nào đủ tin tưởng để bật
    bot chạy tự động.
    """

    STATUS_PENDING = 'pending'
    STATUS_APPROVED = 'approved'
    STATUS_EDITED = 'edited'
    STATUS_REJECTED = 'rejected'
    STATUS_STALE = 'stale'
    STATUS_EXPIRED = 'expired'
    STATUS_FAILED = 'failed'

    STATUS_CHOICES = [
        (STATUS_PENDING, 'Chờ duyệt'),
        (STATUS_APPROVED, 'Đã duyệt & gửi'),
        (STATUS_EDITED, 'Sửa rồi gửi'),
        (STATUS_REJECTED, 'Bỏ qua'),
        (STATUS_STALE, 'Khách đã nhắn thêm'),
        (STATUS_EXPIRED, 'Quá hạn'),
        (STATUS_FAILED, 'Gửi lỗi'),
    ]

    # Nháp còn xử lý được. ``stale`` vẫn nằm trong nhóm này vì nhân viên có
    # quyền đọc rồi tự quyết định gửi hay bỏ, chỉ là UI phải cảnh báo.
    OPEN_STATUSES = (STATUS_PENDING, STATUS_STALE)
    # Nháp đã thực sự đi tới khách.
    SENT_STATUSES = (STATUS_APPROVED, STATUS_EDITED)

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    company = models.ForeignKey(
        Company,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name='message_drafts',
        help_text='Công ty sở hữu nháp. Denormalize từ Conversation để lọc rẻ.',
    )
    session_id = models.CharField(
        max_length=255,
        db_index=True,
        help_text='FK tới Conversation qua session_id, giống Message.',
    )
    channel = models.CharField(max_length=50, default='facebook')

    source_message = models.ForeignKey(
        'Message',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='drafts',
        help_text='Tin của khách đã kích hoạt nháp này.',
    )
    source_text = models.TextField(
        blank=True,
        help_text='Câu khách hỏi, chép lại để danh sách nháp không phải join Message.',
    )

    original_text = models.TextField(help_text='Nguyên văn AI sinh ra, không bao giờ ghi đè.')
    edited_text = models.TextField(blank=True, help_text='Bản nhân viên sửa trước khi gửi.')

    status = models.CharField(
        max_length=20,
        choices=STATUS_CHOICES,
        default=STATUS_PENDING,
        db_index=True,
    )
    stale_reason = models.CharField(
        max_length=255,
        blank=True,
        help_text='Vì sao nháp không còn hợp lệ (khách nhắn thêm, quá hạn...).',
    )

    reviewed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='reviewed_drafts',
    )
    reviewed_at = models.DateTimeField(null=True, blank=True)
    sent_message = models.ForeignKey(
        'Message',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='approved_drafts',
        help_text='Tin đã gửi cho khách sau khi duyệt.',
    )
    error = models.TextField(blank=True, help_text='Lỗi kênh trả về nếu gửi thất bại.')

    ai_meta = models.JSONField(
        default=dict,
        blank=True,
        help_text='Ngữ cảnh lúc sinh nháp: intent, stop_bot, page_id, mid gốc...',
    )

    created_at = models.DateTimeField(default=timezone.now, db_index=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-created_at']
        verbose_name = 'Nháp chờ duyệt'
        verbose_name_plural = 'Nháp chờ duyệt'
        indexes = [
            models.Index(fields=['session_id', '-created_at']),
            models.Index(fields=['company', 'status', '-created_at']),
            models.Index(fields=['status', '-created_at']),
        ]

    def save(self, *args, **kwargs):
        """Tự lấy company/channel từ Conversation, giống lưới an toàn của Message."""
        if (self.company_id is None or not self.channel) and self.session_id:
            conversation = (
                Conversation.objects.filter(session_id=self.session_id)
                .values('company_id', 'channel')
                .first()
            )
            if conversation:
                filled = []
                if self.company_id is None and conversation['company_id'] is not None:
                    self.company_id = conversation['company_id']
                    filled.append('company')
                if not self.channel and conversation['channel']:
                    self.channel = conversation['channel']
                    filled.append('channel')
                update_fields = kwargs.get('update_fields')
                if filled and update_fields is not None:
                    kwargs['update_fields'] = set(update_fields) | set(filled)
        super().save(*args, **kwargs)

    @property
    def final_text(self):
        """Nội dung sẽ gửi đi: bản sửa nếu có, không thì bản AI."""
        return self.edited_text.strip() or self.original_text

    @property
    def was_edited(self):
        edited = self.edited_text.strip()
        return bool(edited) and edited != (self.original_text or '').strip()

    @property
    def is_open(self):
        return self.status in self.OPEN_STATUSES

    def __str__(self):
        preview = (self.original_text or '')[:50]
        return f"{self.session_id} · {self.get_status_display()}: {preview}"


class FollowUp(models.Model):
    """
    Một lần nhắc lại khách đã im lặng (follow-up) — mỗi đợt im lặng tối đa một bản ghi.

    Vòng đời: ``scheduled`` (đã hẹn giờ) → đến hạn thì hỏi bot →
    ``pending_review`` (chế độ xem trước, chờ nhân viên) hoặc ``sent`` (tự gửi);
    hoặc ``skipped`` / ``cancelled`` / ``expired`` / ``failed``.
    Thiết kế: crm-chatai docs/thiet-ke-follow-up-nhac-lai-20261125.md.
    """

    STATUS_SCHEDULED = 'scheduled'
    STATUS_PENDING_REVIEW = 'pending_review'
    STATUS_SENT = 'sent'
    STATUS_SKIPPED = 'skipped'
    STATUS_CANCELLED = 'cancelled'
    STATUS_EXPIRED = 'expired'
    STATUS_FAILED = 'failed'
    STATUS_CHOICES = [
        (STATUS_SCHEDULED, 'Đã lên lịch'),
        (STATUS_PENDING_REVIEW, 'Chờ duyệt'),
        (STATUS_SENT, 'Đã gửi'),
        (STATUS_SKIPPED, 'Không nhắc'),
        (STATUS_CANCELLED, 'Đã huỷ'),
        (STATUS_EXPIRED, 'Hết hạn 24h'),
        (STATUS_FAILED, 'Gửi lỗi'),
    ]
    OPEN_STATUSES = (STATUS_SCHEDULED, STATUS_PENDING_REVIEW)

    MODE_PREVIEW = 'preview'
    MODE_LIVE = 'live'
    MODE_CHOICES = [(MODE_PREVIEW, 'Xem trước'), (MODE_LIVE, 'Tự gửi')]

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    company = models.ForeignKey(
        Company, on_delete=models.CASCADE, null=True, blank=True, related_name='follow_ups',
    )
    conversation = models.ForeignKey(
        Conversation, on_delete=models.CASCADE, related_name='follow_ups',
    )
    session_id = models.CharField(max_length=255, db_index=True)
    page_id = models.CharField(max_length=255, blank=True)
    last_customer_message = models.ForeignKey(
        'Message', on_delete=models.CASCADE, related_name='+',
        help_text='Tin cuối của khách mở đầu đợt im lặng này.',
    )
    last_customer_message_at = models.DateTimeField()
    due_at = models.DateTimeField(db_index=True)
    hard_deadline = models.DateTimeField(help_text='Quá mốc này không gửi nữa (24h − biên an toàn).')

    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default=STATUS_SCHEDULED, db_index=True)
    mode = models.CharField(max_length=10, choices=MODE_CHOICES, default=MODE_PREVIEW)
    group = models.CharField(max_length=32, blank=True)
    reason_code = models.CharField(max_length=40, blank=True)
    reason_text = models.TextField(blank=True)
    bot_decision = models.JSONField(default=dict, blank=True)
    ad_signal = models.JSONField(default=dict, blank=True)
    message_text = models.TextField(blank=True)
    original_text = models.TextField(blank=True, help_text='Câu render từ mẫu, trước khi nhân viên sửa.')
    was_edited = models.BooleanField(default=False)
    sent_message = models.ForeignKey(
        'Message', on_delete=models.SET_NULL, null=True, blank=True, related_name='+',
    )
    sent_at = models.DateTimeField(null=True, blank=True)
    decided_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='+',
    )
    skip_feedback = models.CharField(
        max_length=40, blank=True,
        help_text='Lý do nhân viên bỏ qua ở chế độ xem trước — để chỉnh luật.',
    )
    attempts = models.PositiveSmallIntegerField(default=0)
    error = models.TextField(blank=True)
    customer_replied_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-due_at']
        constraints = [
            models.UniqueConstraint(
                fields=['session_id', 'last_customer_message'], name='uq_followup_per_silence',
            ),
        ]
        indexes = [
            models.Index(fields=['status', 'due_at']),
            models.Index(fields=['company', 'status', '-due_at']),
        ]

    def __str__(self):
        return f'FollowUp {self.session_id} {self.status} @ {self.due_at:%Y-%m-%d %H:%M}'
