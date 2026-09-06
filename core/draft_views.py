"""
Trang duyệt tin: đọc câu AI đã soạn, sửa nếu cần, rồi mới gửi cho khách.

Mục đích không chỉ là thay thao tác copy-paste. Mỗi lần duyệt để lại một dấu
vết "câu này gửi nguyên văn" hay "phải sửa" — gom lại thành tỉ lệ duyệt thẳng,
là căn cứ định lượng để quyết định khi nào tắt duyệt và cho bot chạy tự động.
"""
import json
import logging
from datetime import timedelta

from django.contrib.auth.decorators import login_required
from django.db.models import Count, Q
from django.http import JsonResponse
from django.shortcuts import render
from django.utils import timezone
from django.views.decorators.http import require_http_methods

from .company_scope import company_required, request_scope, scope_queryset
from .draft_utils import (
    approve_draft,
    expire_overdue_drafts,
    draft_expiry_minutes,
    recent_messages_for_draft,
    reject_draft,
    serialize_draft,
)
from .models import Conversation, MessageDraft

logger = logging.getLogger(__name__)

MAX_PAGE_SIZE = 50


def _drafts_for_request(request):
    return scope_queryset(MessageDraft.objects.all(), request)


def _parse_json(request):
    if not request.body:
        return {}
    try:
        return json.loads(request.body)
    except json.JSONDecodeError:
        return None


@login_required
@company_required
@require_http_methods(["GET"])
def draft_review(request):
    """Trang `/duyet-tin/`. Dữ liệu nạp qua API để nút duyệt không phải reload."""
    company, _ = request_scope(request)
    expire_overdue_drafts(company=company)

    drafts = _drafts_for_request(request)
    counts = drafts.aggregate(
        pending=Count('id', filter=Q(status=MessageDraft.STATUS_PENDING)),
        stale=Count('id', filter=Q(status=MessageDraft.STATUS_STALE)),
        approved=Count('id', filter=Q(status=MessageDraft.STATUS_APPROVED)),
        edited=Count('id', filter=Q(status=MessageDraft.STATUS_EDITED)),
        rejected=Count('id', filter=Q(status=MessageDraft.STATUS_REJECTED)),
    )

    sent_total = (counts['approved'] or 0) + (counts['edited'] or 0)
    straight_through = round(counts['approved'] / sent_total * 100) if sent_total else None

    context = {
        'company': company,
        'draft_counts': counts,
        'open_count': (counts['pending'] or 0) + (counts['stale'] or 0),
        'sent_total': sent_total,
        'straight_through_rate': straight_through,
        'expiry_minutes': draft_expiry_minutes(),
    }
    return render(request, 'core/draft_review.html', context)


@login_required
@company_required
@require_http_methods(["GET"])
def api_draft_list(request):
    """
    Danh sách nháp.

    ``status=open`` (mặc định) là hàng đợi cần xử lý; ``status=all`` hoặc một
    trạng thái cụ thể dùng để soi lại lịch sử đã duyệt.
    """
    company, _ = request_scope(request)
    expire_overdue_drafts(company=company)

    drafts = _drafts_for_request(request).select_related('reviewed_by')

    status = (request.GET.get('status') or 'open').strip()
    if status == 'open':
        drafts = drafts.filter(status__in=MessageDraft.OPEN_STATUSES)
    elif status and status != 'all':
        drafts = drafts.filter(status=status)

    channel = (request.GET.get('channel') or '').strip()
    if channel:
        drafts = drafts.filter(channel=channel)

    query = (request.GET.get('q') or '').strip()
    if query:
        drafts = drafts.filter(
            Q(session_id__icontains=query)
            | Q(source_text__icontains=query)
            | Q(original_text__icontains=query)
        )

    try:
        limit = min(MAX_PAGE_SIZE, max(1, int(request.GET.get('limit', 25))))
    except (TypeError, ValueError):
        limit = 25

    # Hàng đợi xếp theo thời gian chờ: ai đợi lâu nhất lên đầu. Lịch sử thì
    # ngược lại, mới nhất lên đầu.
    drafts = drafts.order_by('created_at' if status == 'open' else '-created_at')[:limit]

    draft_list = list(drafts)
    conversations = {
        c.session_id: c
        for c in Conversation.objects.filter(
            session_id__in=[d.session_id for d in draft_list]
        )
    }

    return JsonResponse({
        'ok': True,
        'drafts': [
            serialize_draft(d, conversation=conversations.get(d.session_id))
            for d in draft_list
        ],
        'server_time': timezone.now().isoformat(),
    })


@login_required
@company_required
@require_http_methods(["GET"])
def api_draft_detail(request, draft_id):
    """Một nháp kèm vài tin gần nhất để người duyệt nắm ngữ cảnh."""
    draft = _drafts_for_request(request).filter(id=draft_id).first()
    if not draft:
        return JsonResponse({'ok': False, 'error': 'Không tìm thấy bản nháp.'}, status=404)

    conversation = Conversation.objects.filter(session_id=draft.session_id).first()
    return JsonResponse({
        'ok': True,
        'draft': serialize_draft(draft, conversation=conversation),
        'messages': recent_messages_for_draft(draft),
    })


@login_required
@company_required
@require_http_methods(["POST"])
def api_draft_approve(request, draft_id):
    """Duyệt và gửi. Body tuỳ chọn ``{"text": "..."}`` nếu người duyệt đã sửa."""
    data = _parse_json(request)
    if data is None:
        return JsonResponse({'ok': False, 'error': 'Invalid JSON'}, status=400)

    # Lọc theo công ty trước khi khoá dòng: không cho duyệt nháp của tenant khác.
    if not _drafts_for_request(request).filter(id=draft_id).exists():
        return JsonResponse({'ok': False, 'error': 'Không tìm thấy bản nháp.'}, status=404)

    ok, result = approve_draft(draft_id, request.user, text=data.get('text'))
    if ok:
        return JsonResponse({'ok': True, **result})

    status = {
        'not_found': 404,
        'no_conversation': 404,
        'already_resolved': 409,
        'empty_text': 400,
        'too_long': 400,
        'messaging_window': 400,
        'duplicate': 400,
    }.get(result.get('error_code'), 500)
    return JsonResponse({'ok': False, **result}, status=status)


@login_required
@company_required
@require_http_methods(["POST"])
def api_draft_reject(request, draft_id):
    """Bỏ qua nháp — nhân viên sẽ tự trả lời hoặc không trả lời."""
    data = _parse_json(request)
    if data is None:
        return JsonResponse({'ok': False, 'error': 'Invalid JSON'}, status=400)

    if not _drafts_for_request(request).filter(id=draft_id).exists():
        return JsonResponse({'ok': False, 'error': 'Không tìm thấy bản nháp.'}, status=404)

    ok, result = reject_draft(draft_id, request.user, note=data.get('note', ''))
    if ok:
        return JsonResponse({'ok': True, **result})

    status = 409 if result.get('error_code') == 'already_resolved' else 404
    return JsonResponse({'ok': False, **result}, status=status)


@login_required
@company_required
@require_http_methods(["GET"])
def api_draft_stats(request):
    """
    Số liệu để tự đánh giá AI: bao nhiêu câu gửi nguyên văn, bao nhiêu phải sửa.

    Đây là câu trả lời cho "khi nào thì cho bot chạy tự động được".
    """
    try:
        days = max(1, min(90, int(request.GET.get('days', 7))))
    except (TypeError, ValueError):
        days = 7

    since = timezone.now() - timedelta(days=days)
    drafts = _drafts_for_request(request).filter(created_at__gte=since)

    by_status = {
        row['status']: row['total']
        for row in drafts.values('status').annotate(total=Count('id'))
    }

    approved = by_status.get(MessageDraft.STATUS_APPROVED, 0)
    edited = by_status.get(MessageDraft.STATUS_EDITED, 0)
    rejected = by_status.get(MessageDraft.STATUS_REJECTED, 0)
    reviewed = approved + edited + rejected

    return JsonResponse({
        'ok': True,
        'days': days,
        'total': sum(by_status.values()),
        'by_status': by_status,
        'reviewed': reviewed,
        # Tỉ lệ gửi nguyên văn trên tổng số nháp người đã thực sự phán xét.
        # Bỏ qua stale/expired vì đó là lỗi vận hành, không phải lỗi của AI.
        'straight_through_rate': round(approved / reviewed * 100, 1) if reviewed else None,
        'edit_rate': round(edited / reviewed * 100, 1) if reviewed else None,
        'reject_rate': round(rejected / reviewed * 100, 1) if reviewed else None,
    })
