"""
Checklist thiết lập ban đầu cho một công ty.

Thiết kế là **checklist, không phải wizard bắt buộc**: người dùng làm bước nào
trước cũng được, thoát ra vào lại vẫn nhớ. Lý do là bước kết nối Facebook/Zalo
thường phải chờ quyền admin Page — wizard ép đi tuần tự sẽ chết ở đó.

Trạng thái được **suy từ dữ liệu thật** (đã chọn lĩnh vực chưa, có intent
published chưa, có tài liệu ready chưa, có kênh active chưa) chứ không chỉ đọc
cờ đã lưu. Nhờ vậy checklist tự đúng lại khi người dùng làm việc đó ở nơi khác,
và không bao giờ báo "xong" cho thứ thực tế chưa có.
"""
from django.urls import reverse

# Bước 'test_bot' không suy được từ dữ liệu nên lưu cờ trong Company.onboarding_state.
FLAG_STEPS = {'test_bot'}
TOTAL_STEPS = 5


def _flag(company, key):
    state = company.onboarding_state if isinstance(company.onboarding_state, dict) else {}
    return bool((state.get('steps') or {}).get(key, {}).get('done_at'))


def mark_step(company, key, **extra):
    """Đánh dấu một bước đã xong (dùng cho bước không suy được từ dữ liệu)."""
    from django.utils import timezone

    state = company.onboarding_state if isinstance(company.onboarding_state, dict) else {}
    steps = state.setdefault('steps', {})
    steps[key] = {'done_at': timezone.now().isoformat(), **extra}
    company.onboarding_state = state
    company.save(update_fields=['onboarding_state'])
    return state


def is_dismissed(company):
    state = company.onboarding_state if isinstance(company.onboarding_state, dict) else {}
    return bool(state.get('dismissed'))


def set_dismissed(company, dismissed=True):
    state = company.onboarding_state if isinstance(company.onboarding_state, dict) else {}
    state['dismissed'] = bool(dismissed)
    company.onboarding_state = state
    company.save(update_fields=['onboarding_state'])


def _channel_summary(company):
    from core.facebook_models import FacebookPage
    from core.zalo_models import ZaloOfficialAccount
    from core.models import Conversation

    facebook = FacebookPage.objects.filter(company=company, is_active=True).count()
    zalo = ZaloOfficialAccount.objects.filter(company=company, is_active=True).count()
    web = Conversation.objects.filter(company=company, channel='web').exists()
    return {'facebook': facebook, 'zalo': zalo, 'web': web, 'total': facebook + zalo + (1 if web else 0)}


def build_checklist(company):
    """Trả về danh sách bước kèm trạng thái, tính từ dữ liệu thật của công ty."""
    from django.db.models import Q

    from core.accounts import owner_for_company
    from core.models import BotConfig, BotDocument, CompanyIntent
    from core.intent_studio import get_pack

    pack = get_pack(company.industry) if company.industry else None

    # Intent và bot đã chuyển sang khoá theo tài khoản; bản ghi cũ vẫn còn gắn
    # công ty. Đếm cả hai để checklist không tụt về 0 giữa chừng chuyển đổi.
    owner = owner_for_company(company)
    owned = Q(company=company)
    if owner is not None:
        owned |= Q(owner=owner)

    intents = CompanyIntent.objects.filter(owned)
    intent_total = intents.count()
    intent_published = intents.filter(status=CompanyIntent.STATUS_PUBLISHED).count()
    starter_bots = BotConfig.objects.filter(owned, is_active=True).exclude(prompt='')
    starter_bot_count = starter_bots.count()

    documents_ready = BotDocument.objects.filter(
        company=company, is_active=True, processing_status='ready'
    ).count()

    channels = _channel_summary(company)

    steps = [
        {
            'key': 'industry',
            'title': 'Chọn lĩnh vực',
            'description': 'Tạo sẵn bộ intent và giọng nói cho bot theo ngành của bạn.',
            'estimate': '~10 giây',
            'done': bool(pack),
            'detail': pack['label'] if pack else '',
            'cta_label': 'Đổi lĩnh vực' if pack else 'Chọn lĩnh vực',
            'cta_url': '#industry-picker',
            'inline_action': 'industry',
        },
        {
            'key': 'starter_bot',
            'title': 'Tạo bot mẫu',
            'description': 'Hệ thống dựng sẵn vai trò, giọng nói và các tình huống phổ biến theo lĩnh vực.',
            'estimate': '~30 giây',
            'done': starter_bot_count > 0,
            'detail': (
                f'{starter_bot_count} bot có chỉ dẫn'
                + (f' · {intent_published} tình huống đang áp dụng' if intent_published else '')
                if starter_bot_count
                else (f'{intent_total} tình huống mẫu đã tạo' if intent_total else '')
            ),
            'cta_label': 'Xem bot mẫu',
            'cta_url': reverse('bot_settings'),
        },
        {
            'key': 'knowledge',
            'title': 'Nạp kiến thức',
            'description': 'Tải bảng giá, chính sách để bot trả lời đúng thông tin của bạn.',
            'estimate': '~5 phút',
            'done': documents_ready > 0,
            'detail': f'{documents_ready} tài liệu sẵn sàng' if documents_ready else '',
            'cta_label': 'Mở kho tri thức',
            'cta_url': reverse('knowledge_hub'),
            'hints': (pack or {}).get('knowledge_prompts') or [],
        },
        {
            'key': 'test_bot',
            'title': 'Thử bot',
            'description': 'Gõ một câu khách hay hỏi để xem bot nhận đúng ý chưa.',
            'estimate': '~1 phút',
            'done': _flag(company, 'test_bot'),
            'detail': '',
            'cta_label': 'Thử ngay',
            'cta_url': reverse('bot_settings') + '#bot-preview',
        },
        {
            'key': 'channel',
            'title': 'Đưa bot vào sử dụng',
            'description': 'Kết nối Facebook, Zalo hoặc widget web khi bạn đã sẵn sàng đón khách.',
            'estimate': '~3 phút',
            'done': channels['total'] > 0,
            'detail': _channel_detail(channels),
            'cta_label': 'Kết nối kênh',
            'cta_url': (
                reverse('company_dashboard', kwargs={'slug': company.slug})
                + '?connect=1#platformConnections'
            ),
        },
    ]

    done_count = sum(1 for step in steps if step['done'])
    next_step = next((step for step in steps if not step['done']), None)

    return {
        'steps': steps,
        'done_count': done_count,
        'total_count': len(steps),
        'percent': round(done_count * 100 / len(steps)),
        'completed': done_count == len(steps),
        'next_step': next_step,
        'industry_label': pack['label'] if pack else '',
    }


def _channel_detail(channels):
    parts = []
    if channels['facebook']:
        parts.append(f"{channels['facebook']} trang Facebook")
    if channels['zalo']:
        parts.append(f"{channels['zalo']} OA Zalo")
    if channels['web']:
        parts.append('widget web')
    return ', '.join(parts)


def should_redirect_to_onboarding(company):
    """
    Có nên đưa user vào checklist ngay sau khi đăng nhập không.

    Chỉ khi công ty chưa hoàn tất và người dùng chưa bấm bỏ qua.
    """
    if company is None or is_dismissed(company):
        return False
    if company.onboarding_completed_at:
        return False
    return not build_checklist(company)['completed']
