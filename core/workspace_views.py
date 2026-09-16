"""
Đổi workspace đang xem.

Phạm vi dữ liệu trước đây được quyết định ngầm trong ``company_scope`` và
không hiện ở đâu trên giao diện. Hệ quả thực tế: một superuser có đúng một
``UserRole`` trỏ vào không gian cá nhân rỗng sẽ thấy mọi trang trống mà không
có cách nào biết mình đang đứng ở đâu. Module này đưa lựa chọn đó thành một
hành động rõ ràng, có kiểm tra quyền.
"""
import logging

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_http_methods

from .admin_models import Company
from .company_scope import ALL_COMPANIES, set_active_company

logger = logging.getLogger(__name__)


def safe_next(request, fallback='/'):
    """Đích chuyển hướng sau khi đổi workspace, chỉ nhận URL nội bộ."""
    candidate = (
        (request.POST.get('next') or '').strip()
        or (request.META.get('HTTP_REFERER') or '').strip()
    )
    if candidate and url_has_allowed_host_and_scheme(
        candidate,
        allowed_hosts={request.get_host()},
        require_https=request.is_secure(),
    ):
        return candidate
    return fallback


@login_required
@require_http_methods(["POST"])
def workspace_switch(request):
    """
    Đổi workspace đang xem.

    ``company`` là UUID công ty, hoặc ``__all__`` để xem toàn hệ thống (chỉ
    superuser). Không có quyền thì báo lỗi rõ chứ không im lặng giữ nguyên —
    người dùng tưởng đã đổi rồi đọc nhầm dữ liệu là kiểu lỗi tệ nhất ở đây.
    """
    selected = (request.POST.get('company') or '').strip()
    target = safe_next(request)

    if selected == ALL_COMPANIES:
        if set_active_company(request, None):
            messages.success(request, 'Đang xem dữ liệu của tất cả công ty.')
        else:
            messages.error(request, 'Chỉ quản trị hệ thống mới xem được tất cả công ty.')
        return redirect(target)

    if not selected:
        messages.error(request, 'Chưa chọn workspace nào.')
        return redirect(target)

    # ``selected`` đến từ form nên có thể không phải UUID; tra hỏng phải ra 404
    # chứ không phải 500.
    try:
        company = get_object_or_404(Company, pk=selected, is_active=True)
    except (ValidationError, ValueError):
        raise Http404('Không tìm thấy workspace')
    if set_active_company(request, company):
        messages.success(request, f'Đang xem workspace {company.name}.')
    else:
        logger.warning(
            'Từ chối đổi workspace user=%s company=%s',
            getattr(request.user, 'username', 'anonymous'),
            company.pk,
        )
        messages.error(request, f'Bạn không có quyền truy cập workspace {company.name}.')
    return redirect(target)
