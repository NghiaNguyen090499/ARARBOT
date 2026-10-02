"""
Cấu hình bot (``/settings/``) — trang quản lý prompt và bộ bot của một công ty.

Khác bản cũ ở hai điểm quan trọng:

1. **Tenant-safe.** Bản cũ ``get_or_create(name='Default Bot', channel='web')``
   không kèm công ty, nên mọi công ty dùng chung một prompt và công ty vào sau
   ghi đè prompt của công ty vào trước. Ở đây mọi truy vấn đều đi qua
   ``scope_queryset`` / ``_get_bot``.
2. **Nhiều bot.** Mỗi kênh có thể có cấu hình riêng; danh sách hiển thị và sửa
   được ngay trên trang thay vì phải vào Django admin.
"""
import json
from datetime import timedelta

from django.contrib.auth.decorators import login_required
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, render
from django.utils import timezone
from django.views.decorators.http import require_GET, require_POST

from .bot_context import build_bot_instructions
from .company_scope import (
    can_manage_company,
    require_manage_company,
    request_scope,
    scope_queryset,
    workspace_required,
)
from .intent_studio import get_pack, render_persona, scope_for
from .models import (
    AutomationRule,
    BotConfig,
    BotDocument,
    CompanyIntent,
    Conversation,
    FlowiseIntentRecord,
    FlowiseLog,
)

CHANNEL_LABELS = dict(Conversation.CHANNEL_CHOICES)


@login_required
@workspace_required
def bot_ai_hub(request):
    """Một điểm bắt đầu duy nhất cho toàn bộ vòng đời Bot & AI."""
    company, sees_all = request_scope(request)
    bots = scope_queryset(BotConfig.objects.all(), request)
    documents = scope_queryset(BotDocument.objects.all(), request)
    intents = scope_queryset(CompanyIntent.objects.all(), request)
    rules = scope_queryset(AutomationRule.objects.all(), request)
    intent_records = scope_queryset(FlowiseIntentRecord.objects.all(), request)
    logs = scope_queryset(FlowiseLog.objects.all(), request)

    active_bots = bots.filter(is_active=True)
    bots_with_prompt = active_bots.exclude(prompt='')
    ready_documents = documents.filter(is_active=True, processing_status='ready')
    failed_documents = documents.filter(processing_status='failed')
    published_intents = intents.filter(
        status=CompanyIntent.STATUS_PUBLISHED,
        enabled=True,
    )
    trained_intents = published_intents.filter(
        examples__approved=True,
    ).distinct()
    active_rules = rules.filter(is_active=True)

    setup_steps = [
        {
            'number': 1,
            'title': 'Định hình bot',
            'description': 'Chọn kênh, vai trò và cách bot trả lời.',
            'metric': f'{bots_with_prompt.count()} bot có chỉ dẫn',
            'done': bots_with_prompt.exists(),
            'url_name': 'bot_settings',
            'cta': 'Cấu hình bot',
        },
        {
            'number': 2,
            'title': 'Nạp kiến thức',
            'description': 'Thêm chính sách, sản phẩm và câu hỏi thường gặp.',
            'metric': f'{ready_documents.count()} nguồn sẵn sàng',
            'done': ready_documents.exists(),
            'url_name': 'knowledge_hub',
            'cta': 'Mở kho tri thức',
        },
        {
            'number': 3,
            'title': 'Dạy ý định',
            'description': 'Cho bot biết khách đang muốn làm gì.',
            'metric': f'{trained_intents.count()} ý định đã có ví dụ',
            'done': trained_intents.exists(),
            'url_name': 'intent_studio',
            'cta': 'Huấn luyện ý định',
        },
        {
            'number': 4,
            'title': 'Tự động hoá',
            'description': 'Gắn nhãn, chuyển người và tạo lead theo luật.',
            'metric': f'{active_rules.count()} luật đang bật',
            'done': active_rules.exists(),
            'url_name': 'automation_hub',
            'cta': 'Thiết lập luật',
        },
    ]
    completed_steps = sum(1 for step in setup_steps if step['done'])
    next_step = next((step for step in setup_steps if not step['done']), None)

    week_ago = timezone.now() - timedelta(days=7)
    pending_reviews = intent_records.filter(
        review_status=FlowiseIntentRecord.REVIEW_STATUS_PENDING,
    ).count()
    recent_records = intent_records.filter(created_at__gte=week_ago)
    recent_approved = recent_records.filter(
        review_status=FlowiseIntentRecord.REVIEW_STATUS_APPROVED,
    ).count()
    recent_reviewed = recent_records.exclude(
        review_status=FlowiseIntentRecord.REVIEW_STATUS_PENDING,
    ).count()
    approval_rate = round(recent_approved * 100 / recent_reviewed) if recent_reviewed else None
    recent_logs = logs.filter(created_at__gte=week_ago)

    return render(request, 'core/bot_ai_hub.html', {
        'company': company,
        'sees_all': sees_all,
        'can_manage': can_manage_company(request.user, company),
        'setup_steps': setup_steps,
        'completed_steps': completed_steps,
        'completion_percent': completed_steps * 25,
        'next_step': next_step,
        'active_bots': active_bots.count(),
        'ready_documents': ready_documents.count(),
        'failed_documents': failed_documents.count(),
        'published_intents': published_intents.count(),
        'active_rules': active_rules.count(),
        'pending_reviews': pending_reviews,
        'approval_rate': approval_rate,
        'recent_logs': recent_logs.count(),
        'recent_log_errors': recent_logs.filter(is_error=True).count(),
    })


def _json_body(request):
    try:
        return json.loads(request.body or '{}')
    except (TypeError, ValueError):
        return None


def _get_bot(request, bot_id):
    """Lấy bot theo id nhưng chỉ trong phạm vi công ty của request."""
    return get_object_or_404(scope_queryset(BotConfig.objects.all(), request), pk=bot_id)


def serialize_bot(bot):
    documents = bot.documents.all()
    return {
        'id': str(bot.id),
        'name': bot.name,
        'channel': bot.channel,
        'channel_label': CHANNEL_LABELS.get(bot.channel, bot.channel),
        'prompt': bot.prompt,
        'prompt_length': len(bot.prompt or ''),
        'is_active': bot.is_active,
        'document_count': len(documents),
        'document_ready': sum(1 for doc in documents if doc.processing_status == 'ready'),
        'updated_at': bot.updated_at.isoformat() if bot.updated_at else '',
    }


@login_required
@workspace_required
def bot_settings(request):
    company, sees_all = request_scope(request)
    can_manage = can_manage_company(request.user, company)
    bots = list(
        scope_queryset(BotConfig.objects.all(), request)
        .prefetch_related('documents')
        .order_by('-is_active', 'channel', 'name')
    )

    # Công ty chưa có bot nào thì tạo sẵn một bot mặc định để người dùng có chỗ
    # gõ prompt ngay, thay vì nhìn trang trống.
    if not bots and company is not None and can_manage:
        bots = [BotConfig.objects.create(company=company, name='Default Bot', channel='web')]

    # Lĩnh vực nay nằm trên từng Page; bộ mặc định của tài khoản suy từ chính
    # catalog của nó. Company.industry chỉ còn là giá trị dự phòng cho dữ liệu cũ.
    persona_scope = scope_for(request.user)
    industry = persona_scope.industry or (getattr(company, 'industry', '') or '')
    pack = get_pack(industry) if industry else None
    documents = scope_queryset(BotDocument.objects.select_related('bot_config'), request)

    context = {
        'company': company,
        'sees_all': sees_all,
        'can_manage': can_manage,
        'bots': [serialize_bot(bot) for bot in bots],
        'bot_objects': bots,
        'channel_choices': Conversation.CHANNEL_CHOICES,
        'suggested_persona': render_persona(pack, persona_scope) if pack else '',
        'industry_label': pack['label'] if pack else '',
        'quick_replies': (pack.get('quick_replies') or []) if pack else [],
        'documents_total': documents.count(),
        'documents_ready': documents.filter(processing_status='ready').count(),
    }
    return render(request, 'core/bot_settings.html', context)


@login_required
@workspace_required
@require_POST
def api_bot_create(request):
    denied = require_manage_company(request)
    if denied:
        return denied

    company, _ = request_scope(request)
    if company is None:
        return JsonResponse({'ok': False, 'error': 'Superuser cần chọn công ty cụ thể.'}, status=400)

    data = _json_body(request)
    if data is None:
        return JsonResponse({'ok': False, 'error': 'Dữ liệu JSON không hợp lệ.'}, status=400)

    name = str(data.get('name') or '').strip()[:255]
    channel = str(data.get('channel') or 'web').strip()
    if not name:
        return JsonResponse({'ok': False, 'error': 'Vui lòng nhập tên bot.'}, status=400)
    if channel not in CHANNEL_LABELS:
        return JsonResponse({'ok': False, 'error': 'Kênh không hợp lệ.'}, status=400)
    if BotConfig.objects.filter(company=company, name=name, channel=channel).exists():
        return JsonResponse(
            {'ok': False, 'error': f'Đã có bot tên “{name}” cho kênh này.'}, status=400
        )

    bot = BotConfig.objects.create(
        company=company,
        name=name,
        channel=channel,
        prompt=str(data.get('prompt') or ''),
        is_active=bool(data.get('is_active', True)),
    )
    return JsonResponse({'ok': True, 'bot': serialize_bot(bot), 'message': 'Đã tạo bot mới.'})


@login_required
@workspace_required
@require_POST
def api_bot_update(request, bot_id):
    denied = require_manage_company(request)
    if denied:
        return denied

    bot = _get_bot(request, bot_id)
    data = _json_body(request)
    if data is None:
        return JsonResponse({'ok': False, 'error': 'Dữ liệu JSON không hợp lệ.'}, status=400)

    fields = []
    if 'name' in data:
        name = str(data.get('name') or '').strip()[:255]
        if not name:
            return JsonResponse({'ok': False, 'error': 'Tên bot không được để trống.'}, status=400)
        bot.name = name
        fields.append('name')
    if 'channel' in data:
        channel = str(data.get('channel') or '').strip()
        if channel not in CHANNEL_LABELS:
            return JsonResponse({'ok': False, 'error': 'Kênh không hợp lệ.'}, status=400)
        bot.channel = channel
        fields.append('channel')
    if 'prompt' in data:
        prompt = str(data.get('prompt') or '')
        if len(prompt) > 65500:
            return JsonResponse({'ok': False, 'error': 'Prompt quá dài (tối đa 65.500 ký tự).'}, status=400)
        bot.prompt = prompt
        fields.append('prompt')
    if 'is_active' in data:
        bot.is_active = bool(data.get('is_active'))
        fields.append('is_active')

    if not fields:
        return JsonResponse({'ok': False, 'error': 'Không có gì để cập nhật.'}, status=400)

    duplicate = (
        BotConfig.objects.filter(company=bot.company, name=bot.name, channel=bot.channel)
        .exclude(pk=bot.pk)
        .exists()
    )
    if duplicate:
        return JsonResponse(
            {'ok': False, 'error': f'Đã có bot tên “{bot.name}” cho kênh này.'}, status=400
        )

    fields.append('updated_at')
    bot.save(update_fields=fields)
    return JsonResponse({'ok': True, 'bot': serialize_bot(bot), 'message': 'Đã lưu cấu hình bot.'})


@login_required
@workspace_required
@require_POST
def api_bot_delete(request, bot_id):
    denied = require_manage_company(request)
    if denied:
        return denied

    bot = _get_bot(request, bot_id)
    if BotConfig.objects.filter(company=bot.company).count() <= 1:
        return JsonResponse(
            {'ok': False, 'error': 'Cần giữ lại ít nhất một bot. Hãy tạo bot mới trước khi xoá.'},
            status=400,
        )
    document_count = bot.documents.count()
    bot.delete()
    return JsonResponse({
        'ok': True,
        'message': f'Đã xoá bot cùng {document_count} tài liệu đính kèm.'
        if document_count else 'Đã xoá bot.',
    })


@login_required
@workspace_required
@require_POST
def api_bot_preview(request, bot_id):
    """
    Xem đúng đoạn chỉ dẫn + tài liệu mà bot sẽ nhận cho một câu hỏi cụ thể.

    Đây là cách nhanh nhất để biết prompt và kho tri thức có thực sự được nạp
    hay không, thay vì phải mở log Flowise sau khi khách đã hỏi.
    """
    bot = _get_bot(request, bot_id)
    data = _json_body(request) or {}
    question = str(data.get('question') or '').strip()
    if not question:
        return JsonResponse({'ok': False, 'error': 'Nhập câu hỏi để xem trước.'}, status=400)

    instructions = build_bot_instructions(
        question,
        company=bot.company,
        channel=bot.channel,
        bot_config=bot,
    )
    if can_manage_company(request.user, bot.company):
        from .onboarding import mark_step

        mark_step(bot.company, 'test_bot', by=request.user.username, bot_id=str(bot.id))

    return JsonResponse({
        'ok': True,
        'question': question,
        'instructions': instructions,
        'length': len(instructions),
        'has_documents': 'TÀI LIỆU THAM KHẢO' in instructions,
    }, json_dumps_params={'ensure_ascii': False})


@login_required
@workspace_required
@require_GET
def api_bot_list(request):
    bots = scope_queryset(BotConfig.objects.all(), request).prefetch_related('documents')
    return JsonResponse(
        {'ok': True, 'bots': [serialize_bot(bot) for bot in bots]},
        json_dumps_params={'ensure_ascii': False},
    )
