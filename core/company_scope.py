"""
Ranh giới dữ liệu giữa các công ty (multi-tenant scoping).

Mọi view đọc dữ liệu vận hành phải làm hai việc:

1. Gắn ``@company_required`` — chặn user chưa được gán vào công ty nào.
2. Lọc queryset qua ``scope_queryset()`` thay vì gọi ``Model.objects.all()``.

``scope_queryset()`` fail-closed: nếu view quên gắn decorator hoặc user không
thuộc công ty nào, nó trả về queryset rỗng thay vì toàn bộ dữ liệu. Quên một
bước sẽ làm mất dữ liệu trên UI (dễ phát hiện) chứ không rò dữ liệu chéo công
ty (khó phát hiện).
"""
import logging
from functools import wraps

from django.contrib import messages
from django.http import JsonResponse
from django.shortcuts import redirect
from django.urls import reverse

logger = logging.getLogger(__name__)

ACTIVE_COMPANY_SESSION_KEY = 'active_company_id'
# Giá trị session nghĩa là "xem toàn hệ thống". Chỉ superuser đặt được.
ALL_COMPANIES = '__all__'
NO_COMPANY_MESSAGE = (
    'Không thể khởi tạo không gian làm việc cho tài khoản này. '
    'Vui lòng kiểm tra email hoặc trạng thái truy cập.'
)
SELECT_COMPANY_MESSAGE = 'Vui lòng chọn workspace để tiếp tục.'


def set_active_company(request, company):
    """
    Ghi workspace đang thao tác vào session.

    ``company=None`` nghĩa là "xem tất cả công ty" và chỉ superuser chọn được.
    Superuser có thể mở mọi công ty đang hoạt động. User thường chỉ mở được
    công ty mà họ có ``UserRole`` active, tránh sửa session thủ công để truy
    cập chéo tenant.
    """
    user = getattr(request, 'user', None)
    if not user or not getattr(user, 'is_authenticated', False):
        return False

    if company is None:
        if not user.is_superuser:
            return False
        request.session[ACTIVE_COMPANY_SESSION_KEY] = ALL_COMPANIES
        request.company = None
        request.sees_all_companies = True
        return True

    if not company.is_active:
        return False

    if not user.is_superuser:
        from core.admin_models import UserRole

        if not UserRole.objects.filter(
            user=user,
            company=company,
            is_active=True,
        ).exists():
            return False

    request.session[ACTIVE_COMPANY_SESSION_KEY] = str(company.pk)
    request.company = company
    request.sees_all_companies = False
    return True


def clear_active_company(request):
    """Bỏ lựa chọn workspace trong session, quay về phạm vi mặc định."""
    request.session.pop(ACTIVE_COMPANY_SESSION_KEY, None)
    request.company = None
    request.sees_all_companies = None


def _session_company(request):
    """
    Công ty đang chọn trong session, hoặc ``None``.

    Giá trị session do người dùng mang theo giữa các request và có thể trỏ tới
    một công ty đã bị xoá/khoá, hoặc là chuỗi không phải UUID sau khi dữ liệu
    đổi. Tra hỏng thì coi như chưa chọn chứ không ném lỗi ra trang.
    """
    from django.core.exceptions import ValidationError

    from core.admin_models import Company

    selected_id = request.session.get(ACTIVE_COMPANY_SESSION_KEY)
    if not selected_id or selected_id == ALL_COMPANIES:
        return None
    try:
        return Company.objects.filter(pk=selected_id, is_active=True).first()
    except (ValidationError, ValueError, TypeError):
        return None


def selectable_companies(user):
    """
    Các workspace người dùng được phép mở, sắp theo tên.

    Superuser thấy mọi công ty đang hoạt động; user thường chỉ thấy công ty
    mình có ``UserRole`` active. Dùng chung cho bộ chọn workspace trên giao
    diện và cho màn quản trị công ty.
    """
    from core.admin_models import Company

    if not user or not getattr(user, 'is_authenticated', False):
        return []
    if user.is_superuser:
        return list(Company.objects.filter(is_active=True).order_by('name'))
    return list(
        Company.objects.filter(
            is_active=True,
            user_roles__user=user,
            user_roles__is_active=True,
        )
        .order_by('name')
        .distinct()
    )


def _superuser_scope(request):
    """
    Phạm vi dữ liệu của superuser: ``(company, sees_all_companies)``.

    Mặc định là **toàn hệ thống** — quản trị viên đăng nhập vào thấy hết, rồi
    mới thu hẹp khi cần. Trước đây hàm này tự chọn workspace khi superuser tình
    cờ có đúng một ``UserRole``; với tài khoản đăng nhập bằng Google thì role
    đó trỏ vào không gian cá nhân rỗng vừa sinh ra, nên mọi trang có
    ``@company_required`` hiện trống mà không nói vì sao.
    """
    selected_id = request.session.get(ACTIVE_COMPANY_SESSION_KEY)
    if not selected_id or selected_id == ALL_COMPANIES:
        return None, True

    selected = _session_company(request)
    if selected:
        return selected, False

    # Lựa chọn cũ trỏ tới công ty đã khoá hoặc đã xoá.
    request.session.pop(ACTIVE_COMPANY_SESSION_KEY, None)
    return None, True


def _member_company(request, user):
    """
    Workspace của user thường.

    Ưu tiên lựa chọn trong session (khi họ thuộc nhiều công ty), rồi mới tới
    công ty được gán đầu tiên. Lựa chọn không còn hợp lệ thì bị gỡ khỏi session
    thay vì im lặng cho xem tiếp.
    """
    from core.admin_models import UserRole, get_user_company

    selected = _session_company(request)
    if selected is not None:
        if UserRole.objects.filter(
            user=user,
            company=selected,
            is_active=True,
        ).exists():
            return selected
        request.session.pop(ACTIVE_COMPANY_SESSION_KEY, None)

    company = get_user_company(user)
    if company is None:
        from core.accounts import ensure_user_workspace

        company = ensure_user_workspace(user)
    return company


def resolve_request_company(request):
    """
    Trả về ``(company, sees_all_companies)``.

    - Superuser: theo lựa chọn trong session; mặc định ``(None, True)``, tức là
      xem toàn hệ thống.
    - User thường có ``UserRole`` active: ``(company, False)``.
    - Còn lại (chưa đăng nhập, hoặc chưa được gán công ty): ``(None, False)``.
    """
    user = getattr(request, 'user', None)
    if not user or not getattr(user, 'is_authenticated', False):
        return None, False

    if user.is_superuser:
        return _superuser_scope(request)

    return _member_company(request, user), False


def _wants_json(request):
    if request.path.startswith('/api_dashboard/') or request.path.startswith('/api/'):
        return True
    if request.headers.get('X-Requested-With') == 'XMLHttpRequest':
        return True
    return 'application/json' in request.headers.get('Accept', '')


def company_required(view_func):
    """
    Bắt buộc user thuộc một công ty đang hoạt động mới xem được dữ liệu.

    Gắn ``request.company`` và ``request.sees_all_companies`` để view lọc
    queryset. Dùng kèm ``@login_required`` để user chưa đăng nhập được đưa về
    trang login đúng cách.
    """

    @wraps(view_func)
    def wrapped_view(request, *args, **kwargs):
        company, sees_all = resolve_request_company(request)
        request.company = company
        request.sees_all_companies = sees_all

        if not sees_all and company is None:
            logger.warning(
                'Blocked company-scoped access path=%s user=%s',
                request.path,
                getattr(request.user, 'username', 'anonymous'),
            )
            if _wants_json(request):
                return JsonResponse({'ok': False, 'error': NO_COMPANY_MESSAGE}, status=403)
            messages.error(request, NO_COMPANY_MESSAGE)
            return redirect('login')

        return view_func(request, *args, **kwargs)

    return wrapped_view


def workspace_required(view_func):
    """
    Bắt buộc chọn một workspace cụ thể cho các màn cấu hình Bot & AI.

    ``company_required`` vẫn cho superuser xem dữ liệu tổng hợp toàn hệ thống;
    decorator này chủ động chặn phạm vi đó để không đọc/ghi lẫn nhiều tenant.
    """

    @wraps(view_func)
    def wrapped_view(request, *args, **kwargs):
        company, sees_all = resolve_request_company(request)
        request.company = company
        request.sees_all_companies = sees_all

        if company is not None:
            return view_func(request, *args, **kwargs)

        logger.warning(
            'Blocked workspace-specific access path=%s user=%s',
            request.path,
            getattr(request.user, 'username', 'anonymous'),
        )
        if getattr(request.user, 'is_superuser', False):
            select_url = reverse('admin_companies')
            if _wants_json(request):
                return JsonResponse(
                    {
                        'ok': False,
                        'code': 'workspace_selection_required',
                        'error': SELECT_COMPANY_MESSAGE,
                        'select_url': select_url,
                    },
                    status=409,
                )
            messages.info(request, SELECT_COMPANY_MESSAGE)
            return redirect(f'{select_url}?next={request.get_full_path()}')

        if _wants_json(request):
            return JsonResponse({'ok': False, 'error': NO_COMPANY_MESSAGE}, status=403)
        messages.error(request, NO_COMPANY_MESSAGE)
        return redirect('login')

    return wrapped_view


def can_manage_company(user, company):
    """
    Ai được sửa cấu hình (bot, tri thức, automation, intent) của một công ty.

    Xem thì mọi thành viên đều xem được; sửa thì chỉ admin/manager — nếu không,
    một agent trực chat có thể vô tình đổi prompt bot của cả công ty.
    """
    if not user or not getattr(user, 'is_authenticated', False):
        return False
    if user.is_superuser:
        return True
    if company is None:
        return False

    from core.admin_models import UserRole

    return UserRole.objects.filter(
        user=user, company=company, is_active=True, role__in=['admin', 'manager'],
    ).exists()


def require_manage_company(request):
    """Trả ``JsonResponse`` 403 nếu không đủ quyền sửa, ``None`` nếu được phép."""
    company, _ = request_scope(request)
    if can_manage_company(request.user, company):
        return None
    return JsonResponse(
        {'ok': False, 'error': 'Bạn không có quyền thay đổi cấu hình của công ty này.'},
        status=403,
    )


def request_scope(request):
    """
    Lấy ``(company, sees_all_companies)`` từ request, tự giải lại nếu view chưa
    gắn ``@company_required``.
    """
    if getattr(request, 'sees_all_companies', None) is None:
        return resolve_request_company(request)
    return getattr(request, 'company', None), request.sees_all_companies


def scope_queryset(queryset, request, field='company'):
    """
    Lọc queryset theo công ty của request.

    Superuser thấy toàn bộ; user thường chỉ thấy dữ liệu công ty mình; user
    không thuộc công ty nào thấy rỗng.
    """
    company, sees_all = request_scope(request)

    if sees_all:
        return queryset
    if company is None:
        return queryset.none()
    return queryset.filter(**{field: company})


def token_company_id(request):
    """
    ID công ty gắn với bearer token của request (chuỗi rỗng nếu không có).

    Phải tra DB chứ không đọc ``request.api_token.company_id``: khi token trúng
    cache, decorator dựng một ``ApiToken`` chưa lưu và ``company_id`` luôn là
    None dù token thật có công ty.
    """
    from django.core.cache import cache

    token_id = getattr(getattr(request, 'api_token', None), 'id', None)
    if not token_id:
        return ''

    cache_key = f'token_company:{token_id}'
    company_id = cache.get(cache_key)
    if company_id is None:
        from core.models import ApiToken

        company_id = (
            ApiToken.objects.filter(pk=token_id).values_list('company_id', flat=True).first()
        ) or ''
        cache.set(cache_key, str(company_id), timeout=60)

    return str(company_id or '')


def resolve_ingest_company(request):
    """
    Xác định công ty sở hữu dữ liệu được ghi vào qua API / widget.

    Thứ tự ưu tiên:
    1. Công ty gắn với API token đang dùng.
    2. Công ty của user đang đăng nhập.
    3. Công ty mặc định *nếu nó đã tồn tại* — giữ tương thích cho token cũ chưa
       được gán công ty trên bản triển khai gốc.

    Trả về ``None`` khi không xác định được: superuser đang xem toàn hệ thống,
    hoặc deployment này không có công ty mặc định. Trước đây nhánh cuối gọi
    ``get_or_create_default_company()`` và **tự tạo** công ty "Mobile City" khi
    không tìm thấy — trên một tenant khác, lần ghi tự động đầu tiên sẽ đẻ ra
    một công ty lạ rồi chôn dữ liệu khách thật vào đó. Người gọi phải xử lý
    ``None`` (từ chối ghi) thay vì nhận một câu trả lời bịa.
    """
    company_id = token_company_id(request)
    if company_id:
        from core.admin_models import Company

        company = Company.objects.filter(pk=company_id, is_active=True).first()
        if company:
            return company

    company, sees_all = resolve_request_company(request)
    if company is not None:
        return company
    if sees_all:
        return None

    from core.admin_models import get_default_company

    default_company = get_default_company()
    if default_company is None:
        logger.warning(
            'Không xác định được công ty cho dữ liệu ghi vào path=%s — từ chối đoán.',
            getattr(request, 'path', '?'),
        )
    return default_company


def scope_api_queryset(queryset, request, field='company'):
    """
    Lọc queryset cho API xác thực bằng bearer token (không có session user).

    - Token đã gán công ty: chỉ trả dữ liệu công ty đó.
    - Token chưa gán công ty (token cũ): rơi về công ty mặc định để giữ tương
      thích với tích hợp đang chạy, kèm cảnh báo trong log.
    - Superuser dùng session: xem toàn bộ.
    """
    _, sees_all = request_scope(request)
    if sees_all:
        return queryset

    company = resolve_ingest_company(request)
    if company is None:
        return queryset.none()

    api_token = getattr(request, 'api_token', None)
    if api_token is not None and not token_company_id(request):
        logger.warning(
            'API token chưa được gán công ty, đang dùng công ty mặc định: token_id=%s path=%s',
            getattr(api_token, 'id', None),
            request.path,
        )

    return queryset.filter(**{field: company})


def bind_conversation_company(conversation, company):
    """
    Gán công ty cho hội thoại nếu nó chưa có (hội thoại tạo trước khi bật
    scoping, hoặc tạo từ một luồng chưa biết công ty). Không ghi đè công ty
    đã có — tránh việc một kênh kết nối sai kéo dữ liệu sang tenant khác.
    """
    if conversation is None or company is None:
        return conversation
    if conversation.company_id is None:
        conversation.company = company
        conversation.save(update_fields=['company'])
    return conversation


def assert_company_object(obj, request, field='company'):
    """
    Kiểm tra một object đã lấy được có thuộc công ty của request không.

    Dùng cho các view detail đã ``get_object_or_404`` theo id. Trả về True nếu
    được phép xem.
    """
    company, sees_all = request_scope(request)

    if sees_all:
        return True
    if company is None:
        return False
    return getattr(obj, f'{field}_id', None) == company.id
