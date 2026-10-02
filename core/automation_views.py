"""
Automation (``/automations/``) — luật tự động hoá và nhãn phân loại của công ty.

Trang cũ chỉ là ba thẻ playbook tĩnh, không lưu gì và không chạy gì. Ở đây mỗi
luật là dữ liệu thật (``AutomationRule``), được engine ``core/automation.py``
chạy trên tin nhắn thật, và mỗi lần chạy đều để lại dấu vết (``AutomationRun``)
để người dùng kiểm chứng.
"""
import json
from datetime import timedelta

from django.contrib.auth.decorators import login_required
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, render
from django.utils import timezone
from django.views.decorators.http import require_GET, require_POST

from .automation import ACTION_SPECS, describe_rule, normalize_actions, normalize_conditions, simulate, ui_schema
from .company_scope import (
    can_manage_company,
    request_scope,
    require_manage_company,
    scope_queryset,
    workspace_required,
)
from .models import AutomationRule, AutomationRun, Label

# Playbook dựng sẵn: một cú click ra luật thật, người dùng sửa lại rồi bật.
PLAYBOOKS = [
    {
        'slug': 'hot_lead',
        'title': 'Bắt lead nóng',
        'summary': 'Khách nhắn ý định mua kèm số điện thoại → gắn nhãn ưu tiên và chuyển Sales.',
        'rule': {
            'name': 'Bắt lead nóng',
            'trigger': 'message_in',
            'conditions': [
                {'field': 'message_text', 'op': 'regex', 'value': r'(mua|đặt|chốt|lấy|order)'},
                {'field': 'customer_phone', 'op': 'not_empty', 'value': ''},
            ],
            'actions': [
                {'type': 'add_label', 'label': 'Lead nóng'},
                {'type': 'handoff_human', 'reason': 'Khách có ý định mua và đã để lại số'},
            ],
        },
    },
    {
        'slug': 'ask_human',
        'title': 'Khách đòi gặp người thật',
        'summary': 'Nhận ra câu xin gặp nhân viên → chuyển ngay khỏi chế độ bot.',
        'rule': {
            'name': 'Khách đòi gặp người thật',
            'trigger': 'message_in',
            'conditions': [
                {'field': 'message_text', 'op': 'regex',
                 'value': r'(gặp nhân viên|nói chuyện với người|tư vấn viên|gặp người thật|cho mình gặp)'},
            ],
            'actions': [
                {'type': 'handoff_human', 'reason': 'Khách yêu cầu gặp nhân viên'},
                {'type': 'add_label', 'label': 'Cần người thật'},
            ],
            'stop_after_match': True,
        },
    },
    {
        'slug': 'low_confidence',
        'title': 'Bot không chắc chắn',
        'summary': 'Độ tự tin dưới 0.5 → gắn cờ để người thật rà lại, tránh trả lời sai.',
        'rule': {
            'name': 'Bot không chắc chắn',
            'trigger': 'bot_unsure',
            'conditions': [{'field': 'confidence', 'op': 'lt', 'value': '0.5'}],
            'actions': [
                {'type': 'add_label', 'label': 'Cần rà soát'},
                {'type': 'handoff_human', 'reason': 'Bot trả lời với độ tự tin thấp'},
            ],
        },
    },
    {
        'slug': 'complaint',
        'title': 'Phát hiện khiếu nại',
        'summary': 'Từ khoá phàn nàn → gắn nhãn và chuyển người thật xử lý trước khi leo thang.',
        'rule': {
            'name': 'Phát hiện khiếu nại',
            'trigger': 'message_in',
            'conditions': [
                {'field': 'message_text', 'op': 'regex',
                 'value': r'(khiếu nại|tệ|lừa đảo|thất vọng|đòi hoàn tiền|báo công an)'},
            ],
            'actions': [
                {'type': 'add_label', 'label': 'Khiếu nại'},
                {'type': 'handoff_human', 'reason': 'Phát hiện dấu hiệu khiếu nại'},
            ],
            'stop_after_match': True,
        },
    },
]


def _json_body(request):
    try:
        return json.loads(request.body or '{}')
    except (TypeError, ValueError):
        return None


def _rules(request):
    return scope_queryset(AutomationRule.objects.all(), request)


def _get_rule(request, rule_id):
    return get_object_or_404(_rules(request), pk=rule_id)


def serialize_rule(rule):
    return {
        'id': str(rule.id),
        'name': rule.name,
        'description': rule.description,
        'trigger': rule.trigger,
        'trigger_label': rule.get_trigger_display(),
        'conditions': rule.conditions or [],
        'actions': rule.actions or [],
        'priority': rule.priority,
        'stop_after_match': rule.stop_after_match,
        'is_active': rule.is_active,
        'run_count': rule.run_count,
        'last_run_at': rule.last_run_at.isoformat() if rule.last_run_at else '',
        'summary': describe_rule(rule),
    }


def serialize_label(label):
    return {
        'id': label.id,
        'name': label.name,
        'description': label.description,
        'keywords': label.keywords or [],
        'priority': label.priority,
        'is_active': label.is_active,
    }


@login_required
@workspace_required
def automation_hub(request):
    company, _ = request_scope(request)
    rules = _rules(request).order_by('priority', 'name')
    labels = scope_queryset(Label.objects.all(), request).order_by('-priority', 'name')
    runs = (
        scope_queryset(AutomationRun.objects.select_related('rule'), request)
        .order_by('-created_at')[:25]
    )

    day_ago = timezone.now() - timedelta(hours=24)
    context = {
        'company': company,
        'can_manage': can_manage_company(request.user, company),
        'rules': [serialize_rule(rule) for rule in rules],
        'labels': [serialize_label(label) for label in labels],
        'runs': runs,
        'schema': ui_schema(),
        'playbooks': PLAYBOOKS,
        'trigger_choices': AutomationRule.TRIGGER_CHOICES,
        'action_specs': ACTION_SPECS,
        'rules_total': rules.count(),
        'rules_active': rules.filter(is_active=True).count(),
        'runs_today': scope_queryset(AutomationRun.objects.all(), request)
                      .filter(created_at__gte=day_ago).count(),
        'labels_total': labels.count(),
    }
    return render(request, 'core/automation_hub.html', context)


@login_required
@workspace_required
@require_POST
def api_rule_save(request, rule_id=None):
    """Tạo mới (không có ``rule_id``) hoặc cập nhật một luật."""
    denied = require_manage_company(request)
    if denied:
        return denied

    company, _ = request_scope(request)
    data = _json_body(request)
    if data is None:
        return JsonResponse({'ok': False, 'error': 'Dữ liệu JSON không hợp lệ.'}, status=400)

    name = str(data.get('name') or '').strip()[:160]
    if not name:
        return JsonResponse({'ok': False, 'error': 'Vui lòng đặt tên cho luật.'}, status=400)

    trigger = str(data.get('trigger') or '').strip()
    if trigger not in dict(AutomationRule.TRIGGER_CHOICES):
        return JsonResponse({'ok': False, 'error': 'Sự kiện kích hoạt không hợp lệ.'}, status=400)

    actions = normalize_actions(data.get('actions'))
    if not actions:
        return JsonResponse(
            {'ok': False, 'error': 'Luật cần ít nhất một hành động hợp lệ.'}, status=400
        )

    values = {
        'name': name,
        'description': str(data.get('description') or '')[:2000],
        'trigger': trigger,
        'conditions': normalize_conditions(data.get('conditions')),
        'actions': actions,
        'priority': max(0, min(int(data.get('priority') or 100), 9999)),
        'stop_after_match': bool(data.get('stop_after_match')),
        'is_active': bool(data.get('is_active', True)),
    }

    if rule_id:
        rule = _get_rule(request, rule_id)
        for field, value in values.items():
            setattr(rule, field, value)
        rule.save(update_fields=[*values.keys(), 'updated_at'])
        message = 'Đã cập nhật luật.'
    else:
        if company is None:
            return JsonResponse({'ok': False, 'error': 'Superuser cần chọn công ty cụ thể.'}, status=400)
        rule = AutomationRule.objects.create(company=company, created_by=request.user, **values)
        message = 'Đã tạo luật mới.'

    return JsonResponse({'ok': True, 'rule': serialize_rule(rule), 'message': message},
                        json_dumps_params={'ensure_ascii': False})


@login_required
@workspace_required
@require_POST
def api_rule_toggle(request, rule_id):
    denied = require_manage_company(request)
    if denied:
        return denied

    rule = _get_rule(request, rule_id)
    rule.is_active = not rule.is_active
    rule.save(update_fields=['is_active', 'updated_at'])
    return JsonResponse({
        'ok': True,
        'rule': serialize_rule(rule),
        'message': 'Đã bật luật.' if rule.is_active else 'Đã tạm dừng luật.',
    }, json_dumps_params={'ensure_ascii': False})


@login_required
@workspace_required
@require_POST
def api_rule_delete(request, rule_id):
    denied = require_manage_company(request)
    if denied:
        return denied

    rule = _get_rule(request, rule_id)
    name = rule.name
    rule.delete()
    return JsonResponse({'ok': True, 'message': f'Đã xoá luật “{name}”.'},
                        json_dumps_params={'ensure_ascii': False})


@login_required
@workspace_required
@require_POST
def api_rule_apply_playbook(request):
    """Tạo luật từ playbook dựng sẵn, ở trạng thái **tắt** để người dùng xem lại trước."""
    denied = require_manage_company(request)
    if denied:
        return denied

    company, _ = request_scope(request)
    if company is None:
        return JsonResponse({'ok': False, 'error': 'Superuser cần chọn công ty cụ thể.'}, status=400)

    data = _json_body(request) or {}
    playbook = next((p for p in PLAYBOOKS if p['slug'] == str(data.get('slug') or '')), None)
    if playbook is None:
        return JsonResponse({'ok': False, 'error': 'Không có playbook này.'}, status=404)

    blueprint = playbook['rule']
    name = blueprint['name']
    if AutomationRule.objects.filter(company=company, name=name).exists():
        name = f"{name} ({AutomationRule.objects.filter(company=company).count() + 1})"

    rule = AutomationRule.objects.create(
        company=company,
        created_by=request.user,
        name=name[:160],
        description=playbook['summary'],
        trigger=blueprint['trigger'],
        conditions=normalize_conditions(blueprint['conditions']),
        actions=normalize_actions(blueprint['actions']),
        stop_after_match=blueprint.get('stop_after_match', False),
        is_active=False,
    )
    return JsonResponse({
        'ok': True,
        'rule': serialize_rule(rule),
        'message': 'Đã tạo luật từ playbook (đang tắt). Xem lại rồi bật.',
    }, json_dumps_params={'ensure_ascii': False})


@login_required
@workspace_required
@require_POST
def api_rule_simulate(request):
    company, _ = request_scope(request)
    if company is None:
        return JsonResponse({'ok': False, 'error': 'Superuser cần chọn công ty cụ thể.'}, status=400)

    data = _json_body(request) or {}
    trigger = str(data.get('trigger') or 'message_in')
    if trigger not in dict(AutomationRule.TRIGGER_CHOICES):
        return JsonResponse({'ok': False, 'error': 'Sự kiện kích hoạt không hợp lệ.'}, status=400)

    result = simulate(company, trigger, data.get('sample') or {})
    return JsonResponse({'ok': True, 'trigger': trigger, **result},
                        json_dumps_params={'ensure_ascii': False})


@login_required
@workspace_required
@require_GET
def api_rule_runs(request):
    runs = scope_queryset(AutomationRun.objects.select_related('rule'), request)
    rule_id = (request.GET.get('rule') or '').strip()
    if rule_id:
        runs = runs.filter(rule_id=rule_id)
    return JsonResponse({
        'ok': True,
        'runs': [
            {
                'id': str(run.id),
                'rule': run.rule.name,
                'session_id': run.session_id,
                'trigger': run.trigger,
                'results': run.results,
                'error': run.error,
                'created_at': run.created_at.isoformat(),
            }
            for run in runs.order_by('-created_at')[:50]
        ],
    }, json_dumps_params={'ensure_ascii': False})


# --- Nhãn phân loại ---------------------------------------------------------

@login_required
@workspace_required
@require_POST
def api_label_save(request, label_id=None):
    denied = require_manage_company(request)
    if denied:
        return denied

    company, _ = request_scope(request)
    data = _json_body(request)
    if data is None:
        return JsonResponse({'ok': False, 'error': 'Dữ liệu JSON không hợp lệ.'}, status=400)

    name = str(data.get('name') or '').strip()[:100]
    if not name:
        return JsonResponse({'ok': False, 'error': 'Nhãn cần có tên.'}, status=400)

    keywords = [
        str(kw).strip()[:120]
        for kw in (data.get('keywords') if isinstance(data.get('keywords'), list) else [])
        if str(kw).strip()
    ]
    values = {
        'name': name,
        'description': str(data.get('description') or '')[:2000],
        'keywords': keywords,
        'priority': max(0, min(int(data.get('priority') or 0), 9999)),
        'is_active': bool(data.get('is_active', True)),
    }

    scoped = scope_queryset(Label.objects.all(), request)
    if label_id:
        label = get_object_or_404(scoped, pk=label_id)
        clash = scoped.filter(name=name).exclude(pk=label.pk).exists()
    else:
        if company is None:
            return JsonResponse({'ok': False, 'error': 'Superuser cần chọn công ty cụ thể.'}, status=400)
        label = Label(company=company)
        clash = scoped.filter(name=name).exists()

    if clash:
        return JsonResponse({'ok': False, 'error': f'Đã có nhãn tên “{name}”.'}, status=400)

    for field, value in values.items():
        setattr(label, field, value)
    label.save()
    return JsonResponse({
        'ok': True, 'label': serialize_label(label),
        'message': 'Đã lưu nhãn.' if label_id else 'Đã tạo nhãn mới.',
    }, json_dumps_params={'ensure_ascii': False})


@login_required
@workspace_required
@require_POST
def api_label_delete(request, label_id):
    denied = require_manage_company(request)
    if denied:
        return denied

    label = get_object_or_404(scope_queryset(Label.objects.all(), request), pk=label_id)
    name = label.name
    label.delete()
    return JsonResponse({'ok': True, 'message': f'Đã xoá nhãn “{name}”.'},
                        json_dumps_params={'ensure_ascii': False})


@login_required
@workspace_required
@require_GET
def api_label_options(request):
    """Danh sách nhãn cho ô chọn trong form hành động."""
    labels = scope_queryset(Label.objects.filter(is_active=True), request).order_by('-priority', 'name')
    return JsonResponse(
        {'ok': True, 'labels': [serialize_label(label) for label in labels]},
        json_dumps_params={'ensure_ascii': False},
    )
