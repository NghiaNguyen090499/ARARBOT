"""
Sales Models - Database khách hàng theo hướng Sales
Tracking nhu cầu: mua hàng, sửa chữa, tư vấn, giá cả, sản phẩm quan tâm
"""
import uuid
from django.conf import settings
from django.db import models
from django.utils import timezone


class SalesCustomer(models.Model):
    """
    Hồ sơ khách hàng sales - thống nhất theo SĐT.
    1 người = 1 record dù nhắn từ nhiều kênh (Facebook, Zalo).

    Khác với Customer cũ (liên kết 1-1 với Conversation),
    SalesCustomer được deduplicate theo phone và có thể
    liên kết với nhiều conversations từ nhiều kênh.
    """

    GENDER_CHOICES = [
        ('male', 'Nam'),
        ('female', 'Nữ'),
        ('other', 'Khác'),
    ]

    SOURCE_CHOICES = [
        ('facebook', 'Facebook Messenger'),
        ('zalo', 'Zalo'),
        ('web', 'Website'),
        ('walk_in', 'Khách đến cửa hàng'),
        ('referral', 'Giới thiệu'),
        ('ads', 'Quảng cáo'),
        ('hotline', 'Gọi hotline'),
        ('other', 'Khác'),
    ]

    STORE_CHOICES = [
        ('ha_noi', 'Hà Nội'),
        ('thai_ha', '120 Thái Hà, Q. Đống Đa — HN'),
        ('cau_giay', '398 Cầu Giấy, Q. Cầu Giấy — HN'),
        ('pho_vong', '42 Phố Vọng, Hai Bà Trưng — HN'),
        ('ho_chi_minh', 'Hồ Chí Minh'),
        ('le_hong_phong', '602 Lê Hồng Phong, P.10, Q.10 — HCM'),
        ('da_nang', 'Đà Nẵng'),
        ('ham_nghi', '97 Hàm Nghi, Q. Thanh Khê — ĐN'),
    ]

    STORE_PHONES = {
        'thai_ha': '0969.120.120 - 037.437.9999',
        'cau_giay': '096.1111.398 - 037.437.9999',
        'pho_vong': '097.988.4242 - 037.437.9999',
        'le_hong_phong': '097.1111.602 - 097.3333.602',
        'ham_nghi': '096.123.9797 - 097.123.9797',
    }

    # Map để normalize text từ bot → store code
    STORE_NORMALIZE_MAP = {
        'thái hà': 'thai_ha', 'thai ha': 'thai_ha', '120 thái hà': 'thai_ha',
        'đống đa': 'thai_ha', 'dong da': 'thai_ha',
        'cầu giấy': 'cau_giay', 'cau giay': 'cau_giay', '398 cầu giấy': 'cau_giay',
        'phố vọng': 'pho_vong', 'pho vong': 'pho_vong', '42 phố vọng': 'pho_vong',
        'hai bà trưng': 'pho_vong', 'hai ba trung': 'pho_vong',
        'lê hồng phong': 'le_hong_phong', 'le hong phong': 'le_hong_phong',
        '602 lê hồng phong': 'le_hong_phong', 'quận 10': 'le_hong_phong',
        'hồ chí minh': 'ho_chi_minh', 'hcm': 'ho_chi_minh', 'sài gòn': 'ho_chi_minh',
        'hàm nghi': 'ham_nghi', 'ham nghi': 'ham_nghi', '97 hàm nghi': 'ham_nghi',
        'đà nẵng': 'da_nang', 'da nang': 'da_nang', 'thanh khê': 'ham_nghi',
        'hà nội': 'ha_noi', 'ha noi': 'ha_noi', 'hanoi': 'ha_noi', 'hn': 'ha_noi',
        'hồ chí minh city': 'ho_chi_minh', 'ho chi minh': 'ho_chi_minh', 'tp hcm': 'ho_chi_minh',
        'tp. hcm': 'ho_chi_minh', 'sai gon': 'ho_chi_minh', 'sg': 'ho_chi_minh',
        'đà nẵng city': 'da_nang', 'dn': 'da_nang',
    }

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    company = models.ForeignKey(
        'Company',
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name='sales_customers',
        help_text='Công ty sở hữu hồ sơ. Dùng để tách dữ liệu giữa các tenant.',
    )

    # === THÔNG TIN CƠ BẢN ===
    phone = models.CharField(
        max_length=20, blank=True, db_index=True,
        help_text=(
            'SĐT chính (0xxxxxxxxx) - định danh KH duy nhất TRONG một công ty. '
            'Rỗng khi hội thoại chưa xin được số; lúc đó định danh nằm ở social_ids.'
        ),
    )
    name = models.CharField(max_length=255, blank=True, help_text='Họ tên')
    email = models.EmailField(blank=True)
    gender = models.CharField(max_length=10, choices=GENDER_CHOICES, blank=True)
    address = models.TextField(blank=True, help_text='Địa chỉ')

    # === NGUỒN & KÊNH ===
    source = models.CharField(
        max_length=50, choices=SOURCE_CHOICES, default='other',
        help_text='Kênh đầu tiên biết đến KH'
    )
    social_ids = models.JSONField(
        default=dict, blank=True,
        help_text='ID từ các kênh: {"facebook_psid": "...", "zalo_user_id": "..."}'
    )

    # === CỬA HÀNG ===
    preferred_store = models.CharField(
        max_length=50, choices=STORE_CHOICES, blank=True,
        help_text='Khu vực hoặc chi nhánh MobileCity'
    )

    @classmethod
    def normalize_store(cls, text):
        """Normalize free-text store name → store code"""
        if not text:
            return ''
        text_lower = text.strip().lower()
        # Exact code match
        valid_codes = {code for code, _ in cls.STORE_CHOICES}
        if text_lower in valid_codes:
            return text_lower
        # Fuzzy match
        for keyword, code in cls.STORE_NORMALIZE_MAP.items():
            if keyword in text_lower:
                return code
        return ''

    # === SẢN PHẨM QUAN TÂM ===
    product_interest_latest = models.CharField(
        max_length=500, blank=True,
        help_text='SP quan tâm MỚI NHẤT (text gốc KH nói, VD: iPhone 16 Pro Max đen 256gb)'
    )
    product_interest_list = models.JSONField(
        default=list, blank=True,
        help_text='Lịch sử các SP đã từng hỏi: ["iPhone 16 PM", "Samsung S25 Ultra", ...]'
    )
    preferred_config = models.CharField(
        max_length=255, blank=True,
        help_text='Cấu hình mong muốn (256GB, Titan Đen, 12GB RAM...)'
    )
    preferred_storage = models.CharField(
        max_length=50, blank=True,
        help_text='Dung lượng mong muốn (128GB, 256GB, 512GB, 1TB)'
    )

    # === NGÂN SÁCH ===
    budget_min = models.DecimalField(
        max_digits=15, decimal_places=0, null=True, blank=True,
        help_text='Ngân sách tối thiểu (VNĐ)'
    )
    budget_max = models.DecimalField(
        max_digits=15, decimal_places=0, null=True, blank=True,
        help_text='Ngân sách tối đa (VNĐ)'
    )

    NEED_CHOICES = [
        ('mua_hang', 'Mua hàng mới'),
        ('hoi_gia', 'Hỏi giá'),
        ('sua_chua', 'Sửa chữa'),
        ('bao_hanh', 'Bảo hành'),
        ('tra_gop', 'Trả góp'),
        ('dat_coc', 'Đặt cọc'),
        ('phu_kien', 'Phụ kiện'),
        ('thu_cu', 'Thu cũ / Trade-in'),
        ('len_doi', 'Lên đời'),
        ('tim_cua_hang', 'Tìm cửa hàng'),
        ('tu_van', 'Tư vấn'),
        ('khong_ro', 'Không rõ nhu cầu'),
    ]

    NEED_NORMALIZE_MAP = {
        'mua_hang': 'mua_hang', 'mua hang': 'mua_hang', 'buy': 'mua_hang',
        'hoi_gia': 'hoi_gia', 'hoi gia': 'hoi_gia', 'inquiry': 'hoi_gia',
        'sua_chua': 'sua_chua', 'sua chua': 'sua_chua', 'repair': 'sua_chua',
        'bao_hanh': 'bao_hanh', 'bao hanh': 'bao_hanh', 'warranty': 'bao_hanh',
        'tra_gop': 'tra_gop', 'tra gop': 'tra_gop', 'installment': 'tra_gop',
        'dat_coc': 'dat_coc', 'dat coc': 'dat_coc', 'deposit': 'dat_coc',
        'phu_kien': 'phu_kien', 'phu kien': 'phu_kien', 'accessory': 'phu_kien',
        'thu_cu': 'thu_cu', 'thu cu': 'thu_cu', 'trade_in': 'thu_cu',
        'len_doi': 'len_doi', 'len doi': 'len_doi', 'upgrade': 'len_doi',
        'tim_cua_hang': 'tim_cua_hang', 'tim cua hang': 'tim_cua_hang',
        'tu_van': 'tu_van', 'tu van': 'tu_van',
        'khong_ro_nhu_cau': 'khong_ro', 'khong_ro': 'khong_ro', 'unknown': 'khong_ro',
    }

    @classmethod
    def normalize_need(cls, text):
        """Normalize free-text need → need code"""
        if not text:
            return ''
        text_lower = text.strip().lower()
        valid_codes = {code for code, _ in cls.NEED_CHOICES}
        if text_lower in valid_codes:
            return text_lower
        return cls.NEED_NORMALIZE_MAP.get(text_lower, text_lower)

    # === NHU CẦU ===
    need_type_latest = models.CharField(
        max_length=100, choices=NEED_CHOICES, blank=True,
        help_text='Nhu cầu mới nhất'
    )
    need_type_list = models.JSONField(
        default=list, blank=True,
        help_text='Lịch sử nhu cầu: ["hoi_gia", "mua_hang", "dat_coc"]'
    )

    # === INTENT TỪ BOT ===
    intent_latest = models.CharField(
        max_length=255, blank=True,
        help_text='Intent mới nhất từ Flowise (TU_VAN, DAT_COC, DICH_VU...)'
    )
    intent_detail_latest = models.TextField(
        blank=True,
        help_text='Chi tiết intent: "Muốn mua iPhone 16 Pro Max, hỏi trả góp 0%"'
    )
    intent_list = models.JSONField(
        default=list, blank=True,
        verbose_name='Lịch sử Intent',
        help_text='VD: ["NGOAI_LUONG", "DICH_VU", "TU_VAN"]'
    )
    intent_detail_list = models.JSONField(
        default=list, blank=True,
        verbose_name='Lịch sử chi tiết Intent',
        help_text='VD: ["Chào hỏi", "Muốn mua iPhone 12", ...]'
    )



    # === TỔNG HỢP (denormalized) ===
    total_orders = models.IntegerField(default=0)
    total_spent = models.DecimalField(
        max_digits=15, decimal_places=0, default=0,
        help_text='Tổng chi tiêu (VNĐ)'
    )

    # === METADATA ===
    tags = models.JSONField(default=list, blank=True, help_text='Tags phân loại')
    notes = models.TextField(blank=True, help_text='Ghi chú từ nhân viên')
    last_contact_at = models.DateTimeField(null=True, blank=True)
    phone_collected_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text='Thời điểm lần đầu ghi nhận SĐT cho KPI'
    )
    need_collected_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text='Thời điểm lần đầu ghi nhận nhu cầu cho KPI'
    )
    address_collected_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text='Thời điểm lần đầu ghi nhận địa chỉ cho KPI'
    )
    full_db_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text='Thời điểm khách hàng đủ SĐT + nhu cầu + địa chỉ'
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'core_sales_customer'
        ordering = ['-updated_at']
        verbose_name = 'KH Sales'
        verbose_name_plural = 'KH Sales'
        indexes = [
            models.Index(fields=['-last_contact_at']),
            models.Index(fields=['source']),
            models.Index(fields=['name']),
            models.Index(fields=['company', '-updated_at']),
            models.Index(fields=['company', 'phone']),
        ]
        constraints = [
            # SĐT chỉ duy nhất TRONG một công ty. Khi nó unique toàn bảng, hai
            # tenant cùng chăm một số sẽ dùng chung đúng một hồ sơ:
            # ``get_or_create(phone=...)`` của tenant thứ hai trúng bản ghi của
            # tenant thứ nhất rồi ghi đè lên, vượt qua toàn bộ scope_queryset.
            #
            # Loại trừ SĐT rỗng: hồ sơ mở từ hội thoại chưa xin được số được
            # định danh bằng ``social_ids`` (xem core/customer_ingest.py), và
            # một công ty có thể có nhiều hồ sơ như vậy cùng lúc.
            models.UniqueConstraint(
                fields=['company', 'phone'],
                condition=~models.Q(phone=''),
                name='uniq_sales_customer_phone_per_company',
            ),
            # Hồ sơ cũ chưa gán công ty: NULL không bằng NULL trong UNIQUE của
            # Postgres nên constraint trên không chạm tới chúng. Giữ nguyên bảo
            # đảm cũ cho nhóm này thay vì để chúng nhân bản tự do.
            models.UniqueConstraint(
                fields=['phone'],
                condition=models.Q(company__isnull=True) & ~models.Q(phone=''),
                name='uniq_sales_customer_phone_no_company',
            ),
        ]

    def save(self, *args, **kwargs):
        """Lưới an toàn tenant: suy company từ lead của chính khách này.

        Hồ sơ KH không liên kết trực tiếp tới Conversation, nên nguồn đáng tin
        duy nhất là lead của họ - lấy company trên lead, hoặc company của
        Conversation mà lead đó gắn vào. Không ghi đè company đã có: một kênh
        gán sai không được kéo hồ sơ sang tenant khác.

        Lưới này chỉ chạy được khi đã có lead, mà lead luôn được tạo *sau* hồ
        sơ - nên nơi tạo hồ sơ vẫn phải truyền ``company`` vào. Xem
        ``core/customer_ingest.py``.
        """
        if self.company_id is None and self.pk:
            self.company_id = self._infer_company_id()
            update_fields = kwargs.get('update_fields')
            if self.company_id is not None and update_fields is not None:
                kwargs['update_fields'] = set(update_fields) | {'company'}
        super().save(*args, **kwargs)

    def _infer_company_id(self):
        """Company suy được từ lead của khách này, hoặc None."""
        company_id = (
            SalesLead.objects.filter(customer_id=self.pk, company__isnull=False)
            .values_list('company_id', flat=True)
            .first()
        )
        if company_id is not None:
            return company_id
        return (
            SalesLead.objects.filter(
                customer_id=self.pk,
                conversation__company__isnull=False,
            )
            .values_list('conversation__company_id', flat=True)
            .first()
        )

    def __str__(self):
        return f"{self.name or 'N/A'} - {self.phone}"

    @property
    def customer_tier(self):
        """Phân hạng KH theo tổng chi tiêu"""
        if self.total_spent >= 50_000_000:
            return 'vip'
        elif self.total_spent >= 20_000_000:
            return 'gold'
        elif self.total_spent >= 5_000_000:
            return 'silver'
        return 'normal'

    @property
    def open_leads_count(self):
        return self.leads.exclude(
            status__in=('won', 'lost', 'dormant')
        ).count()


class SalesCustomerDailyActivity(models.Model):
    """
    Lưu lịch sử khách hoạt động theo từng ngày.

    Mỗi khách chỉ có tối đa 1 record cho 1 ngày lịch địa phương.
    `row_snapshot` giữ nguyên dòng Google Sheet của ngày đó để full sync
    vẫn tái tạo được khách ở cả ngày cũ lẫn ngày mới.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    customer = models.ForeignKey(
        SalesCustomer,
        on_delete=models.CASCADE,
        related_name='daily_activities',
    )
    activity_date = models.DateField(db_index=True)
    activity_at = models.DateTimeField(
        help_text='Mốc liên hệ đại diện cho ngày này (thường là last_contact_at mới nhất trong ngày)'
    )
    row_snapshot = models.JSONField(
        default=list,
        blank=True,
        help_text='Snapshot dòng Google Sheet tại ngày hoạt động này'
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'core_sales_customer_daily_activity'
        ordering = ['-activity_date', '-activity_at', '-updated_at']
        verbose_name = 'Lịch sử khách theo ngày'
        verbose_name_plural = 'Lịch sử khách theo ngày'
        constraints = [
            models.UniqueConstraint(
                fields=['customer', 'activity_date'],
                name='core_sales_customer_daily_activity_unique_day',
            )
        ]
        indexes = [
            models.Index(fields=['-activity_date']),
            models.Index(fields=['customer', '-activity_date']),
        ]

    def __str__(self):
        return f"{self.customer.phone} @ {self.activity_date.isoformat()}"


class SalesLead(models.Model):
    """
    Cơ hội bán hàng / Nhu cầu khách hàng.

    Mỗi khi khách có 1 nhu cầu cụ thể (mua điện thoại, sửa chữa,
    hỏi giá, đặt cọc...) thì tạo 1 SalesLead.
    1 khách có thể có nhiều leads theo thời gian.

    Pipeline: new → contacted → qualified → proposal → negotiation → deposit → won
    """

    STATUS_CHOICES = [
        ('new', 'Mới'),
        ('contacted', 'Đã liên hệ'),
        ('qualified', 'Đã xác nhận nhu cầu'),
        ('proposal', 'Đang tư vấn/báo giá'),
        ('negotiation', 'Đang thương lượng'),
        ('deposit', 'Đã đặt cọc'),
        ('won', 'Chốt đơn thành công'),
        ('lost', 'Mất'),
        ('dormant', 'Ngủ đông'),
    ]

    NEED_TYPE_CHOICES = [
        ('buy_new', 'Mua mới'),
        ('upgrade', 'Lên đời'),
        ('repair', 'Sửa chữa / Bảo hành'),
        ('accessory', 'Phụ kiện'),
        ('inquiry', 'Hỏi giá / Tư vấn'),
        ('trade_in', 'Thu cũ đổi mới'),
        ('installment', 'Trả góp'),
        ('other', 'Khác'),
    ]

    PRIORITY_CHOICES = [
        ('low', 'Thấp'),
        ('medium', 'Trung bình'),
        ('high', 'Cao'),
        ('urgent', 'Gấp'),
    ]

    LOST_REASON_CHOICES = [
        ('price', 'Giá cao'),
        ('competitor', 'Mua chỗ khác'),
        ('no_stock', 'Hết hàng'),
        ('changed_mind', 'Đổi ý / Chưa cần'),
        ('no_response', 'Không phản hồi'),
        ('out_of_budget', 'Vượt ngân sách'),
        ('other', 'Khác'),
    ]
    QUALIFIED_STATUS_VALUES = {'qualified', 'proposal', 'negotiation', 'deposit', 'won'}
    CLOSED_STATUS_VALUES = {'won', 'lost', 'dormant'}

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    company = models.ForeignKey(
        'Company',
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name='sales_leads_owned',
        help_text='Công ty sở hữu lead. Denormalize từ Conversation/KH để lọc rẻ.',
    )

    # === LIÊN KẾT ===
    customer = models.ForeignKey(
        SalesCustomer, on_delete=models.CASCADE,
        related_name='leads',
    )
    conversation = models.ForeignKey(
        'Conversation', on_delete=models.SET_NULL,
        null=True, blank=True,
        related_name='sales_leads',
        help_text='Conversation tạo ra lead này'
    )
    product = models.ForeignKey(
        'Product', on_delete=models.SET_NULL,
        null=True, blank=True,
        related_name='sales_leads',
        help_text='Sản phẩm khách quan tâm (đã match)'
    )

    # === NHU CẦU KHÁCH HÀNG ===
    need_type = models.CharField(
        max_length=20, choices=NEED_TYPE_CHOICES, default='inquiry',
        db_index=True,
        help_text='Loại nhu cầu: mua, sửa, hỏi giá...'
    )
    product_interest_text = models.CharField(
        max_length=500, blank=True,
        help_text='SP quan tâm dạng text gốc từ KH (iPhone 15 pro max đen 256gb)'
    )
    customer_need_detail = models.TextField(
        blank=True,
        help_text='Mô tả chi tiết nhu cầu (ghi từ bot/agent)'
    )
    preferred_config = models.CharField(
        max_length=255, blank=True,
        help_text='Cấu hình mong muốn (256GB, màu đen...)'
    )
    preferred_storage = models.CharField(
        max_length=50, blank=True,
        help_text='Dung lượng mong muốn (128GB, 256GB, 512GB, 1TB)'
    )
    budget_min = models.DecimalField(
        max_digits=15, decimal_places=0, null=True, blank=True,
        help_text='Ngân sách tối thiểu (VNĐ)'
    )
    budget_max = models.DecimalField(
        max_digits=15, decimal_places=0, null=True, blank=True,
        help_text='Ngân sách tối đa (VNĐ)'
    )

    # === PIPELINE ===
    status = models.CharField(
        max_length=20, choices=STATUS_CHOICES, default='new',
        db_index=True,
    )
    priority = models.CharField(
        max_length=10, choices=PRIORITY_CHOICES, default='medium',
    )

    # === PHÂN CÔNG ===
    store = models.CharField(
        max_length=255, blank=True,
        help_text='Chi nhánh xử lý'
    )
    assigned_to = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True, blank=True,
        related_name='assigned_sales_leads',
        help_text='Nhân viên phụ trách'
    )

    # === KẾT QUẢ ===
    lost_reason = models.CharField(
        max_length=50, choices=LOST_REASON_CHOICES, blank=True,
    )
    lost_note = models.TextField(blank=True)
    deal_value = models.DecimalField(
        max_digits=15, decimal_places=0, null=True, blank=True,
        help_text='Giá trị đơn hàng khi chốt (VNĐ)'
    )

    # === THỜI GIAN ===
    next_follow_up = models.DateTimeField(
        null=True, blank=True,
        help_text='Lịch follow-up tiếp theo'
    )
    qualified_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text='Thời điểm lead được xác nhận đủ điều kiện chuyển sales'
    )
    first_human_touch_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text='Thời điểm sale/agent tương tác lần đầu với lead'
    )
    full_db_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text='Thời điểm lead đủ SĐT + nhu cầu + địa chỉ'
    )
    closed_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    # === NGUỒN ===
    source_channel = models.CharField(
        max_length=50, blank=True,
        help_text='Kênh tạo lead (facebook, zalo, walk_in)'
    )
    source_intent = models.CharField(
        max_length=100, blank=True,
        help_text='Intent từ Flowise (dat_coc, tu_van, sua_chua...)'
    )

    class Meta:
        db_table = 'core_sales_lead'
        ordering = ['-updated_at']
        verbose_name = 'Cơ hội bán hàng'
        verbose_name_plural = 'Cơ hội bán hàng'
        indexes = [
            models.Index(fields=['company', '-updated_at']),
            models.Index(fields=['company', 'status', '-updated_at']),
            models.Index(fields=['status', '-updated_at']),
            models.Index(fields=['need_type', 'status']),
            models.Index(fields=['assigned_to', 'status']),
            models.Index(fields=['-next_follow_up']),
            models.Index(fields=['customer', '-created_at']),
        ]

    def __str__(self):
        product_name = self.product_interest_text or (
            self.product.base_name if self.product else 'N/A'
        )
        return (
            f"{self.customer.name or self.customer.phone} - "
            f"{self.get_need_type_display()} - {product_name} "
            f"[{self.get_status_display()}]"
        )

    def save(self, *args, **kwargs):
        update_fields = kwargs.get('update_fields')
        extra_update_fields = []

        # Lưới an toàn tenant: lấy company từ Conversation, nếu không có thì từ
        # hồ sơ khách. Cùng cơ chế với Customer/Message trong core/models.py -
        # một lead không có company sẽ vô hình với mọi user thường
        # (scope_queryset fail-closed), nên phải tự điền khi biết được.
        if self.company_id is None:
            if self.conversation_id:
                from .models import Conversation

                self.company_id = (
                    Conversation.objects.filter(pk=self.conversation_id)
                    .values_list('company_id', flat=True)
                    .first()
                )
            if self.company_id is None and self.customer_id:
                self.company_id = (
                    SalesCustomer.objects.filter(pk=self.customer_id)
                    .values_list('company_id', flat=True)
                    .first()
                )
            if self.company_id is not None:
                extra_update_fields.append('company')

        # Keep KPI timestamps correct even when status is changed outside the
        # sales API, for example from Django admin/import tooling.
        if self.status in self.QUALIFIED_STATUS_VALUES and not self.qualified_at:
            self.qualified_at = timezone.now()
            extra_update_fields.append('qualified_at')
        if self.status in self.CLOSED_STATUS_VALUES and not self.closed_at:
            self.closed_at = timezone.now()
            extra_update_fields.append('closed_at')
        elif self.status not in self.CLOSED_STATUS_VALUES and self.closed_at:
            self.closed_at = None
            extra_update_fields.append('closed_at')

        if update_fields is not None and extra_update_fields:
            kwargs['update_fields'] = list(dict.fromkeys(list(update_fields) + extra_update_fields))

        super().save(*args, **kwargs)

    @property
    def is_open(self):
        return self.status not in ('won', 'lost', 'dormant')

    @property
    def days_open(self):
        end = self.closed_at or timezone.now()
        return (end - self.created_at).days

    @property
    def lead_score(self):
        """Lead scoring 0-100: càng cao = càng nóng, càng cần ưu tiên"""
        score = 0
        # Có tên + SĐT KH
        if self.customer.name:
            score += 10
        if self.customer.phone:
            score += 10
        # Biết ngân sách
        if self.budget_min or self.budget_max:
            score += 15
        # Biết SP quan tâm
        if self.product_interest_text or self.product:
            score += 10
        # Pipeline tiến triển
        status_scores = {
            'new': 5, 'contacted': 15, 'qualified': 25,
            'proposal': 35, 'negotiation': 45, 'deposit': 60,
        }
        score += status_scores.get(self.status, 0)
        # Ưu tiên
        if self.priority == 'urgent':
            score += 15
        elif self.priority == 'high':
            score += 10
        # Có follow-up = đang tracking
        if self.next_follow_up:
            score += 5
        # Penalty: quá lâu không cập nhật
        if self.days_open > 14:
            score -= 10
        elif self.days_open > 7:
            score -= 5
        return max(0, min(100, score))

    @property
    def temperature(self):
        """Phân loại: hot/warm/cold dựa trên lead_score"""
        s = self.lead_score
        if s >= 60:
            return 'hot'
        elif s >= 30:
            return 'warm'
        return 'cold'


class SalesActivity(models.Model):
    """
    Timeline hoạt động trong 1 lead.
    Ghi nhận mỗi tương tác: bot trả lời, agent gọi, gửi báo giá, đổi trạng thái...
    """

    TYPE_CHOICES = [
        # Tự động (bot/system)
        ('bot_reply', 'Bot trả lời'),
        ('intent_detected', 'Phát hiện nhu cầu'),
        ('phone_collected', 'Thu thập SĐT'),
        ('product_mentioned', 'KH nhắc sản phẩm'),
        ('handoff', 'Chuyển nhân viên'),
        ('status_change', 'Đổi trạng thái'),
        # Thủ công (agent)
        ('call_outbound', 'Gọi đi cho KH'),
        ('call_inbound', 'KH gọi đến'),
        ('message_sent', 'Nhắn tin cho KH'),
        ('quote_sent', 'Gửi báo giá'),
        ('follow_up', 'Follow-up'),
        ('meeting', 'Gặp mặt tại CH'),
        ('note', 'Ghi chú'),
    ]

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    lead = models.ForeignKey(
        SalesLead, on_delete=models.CASCADE,
        related_name='activities',
    )
    activity_type = models.CharField(max_length=30, choices=TYPE_CHOICES)
    description = models.TextField(blank=True, help_text='Nội dung chi tiết')
    performed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True, blank=True,
        help_text='Người thực hiện (null = system/bot)'
    )
    old_status = models.CharField(max_length=20, blank=True, help_text='Status trước khi đổi')
    new_status = models.CharField(max_length=20, blank=True, help_text='Status sau khi đổi')
    metadata = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'core_sales_activity'
        ordering = ['-created_at']
        verbose_name = 'Hoạt động sales'
        verbose_name_plural = 'Hoạt động sales'
        indexes = [
            models.Index(fields=['lead', '-created_at']),
        ]

    def __str__(self):
        return f"{self.get_activity_type_display()} - {self.created_at.strftime('%d/%m %H:%M')}"


class PriceQuote(models.Model):
    """
    Báo giá cho khách hàng trong 1 SalesLead.
    Lưu lại mỗi lần báo giá: giá niêm yết, giá KM, giá thu cũ, phụ phí...
    1 lead có thể có nhiều báo giá (báo lại khi có KM mới, đổi SP...).

    Giá tham khảo tự lấy từ ProductConfig.gia_ban (đã sync từ price_reference.json).
    """

    QUOTE_TYPE_CHOICES = [
        ('new', 'Mua mới'),
        ('trade_in', 'Thu cũ đổi mới'),
        ('repair', 'Sửa chữa'),
        ('accessory', 'Phụ kiện'),
        ('installment', 'Trả góp'),
    ]

    STATUS_CHOICES = [
        ('draft', 'Nháp'),
        ('sent', 'Đã gửi KH'),
        ('accepted', 'KH đồng ý'),
        ('rejected', 'KH từ chối'),
        ('expired', 'Hết hạn'),
    ]

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)

    # === LIÊN KẾT ===
    lead = models.ForeignKey(
        SalesLead, on_delete=models.CASCADE,
        related_name='price_quotes',
    )
    product = models.ForeignKey(
        'Product', on_delete=models.SET_NULL,
        null=True, blank=True,
        related_name='price_quotes',
        help_text='Sản phẩm báo giá'
    )
    product_config = models.ForeignKey(
        'ProductConfig', on_delete=models.SET_NULL,
        null=True, blank=True,
        related_name='price_quotes',
        help_text='Cấu hình cụ thể (256GB Đen, 512GB Trắng...)'
    )

    # === THÔNG TIN SẢN PHẨM (snapshot) ===
    product_name = models.CharField(
        max_length=500,
        help_text='Tên SP tại thời điểm báo giá'
    )
    product_config_text = models.CharField(
        max_length=255, blank=True,
        help_text='Cấu hình dạng text (256GB Titan Đen)'
    )

    # === GIÁ ===
    quote_type = models.CharField(
        max_length=20, choices=QUOTE_TYPE_CHOICES, default='new'
    )
    list_price = models.DecimalField(
        max_digits=15, decimal_places=0, null=True, blank=True,
        help_text='Giá niêm yết / giá gốc (VNĐ)'
    )
    discount_amount = models.DecimalField(
        max_digits=15, decimal_places=0, default=0,
        help_text='Giảm giá / Khuyến mãi (VNĐ)'
    )
    discount_note = models.CharField(
        max_length=255, blank=True,
        help_text='Lý do KM (KM tháng 3, giảm cho KH cũ...)'
    )
    trade_in_value = models.DecimalField(
        max_digits=15, decimal_places=0, default=0,
        help_text='Giá thu cũ máy KH (VNĐ)'
    )
    trade_in_device = models.CharField(
        max_length=255, blank=True,
        help_text='Máy cũ KH mang đến (Xiaomi 14 128GB...)'
    )
    extra_fee = models.DecimalField(
        max_digits=15, decimal_places=0, default=0,
        help_text='Phụ phí (dán kính, ốp, bảo hiểm...)'
    )
    extra_fee_note = models.CharField(
        max_length=255, blank=True,
        help_text='Chi tiết phụ phí'
    )
    final_price = models.DecimalField(
        max_digits=15, decimal_places=0,
        help_text='Giá cuối cùng KH cần trả (VNĐ)'
    )

    # === TRẢ GÓP ===
    installment_months = models.IntegerField(
        default=0,
        help_text='Số tháng trả góp (0 = trả thẳng)'
    )
    installment_monthly = models.DecimalField(
        max_digits=15, decimal_places=0, default=0,
        help_text='Số tiền trả mỗi tháng (VNĐ)'
    )
    installment_provider = models.CharField(
        max_length=100, blank=True,
        help_text='Đối tác trả góp (HD Saison, FE Credit, 0% qua thẻ...)'
    )

    # === TRẠNG THÁI ===
    status = models.CharField(
        max_length=20, choices=STATUS_CHOICES, default='draft',
    )
    valid_until = models.DateTimeField(
        null=True, blank=True,
        help_text='Báo giá có hiệu lực đến'
    )
    notes = models.TextField(blank=True, help_text='Ghi chú thêm')

    # === NGƯỜI TẠO ===
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True, blank=True,
        help_text='Agent/bot tạo báo giá'
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'core_price_quote'
        ordering = ['-created_at']
        verbose_name = 'Bao gia'
        verbose_name_plural = 'Bao gia'
        indexes = [
            models.Index(fields=['lead', '-created_at']),
            models.Index(fields=['status']),
        ]

    def __str__(self):
        return f"{self.product_name} - {self.final_price:,.0f}d [{self.get_status_display()}]"

    @property
    def discount_percent(self):
        """% giảm giá so với giá niêm yết"""
        if self.list_price and self.list_price > 0:
            return round((self.discount_amount / self.list_price) * 100, 1)
        return 0

    @property
    def customer_pays(self):
        """Số tiền KH thực trả = giá cuối - giá thu cũ"""
        return self.final_price - self.trade_in_value

    def calculate_final_price(self):
        """Tự tính final_price từ các thành phần"""
        base = self.list_price or 0
        self.final_price = base - self.discount_amount - self.trade_in_value + self.extra_fee
        return self.final_price


class SalesProductInterest(models.Model):
    """
    Bảng trung gian liên kết SalesCustomer ↔ Product/ProductConfig.
    Mỗi lần KH hỏi về 1 SP, tạo/cập nhật 1 record ở đây.
    """

    INTEREST_LEVEL_CHOICES = [
        ('browsing', 'Đang xem'),
        ('interested', 'Quan tâm'),
        ('considering', 'Đang cân nhắc'),
        ('intent_to_buy', 'Có ý định mua'),
        ('purchased', 'Đã mua'),
    ]

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)

    customer = models.ForeignKey(
        SalesCustomer,
        on_delete=models.CASCADE,
        related_name='product_interests',
        help_text='Khách hàng Sales'
    )
    product = models.ForeignKey(
        'core.Product',
        on_delete=models.CASCADE,
        related_name='sales_interests',
        help_text='Sản phẩm quan tâm'
    )
    config = models.ForeignKey(
        'core.ProductConfig',
        on_delete=models.SET_NULL,
        null=True, blank=True,
        related_name='sales_interests',
        help_text='Cấu hình cụ thể (VD: iPhone 16 PM 256GB Titan Đen)'
    )

    # === CHI TIẾT ===
    interest_level = models.CharField(
        max_length=20,
        choices=INTEREST_LEVEL_CHOICES,
        default='browsing',
        help_text='Mức độ quan tâm'
    )
    original_text = models.CharField(
        max_length=500, blank=True,
        help_text='Text gốc KH nói (VD: "ip 16 pro max đen 256")'
    )
    preferred_config_text = models.CharField(
        max_length=255, blank=True,
        help_text='Cấu hình mong muốn dạng text (256GB, Titan Đen...)'
    )
    preferred_storage = models.CharField(
        max_length=50, blank=True,
        help_text='Dung lượng mong muốn (128GB, 256GB, 512GB, 1TB)'
    )
    price_at_inquiry = models.DecimalField(
        max_digits=15, decimal_places=0, null=True, blank=True,
        help_text='Giá tại thời điểm hỏi (VNĐ)'
    )
    notes = models.TextField(blank=True, help_text='Ghi chú thêm')

    # === TIMESTAMPS ===
    first_asked_at = models.DateTimeField(
        default=timezone.now,
        help_text='Lần đầu hỏi về SP này'
    )
    last_asked_at = models.DateTimeField(
        default=timezone.now,
        help_text='Lần cuối hỏi về SP này'
    )
    ask_count = models.IntegerField(
        default=1,
        help_text='Số lần hỏi (càng nhiều = càng quan tâm)'
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'core_sales_product_interest'
        ordering = ['-last_asked_at']
        verbose_name = 'SP quan tâm (Sales)'
        verbose_name_plural = 'SP quan tâm (Sales)'
        unique_together = [['customer', 'product', 'config']]
        indexes = [
            models.Index(fields=['customer', '-last_asked_at']),
            models.Index(fields=['product']),
            models.Index(fields=['interest_level']),
        ]

    def __str__(self):
        config_txt = f" ({self.config.ten_san_pham})" if self.config else ""
        return f"{self.customer.name or self.customer.phone} → {self.product.base_name}{config_txt}"

    @property
    def product_name(self):
        return self.product.base_name if self.product else ''

    @property
    def config_name(self):
        return self.config.ten_san_pham if self.config else ''

    @property
    def config_price(self):
        """Giá hiện tại từ ProductConfig"""
        if self.config and self.config.gia_ban:
            return self.config.gia_ban
        return self.price_at_inquiry
