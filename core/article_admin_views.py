"""
Trang `/bai-viet/`: soạn, kiểm SEO, duyệt và xuất bản bài hướng dẫn ở /huong-dan/.

Phân quyền "soạn ≠ duyệt" (``core/marketing_access.py``): manager soạn và gửi
duyệt, chỉ admin xuất bản / gỡ / sửa bài đang chạy. Nút xuất bản dùng lại đúng
bảng kiểm trong ``core/article_seo.py`` và từ chối khi còn mục chặn.

Bài đã từng xuất bản bị khoá slug: đổi slug là đổi URL đã lên Google.
"""
import json

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db.models import Count
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from . import article_images, article_seo, fanpage
from .article_pages import BLOCK_TYPES, cover_meta, from_model, industry_links, vi_slug
from .industry_pages import landing_pages
from .marketing_access import can_edit, can_publish, marketing_role
from .models import Article, FanpagePost, MarketingLead

TEXT_LIMIT = 4000
ITEMS_LIMIT = 30


def _role_or_403(request):
    role = marketing_role(request.user)
    if not role:
        raise PermissionDenied('Bạn không có quyền xem trang bài viết.')
    return role


# --------------------------------------------------------------------------
# Làm sạch dữ liệu từ form
# --------------------------------------------------------------------------

def _text(value, limit=TEXT_LIMIT):
    return str(value or '').replace('\r', '').strip()[:limit]


def clean_blocks(raw):
    """JSON khối từ trình soạn -> danh sách khối hợp lệ. Trường lạ bị bỏ, không báo lỗi."""
    try:
        data = json.loads(raw) if isinstance(raw, str) else raw
    except (TypeError, ValueError):
        return []
    blocks = []
    for block in data if isinstance(data, list) else []:
        if not isinstance(block, dict) or block.get('type') not in BLOCK_TYPES:
            continue
        kind = block['type']
        if kind in ('h2', 'h3', 'p', 'callout'):
            text = _text(block.get('text'))
            if text:
                blocks.append({'type': kind, 'text': text})
        elif kind in ('list', 'steps'):
            items = [_text(i, 1000) for i in (block.get('items') or []) if isinstance(i, str) and i.strip()]
            if items:
                blocks.append({'type': kind, 'items': items[:ITEMS_LIMIT]})
        elif kind == 'template':
            text = _text(block.get('text'))
            if text:
                blocks.append({
                    'type': 'template',
                    'shortcut': vi_slug(block.get('shortcut'))[:30],
                    'title': _text(block.get('title'), 120),
                    'text': text,
                    'note': _text(block.get('note')),
                })
        elif kind == 'faq':
            items = [
                {'q': _text(i.get('q'), 300), 'a': _text(i.get('a'))}
                for i in (block.get('items') or [])
                if isinstance(i, dict) and str(i.get('q') or '').strip() and str(i.get('a') or '').strip()
            ]
            if items:
                blocks.append({'type': 'faq', 'items': items[:ITEMS_LIMIT]})
        elif kind == 'image':
            # Chỉ ảnh đã tải qua /bai-viet/anh/ — không nhận URL tuỳ ý (ảnh ngoài,
            # javascript:, đường dẫn lùi thư mục…). Kích thước lấy từ DB, không tin client.
            path = article_images.path_from_url(block.get('path') or block.get('src'))
            if path:
                width, height = article_images.dimensions(path)
                blocks.append({
                    'type': 'image', 'path': path,
                    'alt': _text(block.get('alt'), 200), 'caption': _text(block.get('caption'), 300),
                    'width': width, 'height': height,
                })
    return blocks


def _form_data(request, obj=None):
    """Đọc form soạn bài. Slug khoá khi bài đã từng xuất bản."""
    title = _text(request.POST.get('title'), 200)
    if obj and obj.published_on:
        slug = obj.slug
    else:
        slug = vi_slug(request.POST.get('slug') or title)[:120]
    valid = {page['url_slug'] for page in landing_pages()}
    return {
        'title': title,
        'slug': slug,
        'keyword': _text(request.POST.get('keyword'), 120),
        'description': _text(request.POST.get('description'), 300),
        'lead': _text(request.POST.get('lead')),
        'related_industries': [s for s in request.POST.getlist('related_industries') if s in valid],
        'blocks': clean_blocks(request.POST.get('blocks', '[]')),
        'cover_image': article_images.path_from_url(request.POST.get('cover_image')),
        'cover_alt': _text(request.POST.get('cover_alt'), 200),
    }


CONTENT_FIELDS = (
    'title', 'slug', 'keyword', 'description', 'lead', 'related_industries', 'blocks',
    'cover_image', 'cover_alt',
)


def _apply(obj, data, user):
    changed = any(getattr(obj, field) != data[field] for field in CONTENT_FIELDS)
    for field in CONTENT_FIELDS:
        setattr(obj, field, data[field])
    obj.updated_by = user
    return changed


# --------------------------------------------------------------------------
# Danh sách
# --------------------------------------------------------------------------

def _lead_counts(slugs):
    """Lead website theo bài: gửi form ngay trên trang bài, hoặc đến từ bài qua Fanpage."""
    if not slugs:
        return {}
    paths = {f'/huong-dan/{slug}/': slug for slug in slugs}
    counts = dict.fromkeys(slugs, 0)
    for path, total in (
        MarketingLead.objects.filter(landing_path__in=paths.keys())
        .values_list('landing_path').annotate(total=Count('id'))
    ):
        counts[paths[path]] += total
    for slug, total in (
        MarketingLead.objects.filter(utm_source='facebook', utm_content__in=slugs)
        .exclude(landing_path__in=paths.keys())
        .values_list('utm_content').annotate(total=Count('id'))
    ):
        counts[slug] += total
    return counts


@login_required
@require_GET
def article_list(request):
    role = _role_or_403(request)
    status = request.GET.get('status', '')
    objects = list(Article.objects.select_related('updated_by', 'approved_by'))
    counts = {key: sum(1 for o in objects if o.status == key) for key, _ in Article.STATUS_CHOICES}
    shown = [o for o in objects if not status or o.status == status]

    leads = _lead_counts([o.slug for o in objects])
    rows = []
    for obj in shown:
        report = article_seo.check(_model_data(obj), exclude_pk=obj.pk)
        rows.append({'obj': obj, 'seo': report, 'leads': leads.get(obj.slug, 0)})

    from . import content_ai
    from .models import ContentTopic

    return render(request, 'core/article_list.html', {
        'view': 'chu-de' if request.GET.get('view') == 'chu-de' else 'bai',
        'topics': ContentTopic.objects.select_related('article').order_by('status', 'created_at'),
        'pending_topics': ContentTopic.objects.filter(status='pending').count(),
        'ai': content_ai.budget_status(),
        'role': role,
        'can_edit': can_edit(role),
        'can_publish': can_publish(role),
        'rows': rows,
        'counts': counts,
        'status': status,
        'status_choices': Article.STATUS_CHOICES,
        'total_leads': sum(leads.values()),
    })


def _model_data(obj):
    return {field: getattr(obj, field) for field in CONTENT_FIELDS}


# --------------------------------------------------------------------------
# Soạn / sửa
# --------------------------------------------------------------------------

def _editor_context(request, role, obj, data, report):
    from . import content_ai

    return {
        'ai': content_ai.budget_status(),
        'ai_claims': content_ai.find_claims(content_ai.article_texts(data)) if obj and obj.ai_generated else [],
        'role': role,
        'can_edit': can_edit(role),
        'can_publish': can_publish(role),
        'obj': obj,
        'data': data,
        'report': report,
        'industries': landing_pages(),
        'slug_locked': bool(obj and obj.published_on),
        'locked_for_role': bool(obj and obj.status == 'published' and not can_publish(role)),
        'fanpage_shared': bool(obj and FanpagePost.objects.filter(source_key=f'article:{obj.slug}').exists()),
        'limits': {
            'title': article_seo.TITLE_MAX, 'desc_min': article_seo.DESC_MIN,
            'desc_max': article_seo.DESC_MAX, 'words': article_seo.MIN_WORDS,
        },
    }


@login_required
@require_http_methods(['GET', 'POST'])
def article_new(request):
    role = _role_or_403(request)
    if not can_edit(role):
        raise PermissionDenied('Chỉ admin và manager được viết bài.')

    if request.method == 'POST':
        data = _form_data(request)
        if not data['title']:
            messages.error(request, 'Bài cần có tiêu đề.')
        elif Article.objects.filter(slug=data['slug']).exists():
            messages.error(request, f'Đường dẫn "{data["slug"]}" đã có bài khác dùng. Đổi slug giúp nhé.')
        else:
            obj = Article(created_by=request.user)
            _apply(obj, data, request.user)
            obj.save()
            messages.success(request, 'Đã tạo nháp.')
            return redirect('article_edit', pk=obj.pk)
        report = article_seo.check(data)
        return render(request, 'core/article_edit.html', _editor_context(request, role, None, data, report))

    data = {field: '' for field in CONTENT_FIELDS}  # cover_image/cover_alt cũng rỗng
    data.update({'related_industries': [], 'blocks': [
        {'type': 'h2', 'text': ''},
        {'type': 'p', 'text': ''},
    ]})
    return render(request, 'core/article_edit.html', _editor_context(request, role, None, data, article_seo.check(data)))


@login_required
@require_http_methods(['GET', 'POST'])
def article_edit(request, pk):
    role = _role_or_403(request)
    obj = get_object_or_404(Article, pk=pk)

    if request.method == 'GET':
        data = _model_data(obj)
        return render(request, 'core/article_edit.html',
                      _editor_context(request, role, obj, data, article_seo.check(data, exclude_pk=obj.pk)))

    action = request.POST.get('action', 'save')
    needs = {
        'save': can_edit, 'submit': can_edit, 'share': can_edit,
        'publish': can_publish, 'unpublish': can_publish, 'archive': can_publish,
    }
    check = needs.get(action)
    if check is None or not check(role):
        messages.error(request, 'Vai trò của bạn không được làm thao tác này.'
                       + (' Chỉ admin được xuất bản hoặc gỡ bài.' if check is can_publish else ''))
        return redirect('article_edit', pk=obj.pk)
    if obj.status == 'published' and action in ('save', 'submit') and not can_publish(role):
        messages.error(request, 'Bài đang chạy công khai — chỉ admin được sửa trực tiếp.')
        return redirect('article_edit', pk=obj.pk)

    if action == 'share':
        return _share_to_fanpage(request, obj)
    if action in ('unpublish', 'archive'):
        obj.status = 'draft' if action == 'unpublish' else 'archived'
        obj.updated_by = request.user
        obj.save(update_fields=['status', 'updated_by', 'updated_at'])
        messages.success(request, 'Đã gỡ bài khỏi website.' if action == 'unpublish' else 'Đã lưu trữ bài.')
        return redirect('article_edit', pk=obj.pk)

    data = _form_data(request, obj)
    if not data['title']:
        messages.error(request, 'Bài cần có tiêu đề.')
        return render(request, 'core/article_edit.html',
                      _editor_context(request, role, obj, data, article_seo.check(data, exclude_pk=obj.pk)))

    report = article_seo.check(data, exclude_pk=obj.pk)
    if any(item['key'] == 'slug' and item['blocking'] for item in report['items']):
        messages.error(request, report['blocking'][0]['detail'])
        return render(request, 'core/article_edit.html', _editor_context(request, role, obj, data, report))

    if action == 'publish' and not report['can_publish']:
        messages.error(request, 'Chưa xuất bản được: ' + '; '.join(i['label'] + ' — ' + i['detail'] for i in report['blocking']))
        _apply(obj, data, request.user)
        obj.save()
        return redirect('article_edit', pk=obj.pk)

    changed = _apply(obj, data, request.user)
    today = timezone.localdate()
    if action == 'publish':
        first_time = obj.published_on is None
        obj.status = 'published'
        obj.published_on = obj.published_on or today
        if changed or first_time or not obj.updated_on:
            obj.updated_on = today
        obj.approved_by = request.user
        msg = 'Đã xuất bản. Bài đã có trong sitemap.' if first_time else 'Đã cập nhật bài đang chạy.'
    elif action == 'submit':
        obj.status = 'review'
        msg = 'Đã gửi duyệt. Admin sẽ xem và xuất bản.'
    else:
        if obj.status == 'published' and changed:
            obj.updated_on = today
        msg = 'Đã lưu.' + (' Bài đang chạy nên thay đổi đã lên website.' if obj.status == 'published' else '')
    obj.save()
    messages.success(request, msg)
    return redirect('article_edit', pk=obj.pk)


def _share_to_fanpage(request, obj):
    if obj.status != 'published':
        messages.error(request, 'Chỉ chia sẻ được bài đã xuất bản.')
        return redirect('article_edit', pk=obj.pk)
    key = f'article:{obj.slug}'
    if FanpagePost.objects.filter(source_key=key).exists():
        messages.info(request, 'Bài này đã có nháp/bài đăng Fanpage.')
    else:
        article = from_model(obj)
        FanpagePost.objects.create(
            kind='article', source_key=key, created_by=request.user,
            message=fanpage.article_share_message(article), link=fanpage.article_link(obj.slug),
        )
        messages.success(request, 'Đã tạo nháp Fanpage — duyệt ở trang Đăng Fanpage.')
    return redirect(f"{reverse('fanpage')}?tab=nhap")


# --------------------------------------------------------------------------
# Kiểm SEO trực tiếp + xem trước
# --------------------------------------------------------------------------

@login_required
@require_POST
def article_check_api(request):
    """Trình soạn gửi nội dung đang gõ, nhận lại bảng kiểm. Không lưu gì."""
    if not marketing_role(request.user):
        return JsonResponse({'ok': False, 'error': 'forbidden'}, status=403)
    try:
        payload = json.loads(request.body or b'{}')
    except ValueError:
        return JsonResponse({'ok': False, 'error': 'Invalid JSON'}, status=400)
    pk = payload.get('pk')
    obj = Article.objects.filter(pk=pk).first() if pk else None
    data = {
        'title': _text(payload.get('title'), 200),
        'slug': obj.slug if obj and obj.published_on else vi_slug(payload.get('slug') or payload.get('title'))[:120],
        'keyword': _text(payload.get('keyword'), 120),
        'description': _text(payload.get('description'), 300),
        'lead': _text(payload.get('lead')),
        'related_industries': [str(s) for s in payload.get('related_industries') or []],
        'blocks': clean_blocks(payload.get('blocks') or []),
        'cover_image': article_images.path_from_url(payload.get('cover_image')),
        'cover_alt': _text(payload.get('cover_alt'), 200),
    }
    report = article_seo.check(data, exclude_pk=obj.pk if obj else None)
    return JsonResponse({'ok': True, 'slug': data['slug'], **report})


@login_required
@require_POST
def article_image_upload(request):
    """Tải một ảnh lên cho bài. Trả về URL + kích thước để trình soạn chèn khối ảnh."""
    if not can_edit(marketing_role(request.user)):
        return JsonResponse({'ok': False, 'error': 'Bạn không có quyền tải ảnh.'}, status=403)
    upload = request.FILES.get('image')
    if not upload:
        return JsonResponse({'ok': False, 'error': 'Chưa chọn ảnh.'}, status=400)
    try:
        image = article_images.save_upload(upload, user=request.user)
    except article_images.ImageError as exc:
        return JsonResponse({'ok': False, 'error': str(exc)}, status=400)
    return JsonResponse({
        'ok': True, 'path': image.path, 'url': image.url,
        'width': image.width, 'height': image.height, 'bytes': image.bytes,
    })


@login_required
@require_GET
def article_preview(request, pk):
    _role_or_403(request)
    obj = get_object_or_404(Article, pk=pk)
    article = from_model(obj)
    response = render(request, 'core/article_detail.html', {
        'article': article,
        'page_title': article['title'],
        'page_description': article['description'],
        'page_og_type': 'article',
        **cover_meta(request, article),
        'industry_links': industry_links(article),
        'related': [],
        'is_preview': True,
    })
    response['X-Robots-Tag'] = 'noindex, nofollow'
    return response
