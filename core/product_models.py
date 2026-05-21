"""
Product Models for Core app
Quản lý sản phẩm, cấu hình và thông số kỹ thuật để liên kết với Customer
"""
import uuid
from django.db import models
from django.utils import timezone


class TimeStampedModel(models.Model):
    """Abstract model với timestamps tự động"""
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        abstract = True


class Product(TimeStampedModel):
    """
    Sản phẩm chính - lưu thông tin cơ bản của sản phẩm
    """
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    base_name = models.CharField(
        max_length=500, 
        unique=True,
        help_text='Tên sản phẩm gốc (ví dụ: iPhone 15 Pro Max)'
    )
    brand = models.CharField(
        max_length=100, 
        blank=True,
        help_text='Thương hiệu (Apple, Samsung, Xiaomi...)'
    )
    category = models.CharField(
        max_length=100, 
        blank=True,
        help_text='Danh mục sản phẩm (Điện thoại, Tablet...)'
    )
    url = models.URLField(blank=True, null=True, help_text='Link đến trang sản phẩm')
    image_urls = models.JSONField(
        blank=True, 
        null=True,
        help_text='Danh sách URL hình ảnh sản phẩm'
    )
    fetched_at = models.DateTimeField(blank=True, null=True)
    is_active = models.BooleanField(default=True, help_text='Sản phẩm có đang kinh doanh không')

    class Meta:
        db_table = "core_products"
        verbose_name = "Sản phẩm"
        verbose_name_plural = "Sản phẩm"
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=["base_name"], name="idx_core_product_base_name"),
            models.Index(fields=["brand"], name="idx_core_product_brand"),
            models.Index(fields=["is_active"], name="idx_core_product_active"),
        ]

    def __str__(self):
        return self.base_name


class ProductConfig(TimeStampedModel):
    """
    Cấu hình sản phẩm - lưu thông tin về các phiên bản cấu hình
    Ví dụ: iPhone 15 Pro Max 256GB, iPhone 15 Pro Max 512GB
    """
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    product = models.ForeignKey(
        Product, 
        on_delete=models.SET_NULL, 
        related_name="configs", 
        null=True, 
        blank=True,
        help_text='Sản phẩm gốc'
    )
    ten_san_pham = models.CharField(
        max_length=500, 
        unique=True,
        help_text='Tên đầy đủ của cấu hình (VD: iPhone 15 Pro Max 256GB Titan Đen)'
    )
    cau_hinh = models.TextField(
        help_text='Chi tiết cấu hình (RAM, ROM, màu sắc...)'
    )
    ma_hang_hoa = models.CharField(
        max_length=100, 
        blank=True,
        db_index=True,
        help_text='Mã hàng hóa/SKU'
    )
    gia_ban = models.DecimalField(
        max_digits=15, 
        decimal_places=0, 
        blank=True, 
        null=True,
        help_text='Giá bán (VNĐ)'
    )
    gia_text = models.CharField(
        max_length=100, 
        blank=True,
        help_text='Giá dạng text (Liên hệ, Hết hàng...)'
    )
    is_available = models.BooleanField(default=True, help_text='Còn hàng hay không')

    class Meta:
        db_table = "core_product_configs"
        verbose_name = "Cấu hình sản phẩm"
        verbose_name_plural = "Cấu hình sản phẩm"
        ordering = ['product', 'ten_san_pham']
        indexes = [
            models.Index(fields=["product"], name="idx_core_config_product"),
            models.Index(fields=["ten_san_pham"], name="idx_core_config_ten_sp"),
            models.Index(fields=["ma_hang_hoa"], name="idx_core_config_sku"),
        ]

    def __str__(self):
        return self.ten_san_pham
    
    def get_price_display(self):
        """Hiển thị giá dạng đẹp"""
        if self.gia_text:
            return self.gia_text
        if self.gia_ban:
            return f"{self.gia_ban:,.0f} đ".replace(",", ".")
        return "Liên hệ"


class ProductSpec(TimeStampedModel):
    """
    Thông số kỹ thuật sản phẩm - lưu thông tin chi tiết specs
    """
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    product = models.OneToOneField(
        Product, 
        on_delete=models.CASCADE, 
        related_name="spec",
        help_text='Sản phẩm'
    )
    
    # Thông số màn hình
    man_hinh = models.TextField(
        blank=True, 
        null=True,
        help_text='Thông số màn hình (kích thước, loại panel, độ phân giải...)'
    )
    
    # Thông số chip
    chip = models.TextField(
        blank=True, 
        null=True,
        help_text='Chipset (SoC)'
    )
    chip_ranking = models.CharField(
        max_length=100, 
        blank=True, 
        null=True,
        help_text='Xếp hạng hiệu năng chip (AnTuTu ranking)'
    )
    
    # RAM & ROM
    ram = models.CharField(
        max_length=100, 
        blank=True, 
        null=True,
        help_text='Dung lượng RAM'
    )
    rom_specs = models.CharField(
        max_length=100, 
        blank=True, 
        null=True,
        help_text='Dung lượng bộ nhớ trong'
    )
    
    # Camera
    camera_truoc = models.TextField(
        blank=True, 
        null=True,
        help_text='Thông số camera trước'
    )
    camera_sau = models.TextField(
        blank=True, 
        null=True,
        help_text='Thông số camera sau'
    )
    camera_ranking = models.FloatField(
        blank=True, 
        null=True,
        help_text='Xếp hạng camera (DxOMark ranking)'
    )
    
    # Pin & Sạc
    pin = models.TextField(
        blank=True, 
        null=True,
        help_text='Thông số pin và sạc'
    )
    
    # Thông số khác
    ket_noi = models.TextField(
        blank=True, 
        null=True,
        help_text='Kết nối (5G, WiFi, Bluetooth...)'
    )
    tinh_nang_dac_biet = models.TextField(
        blank=True, 
        null=True,
        help_text='Tính năng đặc biệt (IP68, Face ID...)'
    )
    thong_so_khac = models.JSONField(
        blank=True, 
        null=True,
        help_text='Các thông số khác dạng JSON'
    )

    class Meta:
        db_table = "core_product_specs"
        verbose_name = "Thông số kỹ thuật"
        verbose_name_plural = "Thông số kỹ thuật"
        indexes = [
            models.Index(fields=["product"], name="idx_core_specs_product"),
            models.Index(fields=["chip_ranking"], name="idx_core_specs_chip_rank"),
            models.Index(fields=["camera_ranking"], name="idx_core_specs_cam_rank"),
        ]

    def __str__(self):
        return f"Specs({self.product})"
    
    def get_performance_tier(self):
        """
        Phân loại hiệu năng dựa trên chip ranking
        Returns: 'flagship', 'high-end', 'mid-range', 'budget', 'entry-level'
        """
        if not self.chip_ranking:
            return 'unknown'
        
        try:
            ranking = int(self.chip_ranking)
        except ValueError:
            return 'unknown'
        
        if ranking <= 15:
            return 'flagship'
        elif ranking <= 40:
            return 'high-end'
        elif ranking <= 90:
            return 'mid-range'
        elif ranking <= 140:
            return 'budget'
        else:
            return 'entry-level'


class CustomerProductInterest(TimeStampedModel):
    """
    Bảng trung gian liên kết Customer và Product
    Lưu thông tin về sản phẩm khách hàng quan tâm
    """
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    
    # Sẽ được liên kết với Customer từ core/models.py
    customer = models.ForeignKey(
        'core.Customer',
        on_delete=models.CASCADE,
        related_name='product_interests',
        help_text='Khách hàng'
    )
    product = models.ForeignKey(
        Product,
        on_delete=models.CASCADE,
        related_name='customer_interests',
        help_text='Sản phẩm quan tâm'
    )
    
    # Thông tin bổ sung
    INTEREST_LEVEL_CHOICES = [
        ('browsing', 'Đang xem'),
        ('interested', 'Quan tâm'),
        ('considering', 'Đang cân nhắc'),
        ('intent_to_buy', 'Có ý định mua'),
        ('purchased', 'Đã mua'),
    ]
    
    interest_level = models.CharField(
        max_length=20,
        choices=INTEREST_LEVEL_CHOICES,
        default='browsing',
        help_text='Mức độ quan tâm'
    )
    
    config_interested = models.ForeignKey(
        ProductConfig,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='customer_interests',
        help_text='Cấu hình cụ thể quan tâm'
    )
    
    price_range_min = models.DecimalField(
        max_digits=15,
        decimal_places=0,
        blank=True,
        null=True,
        help_text='Khoảng giá mong muốn (min)'
    )
    price_range_max = models.DecimalField(
        max_digits=15,
        decimal_places=0,
        blank=True,
        null=True,
        help_text='Khoảng giá mong muốn (max)'
    )
    
    notes = models.TextField(
        blank=True,
        help_text='Ghi chú về nhu cầu khách hàng với sản phẩm này'
    )
    
    mentioned_at = models.DateTimeField(
        default=timezone.now,
        help_text='Thời điểm khách hàng nhắc đến sản phẩm'
    )
    
    class Meta:
        db_table = "core_customer_product_interests"
        verbose_name = "Sản phẩm quan tâm"
        verbose_name_plural = "Sản phẩm quan tâm"
        unique_together = [['customer', 'product']]
        ordering = ['-mentioned_at']
        indexes = [
            models.Index(fields=['customer'], name='idx_cpi_customer'),
            models.Index(fields=['product'], name='idx_cpi_product'),
            models.Index(fields=['interest_level'], name='idx_cpi_interest_level'),
            models.Index(fields=['-mentioned_at'], name='idx_cpi_mentioned_at'),
        ]
    
    def __str__(self):
        return f"{self.customer} → {self.product} ({self.get_interest_level_display()})"


class ReferencePrice(TimeStampedModel):
    """
    Bảng giá tham khảo — import từ CSV.
    Dùng để đối chiếu nhu cầu khách hàng với ngân sách.
    """
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    brand = models.CharField(
        max_length=100, db_index=True,
        help_text='Thương hiệu (iPhone, Samsung, Xiaomi...)'
    )
    model_name = models.CharField(
        max_length=500, db_index=True,
        help_text='Tên model (iPhone 16 Pro Max, Samsung Galaxy S25 Ultra...)'
    )
    rom = models.CharField(
        max_length=50,
        help_text='Dung lượng bộ nhớ (64GB, 128GB, 8-256GB...)'
    )
    price = models.DecimalField(
        max_digits=15, decimal_places=0,
        help_text='Giá bán (VNĐ)'
    )

    class Meta:
        db_table = "core_reference_prices"
        verbose_name = "Giá tham khảo"
        verbose_name_plural = "Giá tham khảo"
        unique_together = [['model_name', 'rom']]
        ordering = ['brand', 'model_name', 'price']
        indexes = [
            models.Index(fields=["brand"], name="idx_refprice_brand"),
            models.Index(fields=["model_name"], name="idx_refprice_model"),
            models.Index(fields=["price"], name="idx_refprice_price"),
        ]

    def __str__(self):
        return f"{self.model_name} {self.rom} — {self.price:,.0f}đ"

    def get_price_display(self):
        return f"{self.price:,.0f}".replace(",", ".") + " VNĐ"
