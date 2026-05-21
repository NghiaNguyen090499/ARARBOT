# Generated migration to create default labels

from django.db import migrations


def create_default_labels(apps, schema_editor):
    """Tạo các label mặc định với từ khóa phân loại"""
    Label = apps.get_model('core', 'Label')
    
    default_labels = [
        {
            'name': 'mua hàng',
            'keywords': ['mua', 'muốn mua', 'cần mua', 'tìm mua', 'mua hàng', 'đặt mua', 'muốn đặt', 'cần đặt', 'mua sản phẩm', 'mua máy', 'mua điện thoại'],
            'description': 'Khách hàng có nhu cầu mua sản phẩm',
            'priority': 10,
            'is_active': True,
        },
        {
            'name': 'sửa chữa',
            'keywords': ['sửa', 'sửa chữa', 'bị hỏng', 'hư', 'lỗi', 'cần sửa', 'sửa máy', 'sửa điện thoại', 'hỏng', 'bị lỗi', 'cần sửa chữa', 'sửa giúp'],
            'description': 'Khách hàng cần sửa chữa sản phẩm',
            'priority': 9,
            'is_active': True,
        },
        {
            'name': 'bảo hành',
            'keywords': ['bảo hành', 'đổi', 'đổi máy', 'warranty', 'đổi hàng', 'bảo hành máy', 'đổi sản phẩm', 'đổi lại', 'bảo hành sản phẩm'],
            'description': 'Khách hàng yêu cầu bảo hành hoặc đổi sản phẩm',
            'priority': 8,
            'is_active': True,
        },
        {
            'name': 'tồn kho',
            'keywords': ['tồn kho', 'còn hàng', 'có hàng không', 'còn không', 'có sẵn', 'còn bán', 'có hàng', 'còn sản phẩm', 'còn máy không'],
            'description': 'Khách hàng hỏi về tình trạng tồn kho',
            'priority': 7,
            'is_active': True,
        },
        {
            'name': 'giá',
            'keywords': ['giá', 'giá bao nhiêu', 'giá cả', 'giá tiền', 'bao nhiêu tiền', 'giá bán', 'giá thế nào', 'giá như thế nào', 'giá bao nhiêu tiền'],
            'description': 'Khách hàng hỏi về giá sản phẩm',
            'priority': 6,
            'is_active': True,
        },
        {
            'name': 'thông tin',
            'keywords': ['thông tin', 'chi tiết', 'spec', 'thông số', 'cấu hình', 'tính năng', 'giới thiệu', 'mô tả', 'thông tin sản phẩm'],
            'description': 'Khách hàng yêu cầu thông tin về sản phẩm',
            'priority': 5,
            'is_active': True,
        },
        {
            'name': 'đặt lịch',
            'keywords': ['đặt lịch', 'hẹn', 'hẹn lịch', 'đặt hẹn', 'lịch hẹn', 'đặt lịch hẹn', 'hẹn gặp', 'đặt lịch đến', 'lịch đến cửa hàng'],
            'description': 'Khách hàng muốn đặt lịch hẹn',
            'priority': 4,
            'is_active': True,
        },
        {
            'name': 'giao hàng',
            'keywords': ['giao hàng', 'ship', 'vận chuyển', 'giao đến', 'shipping', 'delivery', 'giao hàng tận nơi', 'có giao hàng không'],
            'description': 'Khách hàng hỏi về dịch vụ giao hàng',
            'priority': 4,
            'is_active': True,
        },
        {
            'name': 'thanh toán',
            'keywords': ['thanh toán', 'trả tiền', 'payment', 'pay', 'trả góp', 'trả chậm', 'cách thanh toán', 'hình thức thanh toán', 'thanh toán như thế nào'],
            'description': 'Khách hàng hỏi về phương thức thanh toán',
            'priority': 4,
            'is_active': True,
        },
        {
            'name': 'tư vấn',
            'keywords': ['tư vấn', 'tư vấn giúp', 'cần tư vấn', 'tư vấn sản phẩm', 'tư vấn cho tôi', 'tư vấn giúp em', 'tư vấn giúp mình'],
            'description': 'Khách hàng cần tư vấn',
            'priority': 4,
            'is_active': True,
        },
        {
            'name': 'so sánh',
            'keywords': ['so sánh', 'khác nhau', 'khác biệt', 'so sánh với', 'so với', 'khác gì', 'giống nhau', 'khác nhau như thế nào'],
            'description': 'Khách hàng muốn so sánh sản phẩm',
            'priority': 3,
            'is_active': True,
        },
        {
            'name': 'khuyến mãi',
            'keywords': ['khuyến mãi', 'giảm giá', 'sale', 'promotion', 'ưu đãi', 'discount', 'giảm', 'khuyến mại', 'có khuyến mãi không'],
            'description': 'Khách hàng hỏi về chương trình khuyến mãi',
            'priority': 3,
            'is_active': True,
        },
        {
            'name': 'khiếu nại',
            'keywords': ['khiếu nại', 'phàn nàn', 'không hài lòng', 'thất vọng', 'tệ', 'tồi', 'không tốt', 'có vấn đề', 'lỗi', 'sai'],
            'description': 'Khách hàng khiếu nại hoặc phàn nàn',
            'priority': 2,
            'is_active': True,
        },
        {
            'name': 'phụ kiện',
            'keywords': ['phụ kiện', 'ốp lưng', 'sạc', 'cáp', 'tai nghe', 'pin dự phòng', 'dán màn hình', 'bao da', 'case'],
            'description': 'Khách hàng hỏi về phụ kiện',
            'priority': 3,
            'is_active': True,
        },
        {
            'name': 'màu sắc',
            'keywords': ['màu', 'màu sắc', 'có màu gì', 'màu nào', 'màu gì', 'có màu', 'màu đẹp', 'màu nào đẹp'],
            'description': 'Khách hàng hỏi về màu sắc sản phẩm',
            'priority': 2,
            'is_active': True,
        },
    ]
    
    for label_data in default_labels:
        Label.objects.get_or_create(
            name=label_data['name'],
            defaults={
                'keywords': label_data['keywords'],
                'description': label_data['description'],
                'priority': label_data['priority'],
                'is_active': label_data['is_active'],
            }
        )


def reverse_create_default_labels(apps, schema_editor):
    """Xóa các label mặc định"""
    Label = apps.get_model('core', 'Label')
    default_names = [
        'mua hàng', 'sửa chữa', 'bảo hành', 'tồn kho', 'giá', 'thông tin',
        'đặt lịch', 'giao hàng', 'thanh toán', 'tư vấn', 'so sánh', 'khuyến mãi',
        'khiếu nại', 'phụ kiện', 'màu sắc'
    ]
    Label.objects.filter(name__in=default_names).delete()


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0006_label'),
    ]

    operations = [
        migrations.RunPython(create_default_labels, reverse_create_default_labels),
    ]

