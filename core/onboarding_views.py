"""Views cho checklist thiết lập ban đầu."""
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import HttpResponseForbidden, JsonResponse
from django.shortcuts import redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from .company_scope import can_manage_company, company_required
from .intent_studio import list_packs
from .onboarding import build_checklist, mark_step, set_dismissed


def _company_for_checklist(request):
    """
    Công ty dùng để dựng checklist.

    Superuser có ``request.company is None`` (họ xem toàn hệ thống), nhưng chủ
    doanh nghiệp lúc mới setup thường chính là superuser — nên lấy công ty theo
    UserRole của họ để vẫn xem được checklist thay vì bị đá về admin console.
    """
    if request.company is not None:
        return request.company

    from core.admin_models import get_user_company

    return get_user_company(request.user)


@login_required
@company_required
def onboarding_hub(request):
    company = _company_for_checklist(request)
    if company is None:
        # Superuser không gắn với công ty nào — đưa về admin console.
        return redirect('/admin-console/')

    checklist = build_checklist(company)
    can_manage = can_manage_company(request.user, company)

    # Tự đóng checklist khi đã đủ 5 bước, để lần sau không hiện lại nữa.
    if can_manage and checklist['completed'] and not company.onboarding_completed_at:
        company.onboarding_completed_at = timezone.now()
        company.save(update_fields=['onboarding_completed_at'])

    return render(request, 'core/onboarding_hub.html', {
        'company': company,
        'checklist': checklist,
        'can_manage': can_manage,
        'industry_packs': list_packs(),
    })


@login_required
@company_required
@require_POST
def onboarding_dismiss(request):
    company = _company_for_checklist(request)
    if company is None:
        return JsonResponse({'ok': False}, status=400)
    if not can_manage_company(request.user, company):
        return HttpResponseForbidden('Bạn không có quyền thay đổi tiến độ thiết lập của công ty.')

    set_dismissed(company, True)
    messages.info(
        request,
        'Đã ẩn checklist thiết lập. Bạn vẫn mở lại được từ menu Bắt đầu bất cứ lúc nào.',
    )
    return redirect('/')


@login_required
@company_required
@require_POST
def onboarding_mark_tested(request):
    """Đánh dấu đã thử bot — bước này không suy được từ dữ liệu."""
    company = _company_for_checklist(request)
    if company is None:
        return JsonResponse({'ok': False}, status=400)
    if not can_manage_company(request.user, company):
        return JsonResponse(
            {'ok': False, 'error': 'Bạn không có quyền thay đổi tiến độ thiết lập.'},
            status=403,
        )

    mark_step(company, 'test_bot', by=request.user.username)
    return JsonResponse({'ok': True, **build_checklist(company)['steps'][3]})
