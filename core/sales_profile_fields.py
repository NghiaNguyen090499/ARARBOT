"""
Bộ trường hồ sơ khách, thay đổi theo ngành của công ty.

Trang chi tiết KH Sales được viết cho một cửa hàng điện thoại: "Cấu hình mong
muốn" liệt kê màn hình/chip/RAM/camera, "Dung lượng mong muốn", "Giá tham
khảo" theo từng mức ROM, "Cửa hàng ưa thích" đổ ra danh sách chi nhánh
MobileCity. Với một trung tâm phục hồi chấn thương, toàn bộ nhóm đó vừa vô
nghĩa vừa luôn rỗng — người dùng phải đọc qua một bức tường dấu gạch ngang mới
tới được thông tin thật.

``Company.industry`` đã tồn tại sẵn (khớp file trong ``core/industry_packs/``),
nên chỉ cần tra từ vựng theo nó thay vì hard-code tiếng của một ngành.
"""

DEFAULT_VOCABULARY = {
    'interest_label': 'Quan tâm mới nhất',
    'interest_section': 'Nội dung khách quan tâm',
    'branch_label': 'Cơ sở ưa thích',
    'lead_product_label': 'Nội dung quan tâm',
    'lead_product_placeholder': 'VD: gói dịch vụ khách đang hỏi',
    # Nhóm trường riêng của bán lẻ thiết bị: thông số máy, dung lượng, bảng giá
    # theo ROM. Chỉ bật cho ngành thực sự dùng tới.
    'show_device_specs': False,
    'lead_need_types': None,  # None = dùng toàn bộ NEED_TYPE_CHOICES của model
}

SERVICE_NEED_TYPES = (
    ('inquiry', 'Tư vấn / hỏi giá'),
    ('buy_new', 'Đăng ký dịch vụ'),
    ('other', 'Khác'),
)

INDUSTRY_VOCABULARY = {
    'mobile_retail': {
        'interest_label': 'SP quan tâm mới nhất',
        'interest_section': 'Sản phẩm quan tâm',
        'branch_label': 'Cửa hàng ưa thích',
        'lead_product_label': 'Sản phẩm quan tâm',
        'lead_product_placeholder': 'VD: iPhone 16 Pro Max 256GB',
        'show_device_specs': True,
    },
    'healthcare': {
        'interest_label': 'Dịch vụ quan tâm',
        'interest_section': 'Dịch vụ khách quan tâm',
        'branch_label': 'Cơ sở ưa thích',
        'lead_product_label': 'Dịch vụ quan tâm',
        'lead_product_placeholder': 'VD: Phục hồi chức năng sau mổ dây chằng',
        'lead_need_types': (
            ('inquiry', 'Tư vấn / hỏi chi phí'),
            ('buy_new', 'Đặt lịch khám'),
            ('other', 'Khác'),
        ),
    },
    'beauty_spa': {
        'interest_label': 'Dịch vụ quan tâm',
        'interest_section': 'Dịch vụ khách quan tâm',
        'branch_label': 'Chi nhánh ưa thích',
        'lead_product_label': 'Dịch vụ quan tâm',
        'lead_product_placeholder': 'VD: Liệu trình chăm sóc da 10 buổi',
        'lead_need_types': (
            ('inquiry', 'Tư vấn / hỏi giá'),
            ('buy_new', 'Đặt lịch'),
            ('other', 'Khác'),
        ),
    },
    'restaurant': {
        'interest_label': 'Món / combo quan tâm',
        'interest_section': 'Món khách quan tâm',
        'branch_label': 'Chi nhánh ưa thích',
        'lead_product_label': 'Món / combo',
        'lead_product_placeholder': 'VD: Combo lẩu 4 người',
        'lead_need_types': (
            ('inquiry', 'Hỏi menu / giá'),
            ('buy_new', 'Đặt bàn / đặt món'),
            ('other', 'Khác'),
        ),
    },
    'education': {
        'interest_label': 'Khoá học quan tâm',
        'interest_section': 'Khoá học khách quan tâm',
        'branch_label': 'Cơ sở ưa thích',
        'lead_product_label': 'Khoá học',
        'lead_product_placeholder': 'VD: IELTS 6.5 cấp tốc',
        'lead_need_types': SERVICE_NEED_TYPES,
    },
    'real_estate': {
        'interest_label': 'Bất động sản quan tâm',
        'interest_section': 'Bất động sản khách quan tâm',
        'branch_label': 'Khu vực quan tâm',
        'lead_product_label': 'Bất động sản',
        'lead_product_placeholder': 'VD: Căn 2PN toà S2 Vinhomes',
    },
    'travel_hotel': {
        'interest_label': 'Tour / phòng quan tâm',
        'interest_section': 'Tour & phòng khách quan tâm',
        'branch_label': 'Điểm đến ưa thích',
        'lead_product_label': 'Tour / phòng',
        'lead_product_placeholder': 'VD: Tour Đà Nẵng 3N2Đ',
    },
    'fashion': {
        'interest_label': 'Sản phẩm quan tâm',
        'interest_section': 'Sản phẩm khách quan tâm',
        'branch_label': 'Cửa hàng ưa thích',
        'lead_product_label': 'Sản phẩm quan tâm',
        'lead_product_placeholder': 'VD: Áo khoác dạ size M',
    },
    'repair_service': {
        'interest_label': 'Dịch vụ sửa chữa',
        'interest_section': 'Dịch vụ khách cần',
        'branch_label': 'Cơ sở ưa thích',
        'lead_product_label': 'Thiết bị / dịch vụ',
        'lead_product_placeholder': 'VD: Thay màn hình iPhone 13',
    },
}


def vocabulary_for(company):
    """Từ vựng hồ sơ khách của một công ty; ngành lạ thì dùng bản mặc định."""
    vocab = dict(DEFAULT_VOCABULARY)
    industry = (getattr(company, 'industry', '') or '').strip()
    vocab.update(INDUSTRY_VOCABULARY.get(industry, {}))
    vocab['industry'] = industry
    return vocab


def _money(value):
    if value in (None, ''):
        return ''
    try:
        return f'{int(value):,}đ'.replace(',', '.')
    except (TypeError, ValueError):
        return str(value)


def _budget_range(customer):
    """Ngân sách gộp thành một dòng: hai ô riêng gần như luôn rỗng cả hai."""
    low = _money(customer.budget_min)
    high = _money(customer.budget_max)
    if low and high:
        return f'{low} – {high}'
    if low:
        return f'từ {low}'
    if high:
        return f'đến {high}'
    return ''


def _local_time(value):
    """Mốc thời gian theo múi giờ đang cấu hình, hoặc '' nếu chưa có."""
    if not value:
        return ''
    from django.utils import timezone

    return timezone.localtime(value).strftime('%d/%m/%Y %H:%M')


def _choice_display(customer, field):
    """Nhãn hiển thị của một trường có choices, hoặc chính giá trị thô."""
    getter = getattr(customer, f'get_{field}_display', None)
    if callable(getter):
        return getter() or ''
    return getattr(customer, field, '') or ''


def profile_fields(customer, vocab):
    """
    Các ô thông tin đơn giản của hồ sơ, theo thứ tự hiển thị.

    Mỗi ô là ``{'label', 'value', 'empty'}``. Ô rỗng vẫn được trả về để giao
    diện đếm và cho người dùng bật xem — ẩn hẳn sẽ khiến không ai biết hệ thống
    có theo dõi trường đó hay không.
    """
    fields = [
        ('Họ tên', customer.name),
        ('Số điện thoại', customer.phone),
        ('Email', customer.email),
        ('Nguồn', _choice_display(customer, 'source')),
        (vocab['interest_label'], customer.product_interest_latest),
    ]

    if vocab['show_device_specs']:
        fields.append(('Dung lượng mong muốn', customer.preferred_storage))

    fields.extend([
        ('Ngân sách', _budget_range(customer)),
        ('Nhu cầu mới nhất', _choice_display(customer, 'need_type_latest')),
        ('Intent mới nhất', customer.intent_latest),
        (vocab['branch_label'], _choice_display(customer, 'preferred_store')),
        ('Liên hệ gần nhất', _local_time(customer.last_contact_at)),
        ('Ghi chú', customer.notes),
    ])

    return [
        {'label': label, 'value': value or '', 'empty': not value}
        for label, value in fields
    ]
