"""
Đọc hồ sơ khách ra từ chính transcript hội thoại.

Đây là nguồn dữ liệu thứ hai cho ``/customers/`` và ``/sales/``, đứng độc lập
với webhook Flowise. Lý do cần nó: đường nạp cũ phụ thuộc vào việc agent Flowise
của từng tenant có được cấu hình gọi ngược về ``/flowise/webhook/`` hay không -
một thiết lập nằm ngoài repo. Bản triển khai nào quên thì hai trang đó trống
rỗng dù hội thoại vẫn chảy về đều đặn.

Hai backend:

* ``rules``  - dò SĐT và tên bằng biểu thức chính quy trên lời khách. Không gọi
  ra ngoài, không tốn gì, chạy được ngay. Bắt được phần lớn giá trị vì số điện
  thoại thường xuất hiện nguyên văn trong tin nhắn.
* ``claude`` - thêm một lượt gọi Claude với JSON schema để lấy nhu cầu, dịch vụ
  quan tâm và mức độ khẩn - những thứ quy tắc không đọc được.

Việc trích xuất cố ý **không** nằm trong đường trả lời khách: đường đó đã tốn
15 giây mỗi lượt gọi Flowise và đang gặp 409 khi các lượt chồng nhau. Chậm vài
phút không sao, mất dữ liệu mới là vấn đề.
"""
import json
import logging
import re

from django.conf import settings

from .lead_capture import normalize_phone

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
    """Transcript dạng text để đưa cho mô hình."""
    lines = []
    for message in messages:
        who = 'Khách' if message.get('direction') == 'in' else 'Tư vấn'
        lines.append(f"{who}: {message['text'].strip()}")
    return '\n'.join(lines)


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
    "giá bao nhiêu" và "đặt lịch" chứ không bắt được ẩn ý. Đổi
    PROFILE_EXTRACTION_BACKEND sang 'claude' nếu cần đọc đúng sắc thái.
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


def extract_with_claude(transcript):
    """
    Nhờ Claude đọc transcript và trả về hồ sơ đúng schema.

    Dùng structured output nên JSON luôn hợp lệ, không phải gỡ chuỗi bằng tay.
    Effort để ``low``: đây là tác vụ trích xuất đơn giản chạy nền cho từng hội
    thoại, không cần suy luận sâu và không đáng trả giá của mức cao hơn.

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

    client = anthropic.Anthropic(api_key=api_key)
    try:
        response = client.messages.create(
            model=getattr(settings, 'PROFILE_EXTRACTION_MODEL', 'claude-opus-5'),
            max_tokens=2000,
            system=EXTRACTION_SYSTEM_PROMPT,
            messages=[{'role': 'user', 'content': transcript}],
            output_config={
                'effort': 'low',
                'format': {'type': 'json_schema', 'schema': PROFILE_JSON_SCHEMA},
            },
        )
    except Exception:
        logger.exception('Gọi Claude để trích xuất hồ sơ thất bại')
        return None

    if response.stop_reason == 'refusal':
        logger.warning('Claude từ chối trích xuất hồ sơ: %s', response.stop_details)
        return None

    text = next((block.text for block in response.content if block.type == 'text'), '')
    try:
        data = json.loads(text)
    except (TypeError, ValueError):
        logger.warning('Claude trả về JSON không đọc được khi trích xuất hồ sơ')
        return None

    profile = empty_profile()
    profile['backend'] = 'claude'
    profile['name'] = str(data.get('name') or '').strip()
    profile['phone'] = str(data.get('phone') or '').strip()
    profile['address'] = str(data.get('address') or '').strip()
    interests = data.get('interests') or []
    profile['interests'] = [
        str(item).strip() for item in interests if str(item or '').strip()
    ][:10]
    profile['need_text'] = str(data.get('need_text') or '').strip()
    intent = str(data.get('intent') or '').strip()
    profile['intent'] = intent if intent in INTENT_CHOICES else ''
    urgency = str(data.get('urgency') or '').strip()
    profile['urgency'] = urgency if urgency in URGENCY_CHOICES else ''
    return profile


TEXT_FIELDS = ('name', 'phone', 'address', 'need_text', 'intent', 'urgency')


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

    Ba nguồn, xếp theo độ tin cậy tăng dần và chồng lên nhau bằng
    ``_layer()`` — nguồn sau chỉ lấp ô nguồn trước để trống:

    1. ``metadata`` — tên hiển thị và SĐT kênh đã ghi sẵn. Rẻ, phủ rộng, nhưng
       tên có thể là biệt danh Facebook.
    2. ``rules``    — SĐT và tên khách tự khai trong tin nhắn. Khớp nguyên văn
       nên đáng tin hơn metadata.
    3. ``claude``   — nhu cầu, dịch vụ quan tâm, mức độ khẩn. Chỉ chạy khi
       được cấu hình.
    """
    messages = conversation_messages(conversation)
    metadata_profile = extract_from_metadata(conversation)
    if not messages:
        # Hội thoại chưa có tin nhắn nào đọc được vẫn có thể đã biết tên và
        # SĐT từ metadata của kênh.
        profile = metadata_profile
    else:
        profile = extract_with_rules(messages)
        backend = getattr(settings, 'PROFILE_EXTRACTION_BACKEND', 'rules')
        if backend == 'claude':
            enriched = extract_with_claude(build_transcript(messages))
            if enriched is not None:
                profile = _layer(profile, enriched)
                profile['backend'] = 'rules+claude'
        profile = _layer(profile, metadata_profile)

    if not any(
        profile.get(field)
        for field in ('phone', 'name', 'address', 'interests', 'need_text', 'intent')
    ):
        return None
    return profile
