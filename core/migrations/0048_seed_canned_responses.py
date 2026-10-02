"""Mẫu câu trả lời nhanh dùng chung để nhân viên có thứ dùng ngay.

``company=None`` nghĩa là mẫu dùng chung, mọi công ty đều thấy. Công ty tự tạo
mẫu riêng từ khung chat (nút ⚡ -> "Lưu nội dung đang gõ thành mẫu").
"""
from django.db import migrations

SEEDS = [
    (
        'chao',
        'Chào khách',
        'Dạ em chào {ten_khach}, em có thể hỗ trợ gì cho mình ạ?',
        10,
    ),
    (
        'cho',
        'Xin khách chờ',
        'Dạ {ten_khach} chờ em một chút, em kiểm tra thông tin rồi báo lại mình ngay ạ.',
        20,
    ),
    (
        'sdt',
        'Xin số điện thoại',
        'Dạ {ten_khach} để lại số điện thoại giúp em, em gọi lại tư vấn chi tiết hơn ạ.',
        30,
    ),
    (
        'diachi',
        'Xin địa chỉ giao hàng',
        'Dạ mình cho em xin họ tên, số điện thoại và địa chỉ nhận hàng để em lên đơn ạ.',
        40,
    ),
    (
        'giaohang',
        'Thông tin giao hàng',
        'Dạ đơn của mình sẽ được giao trong 1-2 ngày làm việc, bên em gửi mã vận đơn '
        'ngay khi đóng gói xong ạ.',
        50,
    ),
    (
        'camon',
        'Cảm ơn - chốt hội thoại',
        'Dạ em cảm ơn {ten_khach} đã tin tưởng ạ. Có gì cần hỗ trợ thêm mình nhắn em '
        'bất cứ lúc nào nhé!',
        60,
    ),
]


def seed(apps, schema_editor):
    CannedResponse = apps.get_model('core', 'CannedResponse')
    for shortcut, title, content, sort_order in SEEDS:
        CannedResponse.objects.get_or_create(
            company=None,
            shortcut=shortcut,
            defaults={
                'title': title,
                'content': content,
                'sort_order': sort_order,
                'is_active': True,
            },
        )


def unseed(apps, schema_editor):
    CannedResponse = apps.get_model('core', 'CannedResponse')
    CannedResponse.objects.filter(
        company=None,
        shortcut__in=[shortcut for shortcut, _, _, _ in SEEDS],
    ).delete()


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0047_cannedresponse'),
    ]

    operations = [
        migrations.RunPython(seed, unseed),
    ]
