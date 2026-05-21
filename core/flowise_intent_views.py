"""
Views for managing Flowise intent callback records.
"""
import json

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.db.models import Q
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_http_methods

from core.kpi import mark_conversation_escalated, record_kpi_event
from core.models import FlowiseIntentRecord


def _parse_optional_bool(value):
    if value is None:
        return None
    normalized = str(value).strip().lower()
    if normalized in {'1', 'true', 'yes', 'y', 'on'}:
        return True
    if normalized in {'0', 'false', 'no', 'n', 'off'}:
        return False
    return None


@login_required
@require_http_methods(["GET"])
def flowise_intents_list(request):
    search_query = (request.GET.get('q') or '').strip()
    channel = (request.GET.get('channel') or '').strip()
    review_status = (request.GET.get('review_status') or '').strip()
    stop_bot_raw = (request.GET.get('stop_bot') or '').strip()
    stop_bot_filter = _parse_optional_bool(stop_bot_raw)
    page_num = request.GET.get('page', 1)

    records = FlowiseIntentRecord.objects.select_related('reviewed_by')

    if search_query:
        records = records.filter(
            Q(session_id__icontains=search_query) |
            Q(chat_id__icontains=search_query) |
            Q(intent__icontains=search_query) |
            Q(intent_detail__icontains=search_query) |
            Q(event_type__icontains=search_query) |
            Q(event_text__icontains=search_query) |
            Q(user_question__icontains=search_query) |
            Q(bot_response__icontains=search_query)
        )

    if channel:
        records = records.filter(channel=channel)

    valid_statuses = {choice[0] for choice in FlowiseIntentRecord.REVIEW_STATUS_CHOICES}
    if review_status in valid_statuses:
        records = records.filter(review_status=review_status)
    else:
        review_status = ''

    if stop_bot_filter is not None:
        records = records.filter(stop_bot=stop_bot_filter)
        stop_bot_raw = '1' if stop_bot_filter else '0'
    else:
        stop_bot_raw = ''

    records = records.order_by('-created_at')
    paginator = Paginator(records, 30)
    page_obj = paginator.get_page(page_num)

    total_records = FlowiseIntentRecord.objects.count()
    pending_records = FlowiseIntentRecord.objects.filter(
        review_status=FlowiseIntentRecord.REVIEW_STATUS_PENDING
    ).count()
    approved_records = FlowiseIntentRecord.objects.filter(
        review_status=FlowiseIntentRecord.REVIEW_STATUS_APPROVED
    ).count()
    needs_human_records = FlowiseIntentRecord.objects.filter(
        review_status=FlowiseIntentRecord.REVIEW_STATUS_NEEDS_HUMAN
    ).count()
    rejected_records = FlowiseIntentRecord.objects.filter(
        review_status=FlowiseIntentRecord.REVIEW_STATUS_REJECTED
    ).count()

    context = {
        'page_obj': page_obj,
        'search_query': search_query,
        'channel': channel,
        'review_status': review_status,
        'stop_bot': stop_bot_raw,
        'review_status_choices': FlowiseIntentRecord.REVIEW_STATUS_CHOICES,
        'total_records': total_records,
        'pending_records': pending_records,
        'approved_records': approved_records,
        'needs_human_records': needs_human_records,
        'rejected_records': rejected_records,
    }
    return render(request, 'core/flowise_intents.html', context)


@login_required
@require_http_methods(["GET", "POST"])
def flowise_intent_detail(request, record_id):
    record = get_object_or_404(
        FlowiseIntentRecord.objects.select_related('conversation', 'reviewed_by'),
        id=record_id
    )

    if request.method == 'POST':
        valid_statuses = {choice[0] for choice in FlowiseIntentRecord.REVIEW_STATUS_CHOICES}
        next_status = (request.POST.get('review_status') or '').strip()
        if next_status not in valid_statuses:
            next_status = FlowiseIntentRecord.REVIEW_STATUS_PENDING

        next_auto_reply = _parse_optional_bool(request.POST.get('auto_reply_acceptable'))
        next_note = (request.POST.get('review_note') or '').strip()

        record.review_status = next_status
        record.auto_reply_acceptable = next_auto_reply
        record.review_note = next_note

        if (
            next_status == FlowiseIntentRecord.REVIEW_STATUS_PENDING and
            next_auto_reply is None and
            not next_note
        ):
            record.reviewed_by = None
            record.reviewed_at = None
        else:
            record.reviewed_by = request.user
            record.reviewed_at = timezone.now()

        record.save(update_fields=[
            'review_status',
            'auto_reply_acceptable',
            'review_note',
            'reviewed_by',
            'reviewed_at',
            'updated_at',
        ])
        if next_auto_reply is False or next_status in {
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
                    'review_status': next_status,
                    'auto_reply_acceptable': next_auto_reply,
                    'review_note': next_note,
                },
            )
        if next_status == FlowiseIntentRecord.REVIEW_STATUS_NEEDS_HUMAN:
            mark_conversation_escalated(
                record.conversation,
                reason='flowise_intent_review_needs_human',
                source='flowise_intent_review',
                actor_type='human',
                metadata={'flowise_intent_record_id': str(record.id)},
            )
        messages.success(request, 'Da cap nhat danh gia intent thanh cong.')
        return redirect('flowise_intent_detail', record_id=record.id)

    try:
        payload_json = json.dumps(record.payload or {}, ensure_ascii=False, indent=2)
    except Exception:
        payload_json = '{}'

    context = {
        'record': record,
        'payload_json': payload_json,
        'review_status_choices': FlowiseIntentRecord.REVIEW_STATUS_CHOICES,
    }
    return render(request, 'core/flowise_intent_detail.html', context)
