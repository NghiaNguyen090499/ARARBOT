"""
Trang đích công khai cho từng lĩnh vực, sinh từ ``core/industry_packs/*.json``.

Lý do làm từ dữ liệu thay vì viết tay 10 trang: nội dung đã có sẵn và là nội
dung *thật* — 63 intent với 490 câu khách hỏi bằng tiếng Việt, chính bộ mà bot
đang chạy. Trang đích vì vậy vừa là nội dung SEO từ khoá dài, vừa là minh chứng
sản phẩm chạy được, và không bao giờ lệch với thứ khách nhận khi đăng ký.

Đây cũng là lý do các trang này không phải "doorway page": mỗi trang có bộ intent
và bộ câu hỏi riêng, không phải một khuôn đổi tên lĩnh vực.
"""
from django.utils.text import slugify

from .intent_studio import load_packs

# Tiếng Việt có hai chữ mà NFKD không tách được về ASCII, nên slugify của Django
# ăn mất chúng: "Điện thoại" thành "ien-thoai", "Bất động sản" thành "bat-ong-san".
_VI_EXTRA = str.maketrans({'đ': 'd', 'Đ': 'D'})

ACTION_SENTENCES = {
    'bot_reply': 'Bot trả lời ngay bằng thông tin bạn đã nạp cho nó.',
    'ask_clarification': 'Bot hỏi thêm cho đủ thông tin trước khi trả lời.',
    'human_handoff': 'Bot chuyển hội thoại cho nhân viên phụ trách.',
    'create_lead': 'Bot tạo một cơ hội bán hàng để nhân viên theo dõi.',
    'ignore': 'Bot bỏ qua, không phản hồi.',
}

ENTITY_LABELS = {
    'product': 'sản phẩm',
    'preferred_time': 'thời gian mong muốn',
    'service': 'dịch vụ',
    'need': 'nhu cầu',
    'address': 'địa chỉ',
    'course': 'khoá học',
    'budget': 'ngân sách',
    'location': 'khu vực',
    'device': 'thiết bị',
    'party_size': 'số khách',
    'check_in_date': 'ngày nhận phòng',
    'guest_count': 'số người',
    'learning_goal': 'mục tiêu học',
    'level': 'trình độ',
    'height_weight': 'chiều cao và cân nặng',
    'order_id': 'mã đơn hàng',
    'symptom': 'triệu chứng',
    'destination': 'điểm đến',
}

# Chỗ giữ tên doanh nghiệp trong persona — trang công khai chưa biết tên ai.
PERSONA_PLACEHOLDER = 'doanh nghiệp của bạn'


def vi_slug(text):
    """Slug URL giữ được chữ đ, ví dụ 'Bất động sản' -> 'bat-dong-san'."""
    return slugify(str(text or '').translate(_VI_EXTRA))


def _entities_phrase(entities):
    labels = [ENTITY_LABELS.get(item, str(item).replace('_', ' ')) for item in entities or []]
    if not labels:
        return ''
    if len(labels) == 1:
        return f'Bot thu thập {labels[0]}.'
    return f"Bot thu thập {', '.join(labels[:-1])} và {labels[-1]}."


def _intent_answer(intent):
    """
    Câu trả lời cho mục FAQ, ghép từ hành vi đã khai của intent.

    Cố ý không bịa nội dung tư vấn ngành: chỉ nói bot làm gì với câu hỏi đó, thứ
    đọc được trực tiếp từ ``action_type`` và ``required_entities``.
    """
    parts = [ACTION_SENTENCES.get(intent.get('action_type'), ACTION_SENTENCES['ask_clarification'])]
    phrase = _entities_phrase(intent.get('required_entities'))
    if phrase:
        parts.append(phrase)
    return ' '.join(parts)


# Thẻ <title> được nối thêm " · <tên site>" ở template, nên phần này nên dừng
# quanh 50 ký tự. "Chatbot cho <lĩnh vực>" đơn thuần thì quá ngắn, phí chỗ hiển
# thị trên trang kết quả; nhưng lĩnh vực dài mà cộng thêm vế sau thì bị cắt. Chọn
# vế dài nhất còn vừa, không thì để nguyên.
TITLE_BUDGET = 50
TITLE_SUFFIXES = (': trả lời tin nhắn tự động', ': trả lời tự động')


def _page_title(label):
    base = f'Chatbot cho {label}'
    for suffix in TITLE_SUFFIXES:
        if len(base) + len(suffix) <= TITLE_BUDGET:
            return base + suffix
    return base


def _page(pack):
    intents = []
    for intent in pack.get('intents') or []:
        examples = [str(text) for text in (intent.get('examples') or []) if str(text).strip()]
        intents.append({
            'key': intent.get('key', ''),
            'name': intent.get('name', ''),
            'description': intent.get('description', ''),
            'answer': _intent_answer(intent),
            'examples': examples,
            'example_count': len(examples),
        })

    persona = (pack.get('persona') or '').replace('{company_name}', PERSONA_PLACEHOLDER)
    label = pack.get('label', '')

    return {
        'pack_slug': pack.get('slug', ''),
        'url_slug': vi_slug(label),
        'label': label,
        'icon': pack.get('icon', ''),
        'keywords': list(pack.get('keywords') or []),
        'persona': persona,
        'quick_replies': list(pack.get('quick_replies') or []),
        'knowledge_prompts': list(pack.get('knowledge_prompts') or []),
        'intents': intents,
        'intent_count': len(intents),
        'example_count': sum(item['example_count'] for item in intents),
        'title': _page_title(label),
        'description': (
            # Dưới ~160 ký tự để Google không cắt giữa câu trong kết quả tìm kiếm.
            f'Chatbot AI và quản lý tin nhắn cho {label.lower()}: trả lời khách trên '
            f'Facebook, Zalo, website. Có sẵn {len(intents)} tình huống, '
            f'{sum(item["example_count"] for item in intents)} câu khách hay hỏi.'
        ),
    }


def landing_pages():
    """Mọi trang đích, xếp theo tên lĩnh vực."""
    pages = [_page(pack) for pack in load_packs().values()]
    pages.sort(key=lambda item: item['label'])
    return pages


def get_landing(url_slug):
    target = str(url_slug or '').strip('/')
    for page in landing_pages():
        if page['url_slug'] == target:
            return page
    return None


def related_pages(current_slug, limit=None):
    """Các lĩnh vực khác, để liên kết nội bộ giữa các trang đích."""
    others = [page for page in landing_pages() if page['url_slug'] != current_slug]
    return others[:limit] if limit else others
