"""
Nhận diện ý định (``/flowise-intents/``) — rà soát chất lượng bot trả lời tự động.

Hai thay đổi cốt lõi so với bản trước:

1. **Tenant-safe.** Trước đây view đọc thẳng ``FlowiseIntentRecord.objects``, tức
   mọi công ty nhìn thấy hội thoại của nhau. Giờ mọi truy vấn đi qua
   ``scope_queryset`` và view chi tiết kiểm tra ``assert_company_object``.
2. **Vòng lặp cải thiện khép kín.** Duyệt hàng loạt, và quan trọng hơn: đẩy câu
   khách đã duyệt thành ví dụ cho ``CompanyIntent`` — thứ trực tiếp làm matcher
   nhận đúng hơn ở lần sau.
"""
import csv
import json
from datetime import timedelta

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.db.models import Count, Q
from django.http import Http404, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.utils.dateparse import parse_date
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from core.company_scope import (
    assert_company_object,
    can_manage_company,
    company_required,
    request_scope,
    scope_queryset,
)
from core.kpi import mark_conversation_escalated, record_kpi_event
from core.models import CompanyIntent, FlowiseIntentRecord, IntentExample

VALID_REVIEW_STATUSES = {choice[0] for choice in FlowiseIntentRecord.REVIEW_STATUS_CHOICES}


def _parse_optional_bool(value):
    if value is None:
        return None
    normalized = str(value).strip().lower()
    if normalized in {'1', 'true', 'yes', 'y', 'on'}:
        return True
    if normalized in {'0', 'false', 'no', 'n', 'off'}:
        return False
    return None


def _records(request):
    return scope_queryset(FlowiseIntentRecord.objects.all(), request)


def _apply_filters(records, params):
    """Lọc theo query string. Trả về (queryset, các giá trị đã chuẩn hoá)."""
    search = (params.get('q') or '').strip()
    channel = (params.get('channel') or '').strip()
    review_status = (params.get('review_status') or '').strip()
    intent = (params.get('intent') or '').strip()
    stop_bot = _parse_optional_bool((params.get('stop_bot') or '').strip())
    date_from = parse_date((params.get('from') or '').strip())
    date_to = parse_date((params.get('to') or '').strip())

    if search:
        records = records.filter(
            Q(session_id__icontains=search)
            | Q(chat_id__icontains=search)
            | Q(intent__icontains=search)
            | Q(intent_detail__icontains=search)
            | Q(event_type__icontains=search)
            | Q(event_text__icontains=search)
            | Q(user_question__icontains=search)
            | Q(bot_response__icontains=search)
        )
    if channel:
        records = records.filter(channel=channel)
    if review_status in VALID_REVIEW_STATUSES:
        records = records.filter(review_status=review_status)
    else:
        review_status = ''
    if intent:
        records = records.filter(Q(intent=intent) | Q(intent_detail=intent))
    if stop_bot is not None:
        records = records.filter(stop_bot=stop_bot)
    if date_from:
        records = records.filter(created_at__date__gte=date_from)
    if date_to:
        records = records.filter(created_at__date__lte=date_to)

    return records, {
        'search_query': search,
        'channel': channel,
        'review_status': review_status,
        'intent': intent,
        'stop_bot': '' if stop_bot is None else ('1' if stop_bot else '0'),
        'date_from': (params.get('from') or '').strip(),
        'date_to': (params.get('to') or '').strip(),
    }


@login_required
@company_required
@require_http_methods(["GET"])
def flowise_intents_list(request):
    company, _ = request_scope(request)
    scoped = _records(request)
    records, filters = _apply_filters(scoped.select_related('reviewed_by'), request.GET)

    page_obj = Paginator(records.order_by('-created_at'), 30).get_page(request.GET.get('page', 1))

    counts = {
        row['review_status']: row['total']
        for row in scoped.values('review_status').annotate(total=Count('id'))
    }
    week_ago = timezone.now() - timedelta(days=7)
    top_intents = list(
        scoped.filter(created_at__gte=week_ago)
        .exclude(intent='')
        .values('intent')
        .annotate(total=Count('id'))
        .order_by('-total')[:8]
    )

    context = {
        'page_obj': page_obj,
        'review_status_choices': FlowiseIntentRecord.REVIEW_STATUS_CHOICES,
        'can_manage': can_manage_company(request.user, company),
        'total_records': scoped.count(),
        'pending_records': counts.get(FlowiseIntentRecord.REVIEW_STATUS_PENDING, 0),
        'approved_records': counts.get(FlowiseIntentRecord.REVIEW_STATUS_APPROVED, 0),
        'needs_human_records': counts.get(FlowiseIntentRecord.REVIEW_STATUS_NEEDS_HUMAN, 0),
        'rejected_records': counts.get(FlowiseIntentRecord.REVIEW_STATUS_REJECTED, 0),
        'week_records': scoped.filter(created_at__gte=week_ago).count(),
        'top_intents': top_intents,
        # Intent đang có để chọn khi đẩy câu khách thành ví dụ huấn luyện.
        'company_intents': list(
            CompanyIntent.objects.filter(company=company).values('id', 'key', 'name')
        ) if company else [],
        'export_query': request.GET.urlencode(),
        **filters,
    }
    return render(request, 'core/flowise_intents.html', context)


def _get_record(request, record_id):
    record = get_object_or_404(
        FlowiseIntentRecord.objects.select_related('conversation', 'reviewed_by'), id=record_id
    )
    if not assert_company_object(record, request):
        raise Http404('Bản ghi không thuộc công ty của bạn.')
    return record


def _apply_review(record, user, status, auto_reply, note):
    """Ghi đánh giá và phát KPI event. Dùng chung cho form chi tiết và duyệt hàng loạt."""
    record.review_status = status
    record.auto_reply_acceptable = auto_reply
    record.review_note = note

    if status == FlowiseIntentRecord.REVIEW_STATUS_PENDING and auto_reply is None and not note:
        record.reviewed_by = None
        record.reviewed_at = None
    else:
        record.reviewed_by = user
        record.reviewed_at = timezone.now()

    record.save(update_fields=[
        'review_status', 'auto_reply_acceptable', 'review_note',
        'reviewed_by', 'reviewed_at', 'updated_at',
    ])

    if auto_reply is False or status in {
        FlowiseIntentRecord.REVIEW_STATUS_NEEDS_HUMAN,
        FlowiseIntentRecord.REVIEW_STATUS_REJECTED,
    }:
        record_kpi_event(
            'conversation_flagged',
            conversation=record.conversation,
            session_id=record.session_id,
            actor_type='human',
            source='flowise_intent_review',
            metadata={
                'flowise_intent_record_id': str(record.id),
                'review_status': status,
                'auto_reply_acceptable': auto_reply,
                'review_note': note,
            },
        )
    if status == FlowiseIntentRecord.REVIEW_STATUS_NEEDS_HUMAN:
        mark_conversation_escalated(
            record.conversation,
            reason='flowise_intent_review_needs_human',
            source='flowise_intent_review',
            actor_type='human',
            metadata={'flowise_intent_record_id': str(record.id)},
        )


@login_required
@company_required
@require_http_methods(["GET", "POST"])
def flowise_intent_detail(request, record_id):
    record = _get_record(request, record_id)
    company, _ = request_scope(request)

    if request.method == 'POST':
        next_status = (request.POST.get('review_status') or '').strip()
        if next_status not in VALID_REVIEW_STATUSES:
            next_status = FlowiseIntentRecord.REVIEW_STATUS_PENDING
        _apply_review(
            record,
            request.user,
            next_status,
            _parse_optional_bool(request.POST.get('auto_reply_acceptable')),
            (request.POST.get('review_note') or '').strip(),
        )
        messages.success(request, 'Đã cập nhật đánh giá.')
        return redirect('flowise_intent_detail', record_id=record.id)

    try:
        payload_json = json.dumps(record.payload or {}, ensure_ascii=False, indent=2)
    except (TypeError, ValueError):
        payload_json = '{}'

    context = {
        'record': record,
        'payload_json': payload_json,
        'review_status_choices': FlowiseIntentRecord.REVIEW_STATUS_CHOICES,
        'can_manage': can_manage_company(request.user, company),
        'company_intents': list(
            CompanyIntent.objects.filter(company=company).values('id', 'key', 'name')
        ) if company else [],
    }
    return render(request, 'core/flowise_intent_detail.html', context)


@login_required
@company_required
@require_POST
def api_bulk_review(request):
    """Duyệt nhiều bản ghi một lượt — rà soát hàng trăm dòng mà không phải mở từng trang."""
    try:
        data = json.loads(request.body or '{}')
    except (TypeError, ValueError):
        return JsonResponse({'ok': False, 'error': 'Dữ liệu JSON không hợp lệ.'}, status=400)

    status = str(data.get('review_status') or '').strip()
    if status not in VALID_REVIEW_STATUSES:
        return JsonResponse({'ok': False, 'error': 'Trạng thái duyệt không hợp lệ.'}, status=400)

    ids = [str(item) for item in (data.get('ids') or []) if str(item).strip()]
    if not ids:
        return JsonResponse({'ok': False, 'error': 'Chưa chọn bản ghi nào.'}, status=400)

    note = str(data.get('review_note') or '').strip()
    auto_reply = _parse_optional_bool(data.get('auto_reply_acceptable'))

    records = list(_records(request).filter(id__in=ids).select_related('conversation'))
    for record in records:
        _apply_review(record, request.user, status, auto_reply, note)

    return JsonResponse({
        'ok': True, 'updated': len(records),
        'message': f'Đã cập nhật {len(records)} bản ghi.',
    }, json_dumps_params={'ensure_ascii': False})


@login_required
@company_required
@require_POST
def api_promote_to_example(request):
    """
    Biến câu khách thật thành ví dụ huấn luyện cho một intent.

    Đây là mắt xích khiến trang này có ích lâu dài: mỗi câu bot hiểu sai, sau khi
    người thật gán đúng intent, sẽ làm bộ nhận diện tốt lên ở lần sau.
    """
    company, _ = request_scope(request)
    if company is None:
        return JsonResponse({'ok': False, 'error': 'Superuser cần chọn công ty cụ thể.'}, status=400)
    if not can_manage_company(request.user, company):
        return JsonResponse({'ok': False, 'error': 'Bạn không có quyền sửa intent.'}, status=403)

    try:
        data = json.loads(request.body or '{}')
    except (TypeError, ValueError):
        return JsonResponse({'ok': False, 'error': 'Dữ liệu JSON không hợp lệ.'}, status=400)

    intent = CompanyIntent.objects.filter(company=company, pk=data.get('intent_id')).first()
    if intent is None:
        return JsonResponse({'ok': False, 'error': 'Intent không tồn tại trong công ty này.'}, status=404)

    ids = [str(item) for item in (data.get('ids') or []) if str(item).strip()]
    texts = [
        (record.user_question or record.event_text or '').strip()
        for record in _records(request).filter(id__in=ids)
    ]
    texts = [text for text in texts if text]
    if not texts:
        return JsonResponse(
            {'ok': False, 'error': 'Các bản ghi đã chọn không có câu hỏi của khách để lấy làm ví dụ.'},
            status=400,
        )

    added = 0
    for text in texts:
        _, created = IntentExample.objects.get_or_create(
            intent=intent, text=text[:1000], defaults={'source': 'review'},
        )
        added += int(created)

    if added:
        intent.status = CompanyIntent.STATUS_DRAFT
        intent.save(update_fields=['status', 'updated_at'])

    return JsonResponse({
        'ok': True, 'added': added, 'intent': intent.name,
        'message': f'Đã thêm {added} ví dụ vào intent “{intent.name}”. Nhớ publish lại để bot dùng.'
        if added else 'Các câu này đã có sẵn trong intent.',
    }, json_dumps_params={'ensure_ascii': False})


@login_required
@company_required
@require_GET
def flowise_intents_export(request):
    """Xuất đúng tập đang lọc để phân tích ngoài hệ thống."""
    records, _ = _apply_filters(_records(request).select_related('reviewed_by'), request.GET)

    response = HttpResponse(content_type='text/csv; charset=utf-8')
    response['Content-Disposition'] = 'attachment; filename="nhan-dien-y-dinh.csv"'
    response.write('﻿')  # BOM cho Excel

    writer = csv.writer(response)
    writer.writerow([
        'Thời điểm', 'Kênh', 'Session', 'Ý định', 'Chi tiết', 'Độ tự tin',
        'Câu khách', 'Bot trả lời', 'Dừng bot', 'Trạng thái duyệt', 'Người duyệt', 'Ghi chú',
    ])
    for record in records.order_by('-created_at')[:5000]:
        writer.writerow([
            record.created_at.strftime('%d/%m/%Y %H:%M'),
            record.channel,
            record.session_id,
            record.intent,
            record.intent_detail,
            '' if record.confidence is None else round(record.confidence, 3),
            (record.user_question or '').replace('\n', ' '),
            (record.bot_response or '').replace('\n', ' '),
            {True: 'Có', False: 'Không', None: ''}[record.stop_bot],
            record.get_review_status_display(),
            getattr(record.reviewed_by, 'username', ''),
            (record.review_note or '').replace('\n', ' '),
        ])
    return response
