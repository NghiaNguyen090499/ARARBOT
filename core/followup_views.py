"""
Trang "Nhắc lại khách" (`/nhac-lai/`) và API của nó.

Chế độ xem trước: bot đã quyết "nên nhắc" + câu đã soạn, nhân viên đọc rồi Gửi / Bỏ qua.
Mỗi lần Bỏ qua kèm lý do để chỉnh luật; tab "Không nhắc" cho thấy vì sao bot bỏ qua
khách — đó là chỗ khách hàng kiểm chứng phân loại trong tuần chạy thử.
"""
import json
import logging
from datetime import timedelta

from django.contrib.auth.decorators import login_required
from django.db.models import Count, Q
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, render
from django.utils import timezone
from django.views.decorators.http import require_http_methods

from .company_scope import can_manage_company, company_required, request_scope, scope_queryset
from .facebook_models import FacebookPage
from .followup import (
    DEFAULT_TEMPLATES,
    GROUP_LABELS,
    GROUPS,
    PRECHECK_TEXTS,
    BotUnavailable,
    _bot_post,
    cancel_for_session,
    compute_due_at,
    in_send_window,
    is_closing_ack,
    is_staff_message,
    latest_inbound,
    page_for_conversation,
    page_settings,
    process_follow_up,
    render_text,
    save_page_settings,
    send_follow_up,
    set_opt_out,
    trailing_inbound,
)
from .models import Conversation, FollowUp, Message

logger = logging.getLogger(__name__)

STATUS_FILTERS = {
    'pending_review': (FollowUp.STATUS_PENDING_REVIEW,),
    'scheduled': (FollowUp.STATUS_SCHEDULED,),
    'sent': (FollowUp.STATUS_SENT,),
    'skipped': (FollowUp.STATUS_SKIPPED,),
    'problem': (FollowUp.STATUS_FAILED, FollowUp.STATUS_EXPIRED),
    'cancelled': (FollowUp.STATUS_CANCELLED,),
}
SKIP_FEEDBACK = {
    'contacted_elsewhere': 'Khách đã liên hệ kênh khác',
    'already_closed': 'Đã chốt / đã có lịch',
    'wrong_group': 'Phân loại sai nhóm',
    'not_suitable': 'Không phù hợp để nhắc',
    'other': 'Lý do khác',
}
SAMPLE_VARS = {'xung_ho': 'anh/chị', 'ten': 'Minh', 'chu_de': 'đau khớp gối', 'hotline': '1900 633615'}


def _json(request):
    try:
        return json.loads(request.body or b'{}')
    except ValueError:
        return None


def _follow_ups(request):
    return scope_queryset(FollowUp.objects.all(), request)


def _pages(request):
    return scope_queryset(FacebookPage.objects.filter(is_active=True), request).order_by('page_name')


def _customer_name(conversation):
    metadata = conversation.metadata if isinstance(conversation.metadata, dict) else {}
    profile = getattr(conversation, 'customer_profile', None)
    return (
        (getattr(profile, 'name', '') or '')
        or metadata.get('customer_name') or metadata.get('user_name') or metadata.get('name')
        or conversation.user_id
    )


def _last_customer_text(follow_up):
    message = follow_up.last_customer_message
    return (message.text or '') if message else ''


def serialize_follow_up(follow_up):
    conversation = follow_up.conversation
    now = timezone.now()
    return {
        'id': str(follow_up.pk),
        'session_id': follow_up.session_id,
        'customer_name': _customer_name(conversation),
        'status': follow_up.status,
        'status_label': follow_up.get_status_display(),
        'mode': follow_up.mode,
        'group': follow_up.group,
        'group_label': GROUP_LABELS.get(follow_up.group, ''),
        'group_tags': (follow_up.bot_decision or {}).get('groupTags') or [],
        'reason_code': follow_up.reason_code,
        'reason_text': follow_up.reason_text,
        'evidence': (follow_up.bot_decision or {}).get('evidence') or [],
        'ad_click': bool((follow_up.ad_signal or {}).get('lastIsAdClick')),
        'last_customer_text': _last_customer_text(follow_up)[:300],
        'last_customer_message_at': follow_up.last_customer_message_at.isoformat(),
        'due_at': follow_up.due_at.isoformat(),
        'hard_deadline': follow_up.hard_deadline.isoformat(),
        'seconds_to_deadline': int((follow_up.hard_deadline - now).total_seconds()),
        'message_text': follow_up.message_text,
        'original_text': follow_up.original_text,
        'was_edited': follow_up.was_edited,
        'sent_at': follow_up.sent_at.isoformat() if follow_up.sent_at else None,
        'customer_replied_at': follow_up.customer_replied_at.isoformat() if follow_up.customer_replied_at else None,
        'decided_by': getattr(follow_up.decided_by, 'username', None),
        'skip_feedback': SKIP_FEEDBACK.get(follow_up.skip_feedback, follow_up.skip_feedback),
        'error': follow_up.error,
        'conversation_url': f'/c/{follow_up.session_id}',
    }


def _stats(queryset, days=7):
    since = timezone.now() - timedelta(days=days)
    recent = queryset.filter(created_at__gte=since)
    counts = recent.aggregate(
        sent=Count('id', filter=Q(status=FollowUp.STATUS_SENT)),
        replied=Count('id', filter=Q(status=FollowUp.STATUS_SENT, customer_replied_at__isnull=False)),
        skipped=Count('id', filter=Q(status=FollowUp.STATUS_SKIPPED)),
        problem=Count('id', filter=Q(status__in=(FollowUp.STATUS_FAILED, FollowUp.STATUS_EXPIRED))),
        edited=Count('id', filter=Q(status=FollowUp.STATUS_SENT, was_edited=True)),
        reviewer_skipped=Count('id', filter=Q(status=FollowUp.STATUS_SKIPPED, reason_code='reviewer_skip')),
    )
    counts['pending'] = queryset.filter(status=FollowUp.STATUS_PENDING_REVIEW).count()
    counts['scheduled'] = queryset.filter(status=FollowUp.STATUS_SCHEDULED).count()
    counts['reply_rate'] = round(counts['replied'] / counts['sent'] * 100) if counts['sent'] else None
    by_group = []
    for group in GROUPS:
        sent = recent.filter(status=FollowUp.STATUS_SENT, group=group)
        total = sent.count()
        replied = sent.filter(customer_replied_at__isnull=False).count()
        by_group.append({
            'group': group, 'label': GROUP_LABELS[group], 'sent': total,
            'replied': replied, 'rate': round(replied / total * 100) if total else None,
        })
    counts['by_group'] = by_group
    counts['days'] = days
    return counts


# ------------------------------------------------------------------ page

@login_required
@company_required
@require_http_methods(['GET'])
def followup_page(request):
    company, _ = request_scope(request)
    pages = list(_pages(request))
    page_cfgs = [
        {'page_id': p.page_id, 'page_name': p.page_name or p.page_id, 'settings': page_settings(p)}
        for p in pages
    ]
    context = {
        'stats': _stats(_follow_ups(request)),
        'unanswered_count': len(unanswered_items(request)),
        'can_manage': can_manage_company(request.user, company),
        'page_cfgs_json': json.dumps(page_cfgs, ensure_ascii=False),
        'group_labels_json': json.dumps(GROUP_LABELS, ensure_ascii=False),
        'skip_feedback': SKIP_FEEDBACK,
        'any_enabled': any(c['settings']['enabled'] for c in page_cfgs),
        'any_live': any(c['settings']['enabled'] and c['settings']['mode'] == 'live' for c in page_cfgs),
    }
    return render(request, 'core/followup.html', context)


# ------------------------------------------------------------------ đoạn hội thoại

THREAD_LIMIT = 12
_BOT_SOURCES = {'flowise-bot', 'stop-bot-handoff', 'fallback-bot', 'flowise_webhook', 'flowise_webhook_fallback',
                'draft-approved'}


def _sender(message, customer_name):
    raw = message.raw if isinstance(message.raw, dict) else {}
    if message.direction == 'in':
        return 'customer', customer_name or 'Khách'
    source = raw.get('source') or ''
    if source == 'followup':
        return 'followup', 'Tin nhắc tự động'
    if is_staff_message(message):
        agent = raw.get('agent_id')
        return 'staff', f'Nhân viên · {agent}' if agent and agent != 'current_agent' else 'Nhân viên'
    if source in _BOT_SOURCES or source == 'automation':
        return 'bot', 'Bot'
    return 'page', 'Trang'


@login_required
@company_required
@require_http_methods(['GET'])
def api_followup_thread(request):
    """Vài tin gần nhất của hội thoại để người duyệt thấy mạch chuyện trước khi gửi nhắc."""
    session_id = (request.GET.get('session') or '').strip()
    conversation = get_object_or_404(scope_queryset(Conversation.objects.all(), request), session_id=session_id)
    name = _customer_name(conversation)
    messages = [
        m for m in Message.objects.filter(session_id=session_id).order_by('-ts')[:THREAD_LIMIT * 2]
        if not (isinstance(m.raw, dict) and (m.raw.get('hidden_duplicate') or m.raw.get('test_only')))
    ][:THREAD_LIMIT]
    rows = []
    for m in reversed(messages):
        kind, label = _sender(m, name)
        rows.append({
            'id': str(m.id), 'kind': kind, 'label': label,
            'text': m.text or ('[Ảnh/tệp]' if m.attachments else ''),
            'ts': m.ts.isoformat() if m.ts else None,
            'is_ack': kind == 'customer' and is_closing_ack(m.text),
        })
    total = Message.objects.filter(session_id=session_id).count()
    return JsonResponse({'ok': True, 'messages': rows, 'more': max(0, total - len(rows))})


# ------------------------------------------------------------------ "Chờ trả lời"

UNANSWERED_MIN_WAIT = timedelta(minutes=15)


def unanswered_items(request, now=None):
    """Khách Facebook còn câu chưa ai trả lời (không tính câu chào kết thúc), trong 24h.

    Không phải việc của tin nhắc tự động — nhắc người đang chờ được trả lời là vô duyên —
    mà là việc nhân viên phải làm trước khi Facebook khoá cửa sổ 24h.
    """
    now = now or timezone.now()
    conversations = scope_queryset(Conversation.objects.all(), request).filter(
        channel='facebook', closed_at__isnull=True, last_message_at__gte=now - timedelta(hours=24),
    )
    items = []
    for conversation in conversations:
        trailing, last_out = trailing_inbound(conversation.session_id)
        open_msgs = [m for m in trailing if not is_closing_ack(m.text)]
        if not open_msgs:
            continue
        first_open, last_msg = open_msgs[0], trailing[-1]
        if now - first_open.ts < UNANSWERED_MIN_WAIT:
            continue
        deadline = last_msg.ts + timedelta(hours=24)
        if deadline <= now:
            continue
        items.append({
            'id': f'u-{conversation.session_id}',
            'session_id': conversation.session_id,
            'customer_name': _customer_name(conversation),
            'status': 'unanswered',
            'status_label': 'Chờ trả lời',
            'group': '', 'group_tags': [], 'evidence': [],
            'reason_text': 'Khách nhắn, chưa ai trả lời',
            'last_customer_text': ' / '.join((m.text or '') for m in open_msgs[-3:])[:300],
            'last_customer_message_at': last_msg.ts.isoformat(),
            'waiting_since': first_open.ts.isoformat(),
            'seconds_waiting': int((now - first_open.ts).total_seconds()),
            'hard_deadline': deadline.isoformat(),
            'seconds_to_deadline': int((deadline - now).total_seconds()),
            'conversation_url': f'/c/{conversation.session_id}',
            'mode': conversation.mode,
        })
    items.sort(key=lambda i: i['seconds_to_deadline'])
    return items


# ------------------------------------------------------------------ queue API

@login_required
@company_required
@require_http_methods(['GET'])
def api_followup_list(request):
    status = (request.GET.get('status') or 'pending_review').strip()
    if status == 'unanswered':
        items = unanswered_items(request)
        stats = _stats(_follow_ups(request))
        stats['unanswered'] = len(items)
        return JsonResponse({'ok': True, 'items': items, 'stats': stats, 'server_time': timezone.now().isoformat()})
    queryset = _follow_ups(request).select_related('conversation', 'last_customer_message', 'decided_by')
    if status in STATUS_FILTERS:
        queryset = queryset.filter(status__in=STATUS_FILTERS[status])
    groups = [g for g in (request.GET.get('groups') or '').split(',') if g in GROUPS]
    if groups and status not in ('skipped', 'cancelled', 'scheduled'):
        queryset = queryset.filter(group__in=groups)
    page_id = (request.GET.get('page_id') or '').strip()
    if page_id:
        queryset = queryset.filter(page_id=page_id)
    ordering = 'hard_deadline' if status in ('pending_review', 'scheduled') else '-updated_at'
    items = list(queryset.order_by(ordering)[:100])
    return JsonResponse({
        'ok': True,
        'items': [serialize_follow_up(f) for f in items],
        'stats': _stats(_follow_ups(request)),
        'server_time': timezone.now().isoformat(),
    })


def _open_follow_up(request, follow_up_id):
    return get_object_or_404(
        _follow_ups(request).select_related('conversation', 'last_customer_message'), pk=follow_up_id,
    )


@login_required
@company_required
@require_http_methods(['POST'])
def api_followup_send(request, follow_up_id):
    follow_up = _open_follow_up(request, follow_up_id)
    if follow_up.status != FollowUp.STATUS_PENDING_REVIEW:
        return JsonResponse({'ok': False, 'error': 'Tin này không còn chờ duyệt.'}, status=409)
    data = _json(request)
    if data is None:
        return JsonResponse({'ok': False, 'error': 'JSON không hợp lệ'}, status=400)
    text = (data.get('text') or follow_up.message_text or '').strip()
    if not text:
        return JsonResponse({'ok': False, 'error': 'Nội dung trống.'}, status=400)
    page = page_for_conversation(follow_up.conversation)
    cfg = page_settings(page) if page else None
    if cfg and not in_send_window(timezone.now(), cfg):
        return JsonResponse({
            'ok': False,
            'error': f"Ngoài khung giờ gửi {cfg['window_start']}–{cfg['window_end']}. Quay lại trong khung giờ rồi gửi.",
        }, status=409)
    follow_up = send_follow_up(follow_up, text, user=request.user)
    ok = follow_up.status == FollowUp.STATUS_SENT
    return JsonResponse(
        {'ok': ok, 'item': serialize_follow_up(follow_up),
         'error': None if ok else (follow_up.reason_text or follow_up.error or 'Gửi không thành công')},
        status=200 if ok else 409,
    )


@login_required
@company_required
@require_http_methods(['POST'])
def api_followup_skip(request, follow_up_id):
    follow_up = _open_follow_up(request, follow_up_id)
    if follow_up.status not in FollowUp.OPEN_STATUSES:
        return JsonResponse({'ok': False, 'error': 'Tin này đã xử lý rồi.'}, status=409)
    data = _json(request) or {}
    feedback = data.get('feedback') if data.get('feedback') in SKIP_FEEDBACK else 'other'
    follow_up.status = FollowUp.STATUS_SKIPPED
    follow_up.reason_code = 'reviewer_skip'
    follow_up.reason_text = f'Nhân viên bỏ qua: {SKIP_FEEDBACK[feedback]}'
    follow_up.skip_feedback = feedback
    follow_up.decided_by = request.user
    follow_up.save()
    if data.get('opt_out'):
        set_opt_out(follow_up.conversation, True)
    return JsonResponse({'ok': True, 'item': serialize_follow_up(follow_up)})


# ------------------------------------------------------------------ settings API

def _managed_page(request, page_id):
    company, _ = request_scope(request)
    if not can_manage_company(request.user, company):
        return None
    return _pages(request).filter(page_id=page_id).first()


@login_required
@company_required
@require_http_methods(['POST'])
def api_followup_settings(request, page_id):
    page = _managed_page(request, page_id)
    if page is None:
        return JsonResponse({'ok': False, 'error': 'Không có quyền sửa Page này.'}, status=403)
    data = _json(request)
    if not isinstance(data, dict):
        return JsonResponse({'ok': False, 'error': 'JSON không hợp lệ'}, status=400)
    for group, items in (data.get('templates') or {}).items():
        for template in (items if isinstance(items, list) else [items]):
            if template and not render_text(group, SAMPLE_VARS, {'templates': {group: [template]}}):
                return JsonResponse({
                    'ok': False,
                    'error': f'Mẫu nhóm {GROUP_LABELS.get(group, group)} dùng biến không hợp lệ hoặc quá dài.',
                }, status=400)
    cfg = save_page_settings(page, {**page_settings(page), **data})
    if not cfg['enabled']:
        FollowUp.objects.filter(page_id=page.page_id, status__in=FollowUp.OPEN_STATUSES).update(
            status=FollowUp.STATUS_CANCELLED, reason_code='disabled',
            reason_text=PRECHECK_TEXTS['disabled'], updated_at=timezone.now(),
        )
    return JsonResponse({'ok': True, 'settings': cfg})


@login_required
@company_required
@require_http_methods(['POST'])
def api_followup_template_preview(request):
    data = _json(request) or {}
    group = data.get('group')
    if group not in GROUPS:
        return JsonResponse({'ok': False, 'error': 'Nhóm không hợp lệ'}, status=400)
    templates = data.get('templates') or DEFAULT_TEMPLATES[group]
    cfg = {'templates': {group: templates if isinstance(templates, list) else [templates]}}
    variables = {**SAMPLE_VARS, **{k: v for k, v in (data.get('vars') or {}).items() if k in SAMPLE_VARS}}
    return JsonResponse({'ok': True, 'text': render_text(group, variables, cfg)})


@login_required
@company_required
@require_http_methods(['POST'])
def api_followup_dry_run(request):
    """Thử phân loại một hội thoại: bot đọc ngay bây giờ, không ghi gì, không gửi gì."""
    data = _json(request) or {}
    raw = str(data.get('session') or '').strip()
    session_id = raw.rsplit('/c/', 1)[-1].strip('/') if '/c/' in raw else raw
    conversation = scope_queryset(Conversation.objects.all(), request).filter(session_id=session_id).first()
    if conversation is None or conversation.channel != 'facebook':
        return JsonResponse({'ok': False, 'error': 'Không tìm thấy hội thoại Facebook này.'}, status=404)
    page = page_for_conversation(conversation)
    last_in = latest_inbound(session_id)
    if page is None or last_in is None:
        return JsonResponse({'ok': False, 'error': 'Hội thoại chưa có Page hoặc chưa có tin khách.'}, status=400)
    from .followup import ad_click_signal
    try:
        result = _bot_post(page, 'evaluate', {
            'followUpId': f'dry-{session_id}'[:64],
            'sessionId': session_id,
            'adClick': ad_click_signal(session_id, last_in),
            'staffQuietHours': page_settings(page)['staff_quiet_hours'],
            'dryRun': True,
        })
    except BotUnavailable as exc:
        return JsonResponse({'ok': False, 'error': f'Không gọi được bot ({exc}).'}, status=502)
    if result is None:
        return JsonResponse({'ok': False, 'error': 'Bot chưa có hội thoại này.'}, status=404)
    cfg = page_settings(page)
    text = render_text(result.get('group'), result.get('vars') or {}, cfg) if result.get('decision') == 'send' else None
    slot = compute_due_at(last_in.ts, cfg)
    return JsonResponse({
        'ok': True, 'result': result, 'text': text,
        'due_at': slot[0].isoformat() if slot else None,
        'group_label': GROUP_LABELS.get(result.get('group') or '', ''),
    })


# ------------------------------------------------------------------ conversation detail

@login_required
@company_required
@require_http_methods(['GET', 'POST'])
def api_conversation_followup(request, session_id):
    conversation = get_object_or_404(scope_queryset(Conversation.objects.all(), request), session_id=session_id)
    if request.method == 'POST':
        data = _json(request) or {}
        action = data.get('action')
        if action == 'cancel':
            cancel_for_session(session_id, 'reviewer_cancel')
        elif action == 'opt_out':
            set_opt_out(conversation, bool(data.get('value', True)))
        elif action == 'nudge':
            error = _nudge(conversation)
            if error:
                return JsonResponse({'ok': False, 'error': error}, status=400)
        else:
            return JsonResponse({'ok': False, 'error': 'Hành động không hợp lệ'}, status=400)
    return JsonResponse({'ok': True, **conversation_state(conversation)})


def _nudge(conversation):
    """"Nhắc ngay": tạo/đưa đợt im lặng hiện tại vào hàng chờ duyệt (không tự gửi)."""
    page = page_for_conversation(conversation)
    last_in = latest_inbound(conversation.session_id)
    if page is None or last_in is None:
        return 'Hội thoại chưa có Page hoặc chưa có tin khách.'
    now = timezone.now()
    hard_deadline = last_in.ts + timedelta(hours=24) - timedelta(minutes=page_settings(page)['safety_minutes'])
    if now >= hard_deadline:
        return 'Đã quá 24 giờ kể từ tin cuối của khách — Facebook không cho gửi.'
    follow_up, created = FollowUp.objects.get_or_create(
        session_id=conversation.session_id, last_customer_message=last_in,
        defaults={
            'company': conversation.company, 'conversation': conversation, 'page_id': page.page_id,
            'last_customer_message_at': last_in.ts, 'due_at': now, 'hard_deadline': hard_deadline,
            'mode': FollowUp.MODE_PREVIEW,
        },
    )
    if not created and follow_up.status not in (FollowUp.STATUS_SCHEDULED,):
        return f'Đợt im lặng này đã ở trạng thái "{follow_up.get_status_display()}".'
    follow_up.mode = FollowUp.MODE_PREVIEW
    follow_up.due_at = now
    follow_up.save(update_fields=['mode', 'due_at', 'updated_at'])
    process_follow_up(follow_up, now)
    follow_up.refresh_from_db()
    if follow_up.status != FollowUp.STATUS_PENDING_REVIEW:
        return f'Không nhắc: {follow_up.reason_text or follow_up.get_status_display()}'
    return None


def conversation_state(conversation):
    latest = (
        FollowUp.objects.filter(session_id=conversation.session_id)
        .select_related('conversation', 'last_customer_message', 'decided_by')
        .order_by('-created_at').first()
    )
    page = page_for_conversation(conversation) if conversation.channel == 'facebook' else None
    cfg = page_settings(page) if page else None
    return {
        'enabled': bool(cfg and cfg['enabled']),
        'mode': cfg['mode'] if cfg else None,
        'opt_out': bool((conversation.metadata or {}).get('followup_opt_out')),
        'latest': serialize_follow_up(latest) if latest else None,
    }
