"""
Đọc hồ sơ khách ra từ chính transcript hội thoại.

Đây là nguồn dữ liệu thứ hai cho ``/customers/`` và ``/sales/``, đứng độc lập
với webhook Flowise. Lý do cần nó: đường nạp cũ phụ thuộc vào việc agent Flowise
của từng tenant có được cấu hình gọi ngược về ``/flowise/webhook/`` hay không -
một thiết lập nằm ngoài repo. Bản triển khai nào quên thì hai trang đó trống
rỗng dù hội thoại vẫn chảy về đều đặn.

Bốn backend, chọn bằng ``PROFILE_EXTRACTION_BACKEND``:

* ``rules``  - dò SĐT và tên bằng biểu thức chính quy trên lời khách, đoán ý
  định bằng bảng từ khoá. Không gọi ra ngoài, không tốn gì, chạy được ngay.
  Bắt được phần lớn *số điện thoại* vì chúng xuất hiện nguyên văn.
* ``openai`` - một lượt gọi tới endpoint **OpenAI-compatible** bất kỳ, kèm JSON
  schema, để lấy nhu cầu, sản phẩm/dịch vụ quan tâm và mức độ khẩn. Mặc định
  trỏ OpenRouter với chính mô hình repo đã dùng để đọc ảnh.
* ``claude`` - như trên nhưng qua Anthropic. Đắt hơn hẳn cho cùng một việc
  đọc-và-điền-ô, nên nó không còn là mặc định.
* ``auto``   - mặc định: có khoá OpenAI-compatible thì dùng, không thì thử
  Anthropic, không nữa thì quy tắc.

Vì sao endpoint OpenAI-compatible chứ không phải một SDK cụ thể: tác vụ này
chạy cho *mọi* hội thoại, nên giá mỗi lượt quyết định chứ không phải chất lượng
suy luận. Giữ nguyên hình dạng request chung khiến việc chuyển sang chỗ rẻ hơn -
kể cả một mô hình tự dựng trong LAN - chỉ là đổi hai biến môi trường.

Ba van chi phí đứng trước mỗi lượt gọi: gộp lượt (``PROFILE_EXTRACTION_DEBOUNCE_SECONDS``),
bỏ qua hội thoại chưa có gì đáng đọc (``_worth_asking_a_model``), và trần độ dài
transcript (``PROFILE_EXTRACTION_MAX_CHARS``).

Vì sao mô hình chứ không phải từ khoá: bảng ``INTENT_KEYWORDS`` bên dưới chỉ
khớp chuỗi con. Nó đọc đúng "giá bao nhiêu" nhưng đọc sai "chỗ mình có nhận
tháo lắp không" (không có 'sửa'), và nó **không bao giờ** đọc ra được *sản phẩm
hay dịch vụ khách hỏi* - cột "SP quan tâm" ở /sales/ trống rỗng chính vì thế.
Bảng từ khoá vẫn nằm lại làm lưới đỡ khi chưa cấu hình khoá hoặc khi gọi lỗi.

Việc trích xuất cố ý **không** nằm trong đường trả lời khách: đường đó đã tốn
15 giây mỗi lượt gọi Flowise và đang gặp 409 khi các lượt chồng nhau. Chậm vài
phút không sao, mất dữ liệu mới là vấn đề.
"""
import logging
import re

import requests
from django.conf import settings

from .lead_capture import normalize_phone
from .llm_json import parse_json_object
from .network_security import validate_outbound_url

logger = logging.getLogger(__name__)

# Ứng viên số điện thoại trong văn bản tự do: cho phép dấu cách/chấm/gạch giữa
# các chữ số vì khách hay gõ "09 12 34 56 78". normalize_phone() mới là nơi
# quyết định nó có phải số Việt Nam hợp lệ hay không.
PHONE_CANDIDATE_RE = re.compile(r'(?<![\d])(?:\+?84|0)[\d\s.\-]{8,14}(?![\d])')

# Chỉ nhận tên khi khách tự xưng rõ ràng. Đoán tên từ câu bất kỳ sai nhiều hơn
# đúng, và một cái tên sai còn tệ hơn ô trống: sales sẽ gọi khách bằng tên
# người khác.
NAME_PATTERNS = (
    re.compile(
        r'\b(?:t[êe]n\s+(?:t[ôo]i|m[ìi]nh|em|anh|ch[ịi])\s+l[àa]|'
        r'(?:t[ôo]i|m[ìi]nh|em|anh|ch[ịi])\s+t[êe]n\s+(?:l[àa]\s+)?|'
        r't[êe]n\s+l[àa])\s*([^\n,.!?;]{2,40})',
        re.IGNORECASE,
    ),
)

NAME_REJECT_RE = re.compile(r'[\d@/\\]')

# Tiểu từ tình thái đứng cuối câu, không thuộc về tên.
TRAILING_PARTICLES = {
    'ạ', 'a', 'ah', 'à', 'ậ', 'nhé', 'nhe', 'nha', 'nhá', 'nhớ', 'với', 'vs',
    'ơi', 'ợ', 'ý', 'ấy', 'đó', 'do', 'nè', 'ne', 'thôi', 'nhen', 'hen', 'hé',
}

# Câu hỏi bị bắt nhầm thành tên.
NOT_A_NAME = {'gì', 'gi', 'chi', 'chị', 'j', 'sao', 'ai'}

# Tên chỗ trống do kênh trả về khi không đọc được hồ sơ thật của người nhắn.
# Lưu chúng vào cột "Họ tên" thì danh sách khách đầy những dòng
# "Người dùng Facebook" giống hệt nhau, tệ hơn là để trống.
PLACEHOLDER_NAMES = {
    'người dùng facebook', 'nguoi dung facebook', 'facebook user',
    'messenger for business', 'người dùng messenger', 'khách hàng',
    'khach hang', 'người dùng zalo', 'nguoi dung zalo', 'zalo user',
    'user', 'guest', 'khách', 'khach', 'n/a', 'unknown',
}

INTENT_CHOICES = (
    'mua_hang',
    'tu_van',
    'hoi_gia',
    'dat_lich',
    'sua_chua',
    'bao_hanh',
    'khieu_nai',
    'khac',
)

URGENCY_CHOICES = ('thap', 'trung_binh', 'cao')

PROFILE_JSON_SCHEMA = {
    'type': 'object',
    'properties': {
        'name': {
            'type': 'string',
            'description': 'Họ tên khách hàng. Chuỗi rỗng nếu khách chưa nói tên.',
        },
        'phone': {
            'type': 'string',
            'description': 'Số điện thoại khách cung cấp. Chuỗi rỗng nếu chưa có.',
        },
        'address': {
            'type': 'string',
            'description': 'Địa chỉ hoặc khu vực của khách. Chuỗi rỗng nếu chưa có.',
        },
        'interests': {
            'type': 'array',
            'items': {'type': 'string'},
            'description': 'Sản phẩm hoặc dịch vụ khách đang quan tâm, theo lời khách.',
        },
        'need_text': {
            'type': 'string',
            'description': 'Một câu tóm tắt nhu cầu thực sự của khách.',
        },
        'intent': {
            'type': 'string',
            'enum': list(INTENT_CHOICES),
            'description': 'Ý định chính của khách trong hội thoại này.',
        },
        'urgency': {
            'type': 'string',
            'enum': list(URGENCY_CHOICES),
            'description': 'Mức độ khẩn thiết của khách.',
        },
    },
    'required': ['name', 'phone', 'address', 'interests', 'need_text', 'intent', 'urgency'],
    'additionalProperties': False,
}

EXTRACTION_SYSTEM_PROMPT = (
    'Bạn đọc một đoạn hội thoại giữa khách hàng và nhân viên tư vấn, rồi rút ra '
    'hồ sơ khách theo schema được yêu cầu.\n\n'
    'Nguyên tắc:\n'
    '- Chỉ ghi những gì khách thực sự nói. Không suy diễn, không điền hộ.\n'
    '- Thông tin nào khách chưa cung cấp thì để chuỗi rỗng hoặc mảng rỗng.\n'
    '- Lấy thông tin từ lời của KHÁCH, không lấy từ lời tư vấn viên.\n'
    '- Khi khách đổi ý giữa chừng, lấy thông tin mới nhất.'
)


def empty_profile():
    """Hồ sơ rỗng - hình dạng chuẩn mà mọi backend phải trả về."""
    return {
        'name': '',
        'phone': '',
        'address': '',
        'interests': [],
        'need_text': '',
        'intent': '',
        'urgency': '',
        'backend': '',
    }


def conversation_messages(conversation, limit=None):
    """Các tin nhắn gần nhất của hội thoại, theo thứ tự thời gian."""
    from .models import Message

    limit = limit or getattr(settings, 'PROFILE_EXTRACTION_MAX_MESSAGES', 40)
    recent = list(
        Message.objects.filter(session_id=conversation.session_id)
        .order_by('-ts')
        .values('direction', 'text')[:limit]
    )
    recent.reverse()
    return [m for m in recent if (m.get('text') or '').strip()]


def build_transcript(messages):
    """
    Transcript dạng text để đưa cho mô hình, có trần độ dài.

    Trần này là van chi phí: một hội thoại chăm sóc kéo dài vài tháng có thể dài
    gấp hai mươi lần một hội thoại thường, và nhu cầu của khách thì nằm ở phần
    *gần đây nhất*. Cắt từ đầu chứ không cắt từ cuối - phần cuối mới là phần
    đang còn giá trị.
    """
    lines = []
    for message in messages:
        who = 'Khách' if message.get('direction') == 'in' else 'Tư vấn'
        lines.append(f"{who}: {message['text'].strip()}")
    transcript = '\n'.join(lines)

    max_chars = int(getattr(settings, 'PROFILE_EXTRACTION_MAX_CHARS', 6000))
    if max_chars > 0 and len(transcript) > max_chars:
        transcript = transcript[-max_chars:]
        # Cắt giữa chừng một dòng thì bỏ nốt dòng cụt đó.
        newline = transcript.find('\n')
        if newline != -1:
            transcript = transcript[newline + 1:]
    return transcript


def _worth_asking_a_model(messages):
    """
    Hội thoại này có gì đáng để trả tiền đọc không.

    Khách mới chỉ "alo shop", gửi một tấm ảnh, hoặc đọc mỗi số điện thoại thì
    mô hình cũng không rút ra được gì hơn quy tắc - nhưng vẫn tính tiền đủ một
    lượt. Trên một hàng đợi chạy cho *mọi* hội thoại, phần lớn lượt gọi bị
    chặn ở đây chính là phần tiết kiệm lớn nhất.
    """
    return any(
        not _is_noise(message.get('text') or '')
        for message in messages
        if message.get('direction') == 'in'
    )


def _clean_name(raw):
    """Chuẩn hoá tên bắt được từ quy tắc; trả '' nếu trông không giống tên."""
    name = re.sub(r'\s+', ' ', str(raw or '')).strip(' -–—:,.')
    if not name or len(name) < 2 or len(name) > 40:
        return ''
    if NAME_REJECT_RE.search(name):
        return ''
    # Người Việt hay đệm tiểu từ cuối câu: "em tên là Nguyễn Thị Lan ạ".
    # Không cắt thì tên lưu vào cơ sở dữ liệu kèm luôn chữ "ạ".
    parts = name.split()
    while parts and parts[-1].lower().strip('.,!?') in TRAILING_PARTICLES:
        parts.pop()
    name = ' '.join(parts)
    if not name:
        return ''

    lowered = name.lower()
    # "tôi tên là gì" / "mình tên gì vậy" - câu hỏi, không phải tên.
    if lowered in NOT_A_NAME:
        return ''
    if lowered in PLACEHOLDER_NAMES:
        return ''
    return name


# Khoá trong ``Conversation.metadata`` mang thông tin khách, theo thứ tự ưu tiên.
# Kênh Facebook/Zalo đã ghi sẵn tên hiển thị của người nhắn vào ``user_name``
# ngay từ lúc nhận tin đầu tiên; webhook Flowise ghi thêm các khoá tiếng Việt.
METADATA_NAME_KEYS = ('ten_khach_hang', 'customer_name', 'ho_ten', 'user_name')
METADATA_PHONE_KEYS = ('so_dien_thoai', 'customer_phone', 'phone', 'phone_number')
METADATA_ADDRESS_KEYS = ('dia_chi', 'customer_address', 'address')
METADATA_NEED_KEYS = ('nhu_cau_khach_hang',)


def _first_metadata_value(metadata, keys):
    for key in keys:
        value = str(metadata.get(key) or '').strip()
        if value:
            return value
    return ''


def extract_from_metadata(conversation):
    """
    Thông tin đã nằm sẵn trong ``Conversation.metadata``.

    Đây là nguồn rẻ nhất và thường đầy đủ nhất về *tên*: adapter Facebook và
    Zalo ghi tên hiển thị của người nhắn vào ``user_name`` ngay từ tin đầu
    tiên. Bỏ qua nó là lý do 318/320 hồ sơ của IRC không có tên trong khi
    1.914/1.931 hội thoại đã biết tên từ lâu.
    """
    profile = empty_profile()
    profile['backend'] = 'metadata'

    metadata = getattr(conversation, 'metadata', None)
    if not isinstance(metadata, dict):
        return profile

    profile['name'] = _clean_name(_first_metadata_value(metadata, METADATA_NAME_KEYS))
    profile['phone'] = normalize_phone(
        _first_metadata_value(metadata, METADATA_PHONE_KEYS)
    )
    profile['address'] = _first_metadata_value(metadata, METADATA_ADDRESS_KEYS)

    need = _first_metadata_value(metadata, METADATA_NEED_KEYS)
    if need:
        profile['need_text'] = need

    return profile


# Tin mở đầu không mang nhu cầu: chào hỏi, xác nhận, hoặc chỉ là tệp đính kèm.
NOISE_OPENERS = {
    'ok', 'oke', 'okie', 'okey', 'ok ạ', 'ok ạk', 'vâng', 'dạ', 'da', 'ừ', 'uh',
    'alo', 'hi', 'hello', 'chào', 'chao', 'xin chào', 'xin chao', 'shop', 'ad',
    'em chào shop', 'cảm ơn', 'cam on', 'thanks', 'tks', 'ạ', 'a', '.', '?',
}
ATTACHMENT_ONLY_RE = re.compile(r'^\s*\[[^\]]+\]\s*$')
MIN_NEED_LENGTH = 12

# Từ khoá phân loại ý định. Cố ý viết bằng tiếng phổ thông, không gắn với một
# ngành cụ thể, vì cùng một bộ dùng cho phòng khám, spa, nhà hàng lẫn cửa hàng.
# Xếp theo thứ tự ưu tiên: ý định phía trên thắng khi một câu trúng nhiều nhóm.
INTENT_KEYWORDS = (
    ('dat_lich', (
        'đặt lịch', 'dat lich', 'đặt hẹn', 'dat hen', 'hẹn khám', 'hen kham',
        'đăng ký', 'dang ky', 'book', 'đặt bàn', 'dat ban', 'giữ chỗ', 'giu cho',
        'lịch khám', 'lich kham', 'còn chỗ', 'con cho',
    )),
    ('hoi_gia', (
        'bao nhiêu', 'bao nhieu', 'giá', 'gia bao', 'chi phí', 'chi phi',
        'học phí', 'hoc phi', 'bảng giá', 'bang gia', 'mấy tiền', 'may tien',
        'phí', 'tốn', 'ton bao',
    )),
    ('khieu_nai', (
        'khiếu nại', 'khieu nai', 'phàn nàn', 'phan nan', 'thất vọng',
        'that vong', 'quá tệ', 'qua te', 'không hài lòng', 'khong hai long',
    )),
    ('bao_hanh', ('bảo hành', 'bao hanh', 'đổi trả', 'doi tra', 'hoàn tiền', 'hoan tien')),
    ('sua_chua', ('sửa', 'sua chua', 'hỏng', 'hong', 'bị lỗi', 'bi loi', 'thay mới')),
    ('mua_hang', (
        'mua', 'đặt mua', 'dat mua', 'order', 'lấy hàng', 'lay hang', 'chốt đơn',
        'chot don', 'đăng ký gói', 'dang ky goi',
    )),
    ('tu_van', (
        'tư vấn', 'tu van', 'cho hỏi', 'cho hoi', 'như thế nào', 'nhu the nao',
        'có nên', 'co nen', 'thế nào', 'the nao', 'bị đau', 'bi dau', 'đau',
        'chấn thương', 'chan thuong', 'phục hồi', 'phuc hoi', 'điều trị',
        'dieu tri', 'khám', 'kham', 'triệu chứng', 'trieu chung',
    )),
)


def _is_noise(text):
    """Tin nhắn không mang nhu cầu nào đọc được."""
    stripped = text.strip()
    if not stripped or ATTACHMENT_ONLY_RE.match(stripped):
        return True
    lowered = stripped.lower().strip('.!? ')
    if lowered in NOISE_OPENERS:
        return True
    # Chỉ có mỗi số điện thoại thì đó là câu trả lời cho câu hỏi SĐT.
    if normalize_phone(stripped):
        return True
    return len(stripped) < MIN_NEED_LENGTH


def classify_intent(texts):
    """
    Mã ý định đoán từ lời khách, hoặc '' nếu không khớp nhóm nào.

    Đây là phép đoán bằng từ khoá, không phải hiểu ngôn ngữ: nó bắt được
    "giá bao nhiêu" và "đặt lịch" chứ không bắt được ẩn ý, và không bao giờ
    đọc ra được khách đang hỏi *sản phẩm/dịch vụ nào*. Từ khi backend mặc định
    là 'auto', hàm này chỉ còn là lưới đỡ cho lúc chưa có ANTHROPIC_API_KEY
    hoặc lúc gọi mô hình lỗi.
    """
    blob = ' '.join(texts).lower()
    if not blob.strip():
        return ''
    for code, keywords in INTENT_KEYWORDS:
        if any(keyword in blob for keyword in keywords):
            return code
    return ''


def extract_need_from_messages(messages):
    """
    Câu khách tự nói về việc họ cần, lấy từ tin mở đầu.

    Với kênh tư vấn inbound, tin đầu tiên gần như luôn chính là nhu cầu:
    "Giá dịch vụ phục hồi chấn thương thể thao là bao nhiêu?". Tin ngay sau
    lúc bot hỏi nhu cầu thì ngược lại, thường chỉ là "Ok ạk" - nên không dùng
    mốc ``need_asked_at`` làm neo.
    """
    for message in messages:
        if message.get('direction') != 'in':
            continue
        text = (message.get('text') or '').strip()
        if _is_noise(text):
            continue
        return re.sub(r'\s+', ' ', text)[:500]
    return ''


def extract_with_rules(messages):
    """
    Dò SĐT và tên từ lời khách, không gọi ra ngoài.

    Lấy giá trị **mới nhất**: khách đọc lại số vì gõ nhầm lần đầu là chuyện
    thường, và lần sau mới là lần đúng.
    """
    profile = empty_profile()
    profile['backend'] = 'rules'

    inbound = [m for m in messages if m.get('direction') == 'in']
    for message in inbound:
        text = message['text']

        for candidate in PHONE_CANDIDATE_RE.findall(text):
            phone = normalize_phone(candidate)
            if phone:
                profile['phone'] = phone

        for pattern in NAME_PATTERNS:
            match = pattern.search(text)
            if match:
                name = _clean_name(match.group(1))
                if name:
                    profile['name'] = name

    profile['need_text'] = extract_need_from_messages(messages)
    profile['intent'] = classify_intent(
        [m['text'] for m in inbound[:5] if m.get('text')]
    )
    # Khách đã nói rõ họ cần gì nhưng không trúng nhóm từ khoá nào - thường là
    # câu mô tả tình trạng ("nhà mình bị gãy hở mắt cá ngoài..."). Trên kênh tư
    # vấn inbound thì đó đúng là xin tư vấn, để trống mới là sai.
    if profile['need_text'] and not profile['intent']:
        profile['intent'] = 'tu_van'
    return profile


# Mô hình nhận ``output_config.effort``. Haiku 4.5 **không** nhận - gửi kèm là
# lỗi 400, nên tham số này phải theo model chứ không gắn cứng vào request.
MODELS_WITH_EFFORT = ('claude-opus-', 'claude-sonnet-5', 'claude-fable-')

# Mỗi backend có mô hình mặc định riêng, nên ``PROFILE_EXTRACTION_MODEL`` để
# trống là hợp lệ: nó nghĩa là "lấy mặc định của backend đang chạy".
DEFAULT_CLAUDE_MODEL = 'claude-haiku-4-5'
# Chính mô hình repo này đã trả tiền để đọc ảnh khách gửi (xem
# IMAGE_EXTRACTION_MODEL). Đọc một transcript vài trăm từ là việc nhẹ hơn hẳn.
DEFAULT_OPENAI_MODEL = 'google/gemini-3.1-flash-lite-preview'


def _supports_effort(model):
    return any(model.startswith(prefix) for prefix in MODELS_WITH_EFFORT)


def openai_api_key():
    """
    Khoá cho endpoint OpenAI-compatible.

    Rơi về ``OPENROUTER_API_KEY`` khi chưa khai riêng: phần lớn bản triển khai
    đã có sẵn khoá đó cho việc đọc ảnh, và bắt họ dán lại cùng một khoá dưới
    một tên thứ hai chỉ tạo thêm một chỗ để quên.
    """
    return (
        str(getattr(settings, 'PROFILE_EXTRACTION_API_KEY', '') or '').strip()
        or str(getattr(settings, 'OPENROUTER_API_KEY', '') or '').strip()
    )


def claude_extraction_available():
    """Có đủ điều kiện gọi Anthropic hay không (khoá + gói cài đặt)."""
    if not getattr(settings, 'ANTHROPIC_API_KEY', ''):
        return False
    try:
        import anthropic  # noqa: F401
    except ImportError:
        return False
    return True


def resolve_backend():
    """
    Backend thực sự sẽ chạy, sau khi giải nghĩa ``auto``.

    Tách riêng để view/trang cấu hình hỏi được "hệ thống đang đọc nhu cầu bằng
    gì" mà không phải đoán lại logic này.

    Ở chế độ ``auto``, endpoint OpenAI-compatible được ưu tiên hơn Anthropic:
    đây là việc đọc-và-điền-ô chạy cho *mọi* hội thoại, nên giá mỗi lượt quan
    trọng hơn chất lượng suy luận, và repo đã sẵn một khoá OpenRouter.
    """
    backend = str(getattr(settings, 'PROFILE_EXTRACTION_BACKEND', 'auto') or '').strip().lower()
    if backend in ('rules', 'claude', 'openai'):
        return backend
    if openai_api_key():
        return 'openai'
    if claude_extraction_available():
        return 'claude'
    return 'rules'


def extract_with_claude(transcript):
    """
    Nhờ một mô hình nhỏ đọc transcript và trả về hồ sơ đúng schema.

    Dùng structured output nên JSON luôn hợp lệ, không phải gỡ chuỗi bằng tay.
    Mặc định chạy Haiku 4.5: đây là tác vụ đọc-và-điền-ô chạy nền cho từng hội
    thoại, không cần suy luận sâu, và giá của nó (~$1/1M token vào) đủ rẻ để bật
    cho mọi hội thoại thay vì chỉ vài hội thoại được chọn.

    Trả ``None`` khi chưa cấu hình hoặc khi gọi lỗi - nơi gọi sẽ dùng kết quả
    quy tắc, chứ không để cả tác vụ chết theo.
    """
    api_key = getattr(settings, 'ANTHROPIC_API_KEY', '')
    if not api_key:
        logger.warning('PROFILE_EXTRACTION_BACKEND=claude nhưng thiếu ANTHROPIC_API_KEY')
        return None

    try:
        import anthropic
    except ImportError:
        logger.warning('Thiếu gói anthropic; cài đặt hoặc đổi PROFILE_EXTRACTION_BACKEND=rules')
        return None

    model = str(getattr(settings, 'PROFILE_EXTRACTION_MODEL', '') or '').strip() or DEFAULT_CLAUDE_MODEL
    output_config = {'format': {'type': 'json_schema', 'schema': PROFILE_JSON_SCHEMA}}
    if _supports_effort(model):
        output_config['effort'] = 'low'

    # Tác vụ nền nhưng vẫn nằm trong một worker Celery: một lượt gọi treo sẽ giữ
    # worker đó. Cắt ở 30 giây, thử lại một lần, rồi nhường chỗ cho quy tắc.
    client = anthropic.Anthropic(api_key=api_key, timeout=30.0, max_retries=1)
    try:
        response = client.messages.create(
            model=model,
            max_tokens=2000,
            system=EXTRACTION_SYSTEM_PROMPT,
            messages=[{'role': 'user', 'content': transcript}],
            output_config=output_config,
        )
    except Exception:
        logger.exception('Gọi mô hình để trích xuất hồ sơ thất bại (model=%s)', model)
        return None

    if response.stop_reason == 'refusal':
        logger.warning('Claude từ chối trích xuất hồ sơ: %s', response.stop_details)
        return None

    text = next((block.text for block in response.content if block.type == 'text'), '')
    try:
        data = parse_json_object(text)
    except (TypeError, ValueError):
        logger.warning('Claude trả về JSON không đọc được khi trích xuất hồ sơ')
        return None

    if not isinstance(data, dict):
        return None
    return _profile_from_payload(data, 'claude')


def _profile_from_payload(data, backend):
    """Ép payload JSON của mô hình về đúng hình dạng hồ sơ chuẩn."""
    profile = empty_profile()
    profile['backend'] = backend
    profile['name'] = str(data.get('name') or '').strip()
    profile['phone'] = str(data.get('phone') or '').strip()
    profile['address'] = str(data.get('address') or '').strip()
    interests = data.get('interests') or []
    if isinstance(interests, str):
        # Vài mô hình trả một chuỗi thay vì mảng dù schema đã khai rõ.
        interests = [interests]
    profile['interests'] = [
        str(item).strip() for item in interests if str(item or '').strip()
    ][:10]
    profile['need_text'] = str(data.get('need_text') or '').strip()
    intent = str(data.get('intent') or '').strip()
    profile['intent'] = intent if intent in INTENT_CHOICES else ''
    urgency = str(data.get('urgency') or '').strip()
    profile['urgency'] = urgency if urgency in URGENCY_CHOICES else ''
    return profile


# Mã lỗi đáng thử lại. 402 nằm trong này vì OpenRouter dùng nó cho
# ``in_flight_budget_exhausted``: ngân sách request đang bay bị cạn khi chạy
# hàng loạt, và nó **tự hồi** khi các request trước settle - chính thông điệp
# lỗi nói "Retry after in-flight requests settle". Coi nó là lỗi chết người thì
# một lệnh backfill 2.500 hội thoại sẽ chết ở khoảng thứ 200 dù tài khoản hoàn
# toàn dùng được; đo thực tế cho thấy chỉ cần chờ là chạy tiếp bình thường.
RETRYABLE_STATUS = (402, 408, 409, 429, 500, 502, 503, 504)

# 400 nhưng không phải lỗi của request: Google AI Studio (nhà cung cấp duy nhất
# OpenRouter có cho gemini-3.1-flash-lite-preview) thỉnh thoảng từ chối theo
# vùng, rồi lượt sau hai giây lại chạy. Sự cố 12/10/2026. Khớp hẹp theo nội
# dung để 400 thật (sai schema, sai model) vẫn dừng ngay.
TRANSIENT_400_MARKERS = ('User location is not supported',)


def _is_retryable(response):
    if response.status_code in RETRYABLE_STATUS:
        return True
    return response.status_code == 400 and any(m in response.text for m in TRANSIENT_400_MARKERS)

# Chờ tăng dần giữa các lần thử. Tổng tối đa ~46 giây, đủ để ngân sách in-flight
# settle mà không giữ một worker Celery quá lâu.
RETRY_BACKOFF_SECONDS = (4, 12, 30)


def _post_with_retry(api_url, payload, headers, timeout, model):
    """POST kèm thử lại cho những lỗi tự hết theo thời gian. ``None`` nếu bỏ cuộc."""
    import time

    from . import llm_health

    attempts = int(getattr(settings, 'PROFILE_EXTRACTION_RETRY_ATTEMPTS', 3))
    attempts = max(0, min(attempts, len(RETRY_BACKOFF_SECONDS)))
    last_status, last_detail = None, ''

    for attempt in range(attempts + 1):
        try:
            response = requests.post(api_url, json=payload, headers=headers, timeout=timeout)
        except requests.RequestException:
            logger.warning(
                'Không gọi được endpoint trích xuất hồ sơ (model=%s, lần %s)',
                model, attempt + 1, exc_info=True,
            )
            response = None
            last_status, last_detail = None, 'connection error'
        else:
            if response.status_code < 400:
                return response
            last_status, last_detail = response.status_code, response.text[:300]
            if not _is_retryable(response):
                logger.warning(
                    'Endpoint trích xuất hồ sơ trả %s (model=%s): %s',
                    response.status_code, model, response.text[:300],
                )
                llm_health.record_failure(last_status, last_detail)
                return None

        if attempt >= attempts:
            break
        delay = RETRY_BACKOFF_SECONDS[attempt]
        logger.info(
            'Trích xuất hồ sơ: chờ %ss rồi thử lại (model=%s, lần %s/%s)',
            delay, model, attempt + 1, attempts,
        )
        time.sleep(delay)

    logger.warning(
        'Bỏ qua trích xuất sau %s lần thử (model=%s, lỗi cuối %s): %s',
        attempts + 1, model, last_status, last_detail[:200],
    )
    llm_health.record_failure(last_status, last_detail)
    return None


def call_openai_json(system_prompt, user_content, schema_name, schema, max_tokens=800):
    """
    Một lượt gọi endpoint **OpenAI-compatible** trả về JSON đúng ``schema``.

    Cố ý không buộc vào một nhà cung cấp nào: cùng một hình dạng request chạy
    được với OpenRouter (mặc định), OpenAI, Groq, DeepSeek, endpoint tương thích
    của Gemini, lẫn một máy chủ tự dựng (vLLM/Ollama) trong mạng nội bộ. Muốn
    đổi sang chỗ rẻ hơn thì đổi ``PROFILE_EXTRACTION_API_URL`` +
    ``PROFILE_EXTRACTION_MODEL``, không phải sửa code.

    Dùng ``requests`` chứ không thêm SDK: repo đã gọi đúng endpoint này cho
    việc đọc ảnh (``core/image_extraction.py``), và một phụ thuộc mới cho một
    lượt POST là cái giá không đáng trả.

    Dùng chung cho trích xuất hồ sơ và phân loại chủ đề nhu cầu
    (``core/need_topics.py``), để cả hai cùng đi qua một hàng rào SSRF, một
    chính sách thử lại và một cách gỡ nội dung trả về.

    Trả ``None`` khi chưa cấu hình hoặc khi gọi lỗi.
    """
    api_key = openai_api_key()
    if not api_key:
        logger.warning(
            'Gọi LLM (%s) nhưng thiếu PROFILE_EXTRACTION_API_KEY (và cả OPENROUTER_API_KEY)',
            schema_name,
        )
        return None

    api_url = str(getattr(settings, 'PROFILE_EXTRACTION_API_URL', '') or '').strip()
    model = str(getattr(settings, 'PROFILE_EXTRACTION_MODEL', '') or '').strip() or DEFAULT_OPENAI_MODEL
    timeout = int(getattr(settings, 'PROFILE_EXTRACTION_TIMEOUT', 30))

    # Cùng một hàng rào SSRF mà đường đọc ảnh đang đi qua: URL này đến từ biến
    # môi trường, và một biến môi trường bị sửa không được phép biến worker
    # thành công cụ quét mạng nội bộ.
    allowed_hosts = list(getattr(settings, 'PROFILE_EXTRACTION_ALLOWED_HOSTS', []) or [])
    ok_url, reason = validate_outbound_url(
        api_url,
        allowed_schemes=('https', 'http') if allowed_hosts else ('https',),
        allowed_hosts=allowed_hosts or None,
    )
    if not ok_url:
        logger.warning('Chặn URL gọi LLM: %s (%s)', api_url, reason)
        return None

    payload = {
        'model': model,
        'messages': [
            {'role': 'system', 'content': system_prompt},
            {'role': 'user', 'content': user_content},
        ],
        # Đây là việc đọc và xếp loại, không phải viết. Nhiệt độ 0 để cùng một
        # đầu vào chạy lại hai lần không ra hai kết quả khác nhau.
        'temperature': 0,
        'max_tokens': max_tokens,
        'response_format': {
            'type': 'json_schema',
            'json_schema': {'name': schema_name, 'strict': True, 'schema': schema},
        },
    }
    headers = {
        'Authorization': f'Bearer {api_key}',
        'Content-Type': 'application/json',
        'Accept': 'application/json',
    }

    response = _post_with_retry(api_url, payload, headers, timeout, model)
    if response is None:
        return None

    try:
        body = response.json()
        choices = body.get('choices') or []
        content = choices[0]['message']['content']
        if isinstance(content, list):
            # Một số gateway trả content dạng mảng block thay vì chuỗi.
            content = ''.join(
                str(block.get('text', '')) for block in content if isinstance(block, dict)
            )
        data = parse_json_object(str(content or ''))
    except (ValueError, KeyError, IndexError, TypeError):
        logger.warning(
            'LLM trả nội dung không đọc được (%s, model=%s)', schema_name, model, exc_info=True,
        )
        return None

    if not isinstance(data, dict):
        logger.warning('LLM trả về không phải JSON object (%s, model=%s)', schema_name, model)
        return None
    from . import llm_health
    llm_health.record_success()
    return data


def current_model():
    """Tên mô hình đang cấu hình — để ghi kèm kết quả cho truy vết."""
    return str(getattr(settings, 'PROFILE_EXTRACTION_MODEL', '') or '').strip() or DEFAULT_OPENAI_MODEL


def extract_with_openai(transcript):
    """
    Đọc transcript qua endpoint OpenAI-compatible (xem ``call_openai_json``).

    Trả ``None`` khi chưa cấu hình hoặc khi gọi lỗi - nơi gọi sẽ dùng kết quả
    quy tắc, chứ không để cả tác vụ chết theo.
    """
    data = call_openai_json(
        EXTRACTION_SYSTEM_PROMPT, transcript, 'customer_profile', PROFILE_JSON_SCHEMA,
    )
    if data is None:
        return None
    return _profile_from_payload(data, 'openai')


TEXT_FIELDS = ('name', 'phone', 'address', 'need_text', 'intent', 'urgency')

# Những trường mô hình đọc đúng hơn quy tắc, nên nó được ghi đè chứ không chỉ
# lấp chỗ trống. Nếu không tách ra, ``_layer()`` sẽ giữ nguyên phán đoán từ
# khoá (luôn có sẵn) và kết quả của mô hình không bao giờ được dùng - đúng cái
# bẫy mà backend 'claude' mắc phải từ đầu.
#
# 'phone' và 'name' cố ý **không** nằm đây: quy tắc khớp nguyên văn chuỗi khách
# gõ, còn mô hình có thể chuẩn hoá hoặc đọc nhầm số của cửa hàng thành số khách.
MODEL_OWNED_FIELDS = ('intent', 'need_text', 'urgency')


def _layer(profile, source):
    """
    Chồng một nguồn yếu hơn lên hồ sơ: chỉ điền vào ô còn trống.

    Nguồn mạnh hơn luôn được chồng sau, nên thứ tự gọi quyết định độ ưu tiên
    chứ không phải phép gán.
    """
    for field in TEXT_FIELDS:
        if not profile.get(field) and source.get(field):
            profile[field] = source[field]
    merged = list(profile.get('interests') or [])
    for item in source.get('interests') or []:
        if item and item not in merged:
            merged.append(item)
    profile['interests'] = merged
    return profile


def extract_profile(conversation):
    """
    Hồ sơ đọc được từ hội thoại này, hoặc ``None`` nếu không có gì dùng được.

    Ba nguồn, mỗi nguồn mạnh ở một phần khác nhau:

    1. ``rules``    — SĐT và tên khách tự khai trong tin nhắn. Khớp nguyên văn
       nên đây là nguồn đáng tin nhất cho hai trường đó.
    2. ``mô hình``  — nhu cầu, sản phẩm/dịch vụ quan tâm, mức độ khẩn. Những
       trường này mô hình đọc đúng hơn hẳn nên nó **ghi đè** phán đoán từ khoá
       (xem ``MODEL_OWNED_FIELDS``), phần còn lại chỉ lấp chỗ trống.
    3. ``metadata`` — tên hiển thị và SĐT kênh đã ghi sẵn. Rẻ và phủ rộng nhưng
       tên có thể chỉ là biệt danh Facebook, nên chồng cuối cùng.
    """
    messages = conversation_messages(conversation)
    metadata_profile = extract_from_metadata(conversation)
    if not messages:
        # Hội thoại chưa có tin nhắn nào đọc được vẫn có thể đã biết tên và
        # SĐT từ metadata của kênh.
        profile = metadata_profile
    else:
        profile = extract_with_rules(messages)
        backend = resolve_backend()
        if backend in ('openai', 'claude') and _worth_asking_a_model(messages):
            transcript = build_transcript(messages)
            enriched = (
                extract_with_openai(transcript) if backend == 'openai'
                else extract_with_claude(transcript)
            )
            if enriched is not None:
                for field in MODEL_OWNED_FIELDS:
                    if enriched.get(field):
                        profile[field] = enriched[field]
                profile = _layer(profile, enriched)
                profile['backend'] = f'rules+{backend}'
        profile = _layer(profile, metadata_profile)

    if not any(
        profile.get(field)
        for field in ('phone', 'name', 'address', 'interests', 'need_text', 'intent')
    ):
        return None
    return profile
