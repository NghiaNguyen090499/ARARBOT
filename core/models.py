"""
Models for chatdash core app
"""
import uuid
from django.conf import settings
from django.db import models
from django.utils import timezone

# Import admin models để Django nhận diện
from .admin_models import Company, UserRole, ChannelPermission, AuditLog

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
        ]
    
    def __str__(self):
        preview = self.text[:50] if self.text else f'[{self.type}]'
        return f"{self.get_direction_display()}: {preview}"


class Customer(models.Model):
    """
    Normalized customer profile linked to a conversation.
    Liên kết với sản phẩm thông qua CustomerProductInterest để tracking nhu cầu
    """
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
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


class ApiToken(models.Model):
    """
    API tokens for webhook authentication
    """
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    name = models.CharField(max_length=255, help_text='Token name/description')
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

        filters = models.Q(last_used_at__isnull=True)
        if update_interval:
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
    name = models.CharField(max_length=100, unique=True, help_text='Tên label (ví dụ: mua hàng, sửa chữa)')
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
        unique_together = [['name', 'channel']]
    
    def __str__(self):
        return f"{self.name} ({self.get_channel_display()})"


class BotDocument(models.Model):
    """
    Model để lưu documents/files được upload cho bot
    """
    TYPE_CHOICES = [
        ('image', 'Image'),
        ('file', 'File'),
        ('google_sheet', 'Google Sheet'),
        ('google_doc', 'Google Doc'),
    ]
    
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    bot_config = models.ForeignKey(BotConfig, on_delete=models.CASCADE, related_name='documents',
                                   null=True, blank=True, help_text='Bot config liên quan (null = global)')
    name = models.CharField(max_length=255, help_text='Tên document')
    file = models.FileField(upload_to='bot_documents/%Y/%m/', null=True, blank=True,
                           help_text='File đã upload')
    file_link = models.URLField(max_length=500, blank=True, 
                                help_text='Link đến Google Sheet/Doc hoặc external file')
    type = models.CharField(max_length=20, choices=TYPE_CHOICES, default='file')
    description = models.TextField(blank=True, help_text='Mô tả về document')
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
