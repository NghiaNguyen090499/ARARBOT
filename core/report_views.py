"""
Báo cáo tĩnh chia sẻ được bằng đường dẫn.

Những trang này tồn tại để gửi cho người ngoài hệ thống — ban lãnh đạo, đối tác —
nên chúng **không yêu cầu đăng nhập**. Bù lại chúng bị chặn khỏi mọi công cụ tìm
kiếm ở ba lớp: thẻ meta trong template, ``X-Robots-Tag`` do
``core.middleware.NoIndexMiddleware`` gắn theo tiền tố ``/bao_cao_``, và dòng
``Disallow`` trong ``robots.txt``.

Ai có đường dẫn thì đọc được. Nội dung vì vậy chỉ chứa số liệu tổng hợp — không
tên khách, không số điện thoại, không nội dung hội thoại. Muốn siết hơn thì gắn
``@login_required``, nhưng khi đó người nhận phải có tài khoản.
"""
from django.shortcuts import render
from django.views.decorators.http import require_http_methods


@require_http_methods(["GET", "HEAD"])
def bao_cao_2026_0907(request):
    """Đánh giá hiệu năng trợ lý AI IRC, kỳ đo 29/08 – 07/09/2026."""
    return render(request, 'core/reports/bao_cao_2026_0907.html')


@require_http_methods(["GET", "HEAD"])
def bao_cao_2026_0907_don_gian(request):
    """Bản tóm tắt cùng kỳ đo, viết cho người không làm kỹ thuật."""
    return render(request, 'core/reports/bao_cao_2026_0907_don_gian.html')
