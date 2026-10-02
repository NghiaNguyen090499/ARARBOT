"""
Thiết kế intent (``/intent-studio/``).

Bản đầu chỉ làm được một chiều: chọn lĩnh vực → sinh intent → publish. Người
dùng không sửa được intent đã sinh, không thêm ví dụ, không quay lại bản cũ khi
publish nhầm. Module này bổ sung vòng đời đầy đủ: sửa từng intent, quản lý ví
dụ, xem lịch sử phiên bản và rollback.
"""
import json

from django.contrib.auth.decorators import login_required
from django.db import IntegrityError
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, render
from django.utils.text import slugify
from django.views.decorators.http import require_GET, require_POST

from .accounts import owner_for_company
from .admin_models import Company
from .company_scope import request_scope, workspace_required
from .decorators import require_bearer_token
from .intent_studio import (
    DEFAULT_CONFIDENCE_THRESHOLD,
    apply_industry_pack,
    apply_starter_pack,
    scope_for,
    get_pack,
    intent_snapshot,
    list_packs,
    pending_changes,
    publish_catalog,
    render_persona,
    rollback_to_version,
    save_generated_catalog,
    serialize_intent,
    suggest_intents,
    test_text,
)
from .facebook_models import FacebookPage
from .models import ApiToken, CompanyIntent, IntentExample


def _company(request):
    company, _ = request_scope(request)
    return company


def _json(request):
    try:
        return json.loads(request.body or '{}')
    except (TypeError, ValueError):
        return None


def _pages(user):
    """Các Page mà tài khoản này sở hữu — mỗi Page là một phạm vi intent."""
    return FacebookPage.objects.filter(user=user, is_active=True).order_by('page_name')


def _resolve_page(request, data=None):
    """
    (page, error). Trống nghĩa là bộ intent mặc định của tài khoản.

    Nhận id Page từ body JSON hoặc query string. Chỉ chấp nhận Page do chính
    tài khoản đang đăng nhập sở hữu — đây là chỗ duy nhất phân quyền cần chặn,
    vì mọi truy vấn khác đã khoá sẵn theo ``owner=request.user``.
    """
    raw = ''
    if isinstance(data, dict):
        raw = str(data.get('facebook_page') or '').strip()
    raw = raw or str(request.GET.get('page') or '').strip()
    if not raw:
        return None, None

    page = _pages(request.user).filter(pk=raw).first()
    if page is None:
        return None, JsonResponse(
            {'ok': False, 'error': 'Không tìm thấy Page này trong tài khoản của bạn.'},
            status=404,
        )
    return page, None


def _guard(request, data=None):
    """
    (scope, error_response). Error khác None thì view phải trả về ngay.

    Khoá dữ liệu là tài khoản đăng nhập, nên không còn khâu kiểm tra quyền trên
    công ty: người dùng chỉ đọc/ghi được đúng phạm vi của chính mình.
    """
    page, error = _resolve_page(request, data)
    if error:
        return None, error
    return scope_for(request.user, page), None


def _get_intent(scope, intent_id):
    return get_object_or_404(CompanyIntent.objects.filter(**scope.filters), pk=intent_id)


def _versions(scope):
    return [
        {
            'version': item.version,
            'note': item.note,
            'created_at': item.created_at.isoformat(),
            'created_by': getattr(item.created_by, 'username', ''),
            'intent_count': len((item.snapshot or {}).get('intents') or []),
        }
        for item in scope.versions().select_related('created_by')[:20]
    ]


def _scope_payload(scope):
    """Thông tin phạm vi để UI biết đang sửa bộ intent nào."""
    page = scope.facebook_page
    return {
        'owner': scope.label,
        'facebook_page': str(page.pk) if page else '',
        'facebook_page_name': getattr(page, 'page_name', '') if page else '',
        'industry': scope.industry,
    }


@login_required
@workspace_required
def intent_studio(request):
    page, _error = _resolve_page(request)
    scope = scope_for(request.user, page)
    catalog = intent_snapshot(scope)
    pages = [
        {
            'id': str(item.pk),
            'name': item.page_name or item.page_id,
            'industry': item.industry,
            'intent_count': CompanyIntent.objects.filter(
                owner=request.user, facebook_page=item,
            ).count(),
        }
        for item in _pages(request.user)
    ]
    return render(request, 'core/intent_studio.html', {
        'company': _company(request),
        'can_manage': True,
        'catalog': catalog,
        'industry_packs': list_packs(),
        'selected_industry': scope.industry,
        'scope': _scope_payload(scope),
        'pages': pages,
        'default_intent_count': CompanyIntent.objects.filter(
            owner=request.user, facebook_page__isnull=True,
        ).count(),
        'action_choices': CompanyIntent.ACTION_CHOICES,
        'versions': _versions(scope),
        'diff': pending_changes(scope),
        'published_count': sum(
            1 for item in catalog['intents']
            if item['status'] == CompanyIntent.STATUS_PUBLISHED and item['enabled']
        ),
        'example_count': sum(len(item['examples']) for item in catalog['intents']),
    })


@login_required
@workspace_required
@require_POST
def api_apply_pack(request):
    """Chọn lĩnh vực bằng một cú click: sinh intent nháp + persona mẫu."""
    data = _json(request)
    if data is None:
        return JsonResponse({'ok': False, 'error': 'Dữ liệu JSON không hợp lệ.'}, status=400)

    scope, error = _guard(request, data)
    if error:
        return error

    starter_mode = data.get('starter') is True
    include_general = data.get('include_general', True) is not False
    try:
        apply_pack = apply_starter_pack if starter_mode else apply_industry_pack
        result = apply_pack(
            scope, request.user, data.get('slug'),
            include_general=include_general,
            company=_company(request),
        )
    except ValueError as exc:
        return JsonResponse({'ok': False, 'error': str(exc)}, status=400)

    pack = result['pack']
    return JsonResponse({
        'ok': True,
        'industry': pack['slug'],
        'industry_label': pack['label'],
        'saved': len(result['created']),
        'retired': result.get('retired') or [],
        'scope': _scope_payload(scope),
        'persona': render_persona(pack, scope),
        'quick_replies': pack.get('quick_replies') or [],
        'knowledge_prompts': pack.get('knowledge_prompts') or [],
        'starter': starter_mode,
        'starter_bot_id': str(result['bot'].id) if result.get('bot') else '',
        'starter_bot_created': bool(result.get('bot_created')),
        'published_version': (
            result['published_version'].version if result.get('published_version') else None
        ),
        'catalog': intent_snapshot(scope),
        'diff': pending_changes(scope),
    }, json_dumps_params={'ensure_ascii': False})


@login_required
@workspace_required
@require_POST
def api_generate(request):
    data = _json(request)
    if data is None:
        return JsonResponse({'ok': False, 'error': 'Dữ liệu JSON không hợp lệ.'}, status=400)
    scope, error = _guard(request, data)
    if error:
        return error
    description = str(data.get('business_description') or '').strip()
    industry = str(data.get('industry') or '').strip()
    if not industry and len(description) < 10:
        return JsonResponse({'ok': False, 'error': 'Vui lòng mô tả doanh nghiệp rõ hơn.'}, status=400)
    payload = suggest_intents(
        description, industry=industry,
        include_general=data.get('include_general', True) is not False,
    )
    payload['persona'] = render_persona(payload['domain'], scope)
    return JsonResponse({'ok': True, **payload}, json_dumps_params={'ensure_ascii': False})


@login_required
@workspace_required
@require_POST
def api_save(request):
    data = _json(request)
    if data is None:
        return JsonResponse({'ok': False, 'error': 'Dữ liệu JSON không hợp lệ.'}, status=400)
    scope, error = _guard(request, data)
    if error:
        return error
    created = save_generated_catalog(scope, request.user, data)
    return JsonResponse({
        'ok': True, 'saved': len(created), 'scope': _scope_payload(scope),
        'catalog': intent_snapshot(scope), 'diff': pending_changes(scope),
    }, json_dumps_params={'ensure_ascii': False})


@login_required
@workspace_required
@require_POST
def api_test(request):
    data = _json(request) or {}
    scope, error = _guard(request, data)
    if error:
        return error
    return JsonResponse({'ok': True, **test_text(scope, str(data.get('text') or ''))},
                        json_dumps_params={'ensure_ascii': False})


@login_required
@workspace_required
@require_POST
def api_publish(request):
    data = _json(request) or {}
    scope, error = _guard(request, data)
    if error:
        return error
    diff = pending_changes(scope)
    version = publish_catalog(scope, request.user, str(data.get('note') or ''))
    return JsonResponse({
        'ok': True,
        'version': version.version,
        'applied': diff,
        'scope': _scope_payload(scope),
        'versions': _versions(scope),
        'catalog': intent_snapshot(scope),
        'diff': pending_changes(scope),
        'message': f'Đã publish phiên bản {version.version}.',
    }, json_dumps_params={'ensure_ascii': False})


# --- CRUD từng intent -------------------------------------------------------

@login_required
@workspace_required
@require_POST
def api_intent_upsert(request, intent_id=None):
    """Tạo mới hoặc sửa một intent. ``key`` chỉ đặt lúc tạo, sau đó cố định."""
    data = _json(request)
    if data is None:
        return JsonResponse({'ok': False, 'error': 'Dữ liệu JSON không hợp lệ.'}, status=400)

    scope, error = _guard(request, data)
    if error:
        return error

    name = str(data.get('name') or '').strip()[:160]
    if not name:
        return JsonResponse({'ok': False, 'error': 'Intent cần có tên.'}, status=400)

    action_type = str(data.get('action_type') or '').strip()
    if action_type not in dict(CompanyIntent.ACTION_CHOICES):
        return JsonResponse({'ok': False, 'error': 'Hành động không hợp lệ.'}, status=400)

    try:
        threshold = max(0.1, min(float(data.get('confidence_threshold') or DEFAULT_CONFIDENCE_THRESHOLD), 0.99))
        priority = max(0, min(int(data.get('priority') or 100), 9999))
    except (TypeError, ValueError):
        return JsonResponse({'ok': False, 'error': 'Ngưỡng hoặc độ ưu tiên không hợp lệ.'}, status=400)

    entities = [
        str(item).strip()[:80]
        for item in (data.get('required_entities') if isinstance(data.get('required_entities'), list) else [])
        if str(item).strip()
    ]

    values = {
        'name': name,
        'description': str(data.get('description') or ''),
        'action_type': action_type,
        'required_entities': entities,
        'confidence_threshold': threshold,
        'priority': priority,
        'enabled': bool(data.get('enabled', True)),
        # Sửa xong thì intent trở lại trạng thái nháp: thay đổi chỉ tới bot thật
        # sau khi người dùng bấm publish.
        'status': CompanyIntent.STATUS_DRAFT,
    }

    if intent_id:
        intent = _get_intent(scope, intent_id)
        for field, value in values.items():
            setattr(intent, field, value)
        intent.save(update_fields=[*values.keys(), 'updated_at'])
        message = 'Đã cập nhật intent.'
    else:
        key = slugify(str(data.get('key') or name))[:100]
        if not key:
            return JsonResponse({'ok': False, 'error': 'Không tạo được mã intent từ tên này.'}, status=400)
        if CompanyIntent.objects.filter(key=key, **scope.filters).exists():
            return JsonResponse({'ok': False, 'error': f'Đã có intent với mã “{key}”.'}, status=400)
        # domain phải là một slug lĩnh vực có thật. Trước đây ô này nhận text tự
        # do nên giá trị lạ lọt vào DB rồi không nhóm hay dọn tự động được nữa.
        domain = str(data.get('domain') or '').strip()
        if domain and get_pack(domain) is None:
            return JsonResponse(
                {'ok': False, 'error': f'Lĩnh vực “{domain}” không tồn tại.'}, status=400,
            )
        try:
            intent = CompanyIntent.objects.create(
                key=key, created_by=request.user,
                domain=(domain or scope.industry)[:100],
                source=CompanyIntent.SOURCE_MANUAL,
                **scope.filters,
                **values,
            )
        except IntegrityError:
            return JsonResponse({'ok': False, 'error': 'Mã intent bị trùng.'}, status=400)
        message = 'Đã tạo intent mới.'

    for text in data.get('examples') if isinstance(data.get('examples'), list) else []:
        text = str(text).strip()
        if text:
            IntentExample.objects.get_or_create(intent=intent, text=text[:1000])

    return JsonResponse({
        'ok': True, 'intent': serialize_intent(intent), 'message': message,
        'diff': pending_changes(scope),
    }, json_dumps_params={'ensure_ascii': False})


@login_required
@workspace_required
@require_POST
def api_intent_toggle(request, intent_id):
    scope, error = _guard(request, _json(request))
    if error:
        return error
    intent = _get_intent(scope, intent_id)
    intent.enabled = not intent.enabled
    intent.status = CompanyIntent.STATUS_DRAFT
    intent.save(update_fields=['enabled', 'status', 'updated_at'])
    return JsonResponse({
        'ok': True, 'intent': serialize_intent(intent), 'diff': pending_changes(scope),
        'message': 'Đã bật intent.' if intent.enabled else 'Đã tắt intent.',
    }, json_dumps_params={'ensure_ascii': False})


@login_required
@workspace_required
@require_POST
def api_intent_delete(request, intent_id):
    scope, error = _guard(request, _json(request))
    if error:
        return error
    intent = _get_intent(scope, intent_id)
    name = intent.name
    intent.delete()
    return JsonResponse({
        'ok': True, 'message': f'Đã xoá intent “{name}”.', 'diff': pending_changes(scope),
    }, json_dumps_params={'ensure_ascii': False})


@login_required
@workspace_required
@require_POST
def api_intent_examples(request, intent_id):
    """Thêm/xoá ví dụ. Ví dụ dày là thứ quyết định matcher có nhận đúng câu khách."""
    data = _json(request)
    if data is None:
        return JsonResponse({'ok': False, 'error': 'Dữ liệu JSON không hợp lệ.'}, status=400)

    scope, error = _guard(request, data)
    if error:
        return error

    intent = _get_intent(scope, intent_id)

    added, removed = 0, 0
    for text in data.get('add') if isinstance(data.get('add'), list) else []:
        text = str(text).strip()
        if text:
            _, created = IntentExample.objects.get_or_create(intent=intent, text=text[:1000])
            added += int(created)

    remove = [str(text).strip() for text in (data.get('remove') or []) if str(text).strip()]
    if remove:
        removed = intent.examples.filter(text__in=remove).delete()[0]

    if added or removed:
        intent.status = CompanyIntent.STATUS_DRAFT
        intent.save(update_fields=['status', 'updated_at'])

    return JsonResponse({
        'ok': True, 'added': added, 'removed': removed,
        'intent': serialize_intent(intent), 'diff': pending_changes(scope),
    }, json_dumps_params={'ensure_ascii': False})


# --- Phiên bản --------------------------------------------------------------

@login_required
@workspace_required
@require_GET
def api_versions(request):
    scope, error = _guard(request)
    if error:
        return error
    return JsonResponse({'ok': True, 'versions': _versions(scope), 'diff': pending_changes(scope)},
                        json_dumps_params={'ensure_ascii': False})


@login_required
@workspace_required
@require_POST
def api_rollback(request):
    data = _json(request) or {}
    scope, error = _guard(request, data)
    if error:
        return error
    try:
        version = rollback_to_version(scope, request.user, int(data.get('version') or 0))
    except (TypeError, ValueError) as exc:
        return JsonResponse({'ok': False, 'error': str(exc) or 'Phiên bản không hợp lệ.'}, status=400)

    return JsonResponse({
        'ok': True,
        'catalog': intent_snapshot(scope),
        'diff': pending_changes(scope),
        'message': f'Đã khôi phục về phiên bản {version.version}. Bấm Publish để áp dụng cho bot.',
    }, json_dumps_params={'ensure_ascii': False})


@require_GET
@require_bearer_token
def api_runtime(request):
    """
    Catalog intent cho bot core bên ngoài.

    Bot phải nói rõ nó đang phục vụ Page nào qua ``?page_id=`` — đó là điều kiện
    để mỗi Page chạy một bộ intent riêng. Không truyền thì trả bộ mặc định của
    tài khoản, giữ nguyên hành vi cũ cho tích hợp chưa cập nhật.
    """
    if request.user.is_authenticated:
        company, _ = request_scope(request)
        owner = request.user
    else:
        token_id = getattr(getattr(request, 'api_token', None), 'id', None)
        company_id = (
            ApiToken.objects.filter(pk=token_id, is_active=True)
            .values_list('company_id', flat=True).first()
        )
        company = Company.objects.filter(pk=company_id, is_active=True).first() if company_id else None
        owner = owner_for_company(company)

    if owner is None:
        return JsonResponse(
            {'ok': False, 'error': 'Token chưa được gán cho tài khoản đang hoạt động.'}, status=403,
        )

    page = None
    page_id = str(request.GET.get('page_id') or '').strip()
    if page_id:
        page = FacebookPage.objects.filter(
            user=owner, page_id=page_id, is_active=True,
        ).first()
        if page is None:
            return JsonResponse(
                {'ok': False, 'error': f'Page {page_id} không thuộc tài khoản này.'}, status=404,
            )

    scope = scope_for(owner, page)
    snapshot = intent_snapshot(scope)
    snapshot['intents'] = [item for item in snapshot['intents'] if item['enabled'] and item['status'] == 'published']

    # Page chưa cấu hình riêng thì dùng bộ mặc định của tài khoản, đúng cách
    # BotConfig rơi về kênh web — Page mới kết nối vẫn có bot trả lời được ngay.
    fell_back = False
    if page is not None and not snapshot['intents']:
        snapshot = intent_snapshot(scope_for(owner, None))
        snapshot['intents'] = [item for item in snapshot['intents'] if item['enabled'] and item['status'] == 'published']
        fell_back = True

    return JsonResponse({
        'ok': True,
        'owner': scope.label,
        'company_id': str(company.id) if company else '',
        'facebook_page_id': page_id,
        'industry': scope.industry,
        'used_default_catalog': fell_back,
        **snapshot,
    }, json_dumps_params={'ensure_ascii': False})
