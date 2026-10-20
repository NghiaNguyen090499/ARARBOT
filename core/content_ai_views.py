"""
Các nút "AI soạn" trong /bai-viet/ và hàng chờ chủ đề.

Một bài SEO đầy đủ có thể mất 1–2 phút để model viết xong, lâu hơn thời gian
nginx giữ một request. Vì vậy mọi việc chạy ở luồng nền (``content_ai.start``):
nút bấm nhận ``run_id`` ngay, trang hỏi lại ``/bai-viet/ai/<id>/`` vài giây
một lần cho tới khi xong.

Quyền: chỉ admin/manager được bấm (tốn tiền), agent chỉ xem kết quả.
"""
import json

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse
from django.views.decorators.http import require_GET, require_POST

from . import content_ai
from .marketing_access import can_edit, marketing_role
from .models import Article, ContentAIRun, ContentTopic

ARTICLE_JOBS = {'descriptions', 'faq', 'ads', 'fanpage'}


def _forbidden():
    return JsonResponse({'ok': False, 'error': 'Chỉ admin và manager được dùng AI soạn nội dung.'}, status=403)


@login_required
@require_POST
def ai_start(request):
    if not can_edit(marketing_role(request.user)):
        return _forbidden()
    try:
        payload = json.loads(request.body or b'{}')
    except ValueError:
        return JsonResponse({'ok': False, 'error': 'Invalid JSON'}, status=400)

    kind = payload.get('kind')
    params, article = {}, None
    if kind == 'article':
        topic = None
        if payload.get('topic_id'):
            topic = get_object_or_404(ContentTopic, pk=payload['topic_id'])
        params = {
            'topic': (topic.title if topic else str(payload.get('topic') or '')).strip()[:300],
            'keyword': (topic.keyword if topic else str(payload.get('keyword') or '')).strip()[:120],
            'audience': (topic.audience if topic else str(payload.get('audience') or '')).strip()[:120],
            'notes': (topic.notes if topic else str(payload.get('notes') or '')).strip()[:1000],
            'topic_id': topic.pk if topic else None,
        }
        if not params['topic']:
            return JsonResponse({'ok': False, 'error': 'Nhập chủ đề trước.'}, status=400)
    elif kind == 'fanpage_idea':
        params = {
            'idea': str(payload.get('idea') or '').strip()[:1000],
            'audience': str(payload.get('audience') or '').strip()[:200],
            'link': str(payload.get('link') or '').strip()[:500],
        }
        if not params['idea']:
            return JsonResponse({'ok': False, 'error': 'Nhập ý tưởng bài trước.'}, status=400)
    elif kind == 'topics':
        params = {'count': 5, 'audience': str(payload.get('audience') or '')[:200]}
    elif kind in ARTICLE_JOBS:
        article = get_object_or_404(Article, pk=payload.get('article_id'))
        params = {'article_id': article.pk, 'audience': str(payload.get('audience') or '')[:200]}
    else:
        return JsonResponse({'ok': False, 'error': 'Loại việc không hợp lệ.'}, status=400)

    try:
        run = content_ai.start(kind, params, user=request.user, article=article)
    except content_ai.ContentAIError as exc:
        return JsonResponse({'ok': False, 'error': str(exc)}, status=400)
    return JsonResponse({'ok': True, 'run_id': run.pk, 'status_url': reverse('content_ai_status', args=[run.pk])})


@login_required
@require_GET
def ai_status(request, pk):
    if not marketing_role(request.user):
        return JsonResponse({'ok': False, 'error': 'forbidden'}, status=403)
    run = get_object_or_404(ContentAIRun, pk=pk)
    body = {
        'ok': True,
        'status': run.status,
        'kind': run.kind,
        'error': run.error,
        'output': run.output if run.status == 'done' else {},
        'cost_usd': float(run.cost_usd),
        'budget': {k: str(v) for k, v in content_ai.budget_status().items()},
    }
    if run.status == 'done':
        if run.kind == 'article' and run.output.get('article_id'):
            body['redirect'] = reverse('article_edit', args=[run.output['article_id']])
        elif run.kind == 'topics':
            body['redirect'] = reverse('article_list') + '?view=chu-de'
        elif run.kind == 'fanpage':
            body['redirect'] = reverse('fanpage') + '?tab=nhap'
    return JsonResponse(body)


@login_required
@require_POST
def topic_action(request):
    """Thêm chủ đề tay / bỏ qua chủ đề trong hàng chờ."""
    if not can_edit(marketing_role(request.user)):
        messages.error(request, 'Chỉ admin và manager được sửa hàng chờ chủ đề.')
        return redirect(reverse('article_list') + '?view=chu-de')
    action = request.POST.get('action')
    if action == 'add':
        title = (request.POST.get('title') or '').strip()[:200]
        if title:
            ContentTopic.objects.create(
                title=title,
                keyword=(request.POST.get('keyword') or '').strip()[:120],
                audience=(request.POST.get('audience') or '').strip()[:120],
                notes=(request.POST.get('notes') or '').strip()[:1000],
                created_by=request.user,
            )
            messages.success(request, 'Đã thêm chủ đề vào hàng chờ.')
        else:
            messages.error(request, 'Chủ đề cần có tiêu đề.')
    elif action in ('skip', 'restore'):
        topic = get_object_or_404(ContentTopic, pk=request.POST.get('topic_id'))
        topic.status = 'skipped' if action == 'skip' else 'pending'
        topic.save(update_fields=['status'])
    return redirect(reverse('article_list') + '?view=chu-de')
