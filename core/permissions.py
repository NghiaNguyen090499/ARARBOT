"""Write-permission helper for the Sales module.

Tenant isolation itself lives in ``core.company_scope`` - that is the project's
one scoping layer and the sales views use it like every other operational view
(``@company_required`` + ``scope_queryset`` + ``assert_company_object``).

The only thing missing there for sales is a *write* gate. ``can_manage_company``
is deliberately admin/manager-only because it guards bot and automation config;
sales writes are the daily job of an ``agent``, so they need their own rule:
everyone except ``viewer``.
"""
import logging

from django.http import JsonResponse

from .company_scope import request_scope

logger = logging.getLogger(__name__)

SALES_WRITE_ROLES = ('admin', 'manager', 'agent')

NO_WRITE_MESSAGE = (
    'Bạn chỉ có quyền xem dữ liệu Sales. Liên hệ quản trị viên workspace '
    'nếu cần quyền thao tác.'
)


def can_write_sales(user, company):
    """Whether ``user`` may create/update sales data in ``company``."""
    if not user or not getattr(user, 'is_authenticated', False):
        return False
    if user.is_superuser:
        return True
    if company is None:
        return False

    from core.admin_models import UserRole

    return UserRole.objects.filter(
        user=user,
        company=company,
        is_active=True,
        role__in=SALES_WRITE_ROLES,
    ).exists()


def require_sales_write(request):
    """Return a 403 ``JsonResponse`` if the user may not write, else ``None``.

    Mirrors ``core.company_scope.require_manage_company`` so callers read the
    same way across the codebase.
    """
    company, _ = request_scope(request)
    if can_write_sales(request.user, company):
        return None
    logger.warning(
        'Sales write denied user=%s path=%s company=%s',
        getattr(request.user, 'username', 'anonymous'),
        request.path,
        getattr(company, 'code', None),
    )
    return JsonResponse({'ok': False, 'error': NO_WRITE_MESSAGE}, status=403)
