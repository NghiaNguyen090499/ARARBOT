"""
Tóm tắt lịch sử khách hàng bằng LLM, viết cuốn chiếu.

Trước khi gọi một khách đã nhắn qua lại nhiều ngày, nhân viên phải mở hội thoại
đọc lại từ đầu: hồ sơ chỉ có một câu "nhu cầu hiện tại", đọc từ 40 tin gần nhất
và bị ghi đè mỗi lần — khách bị gì, mổ khi nào, đã được báo giá bao nhiêu, còn
băn khoăn gì, đã hẹn gì đều không còn.

Cách làm:

* **Cuốn chiếu theo con trỏ.** ``Customer.history_summary_until`` là mốc tin
  nhắn cuối đã được tóm tắt. Mỗi lượt, mô hình nhận *bản tóm tắt hiện tại + các
  tin nhắn sau mốc đó* và viết bản mới. Hội thoại dài vài tháng không mất phần
  đầu, và chi phí mỗi lượt không lớn dần theo độ dài hội thoại.
* **Chia đoạn theo thời gian.** Lần đầu gặp một hội thoại dài, tin nhắn được đọc
  từng đoạn từ cũ tới mới; con trỏ lưu sau mỗi đoạn nên lượt bị ngắt giữa chừng
  chạy tiếp được, không làm lại.
* **Khung cố định** để đọc lướt: tình trạng, đã được tư vấn gì, băn khoăn, đã hẹn
  gì, bước tiếp theo, mức sẵn sàng.
* **Chống bịa**: chỉ ghi điều có trong hội thoại; giá/lịch hẹn chỉ ghi khi đã
  được nói rõ, kèm ai nói.
* **Truy vết**: mỗi bản lưu một ``CustomerSummarySnapshot`` (dữ liệu, mốc tin
  cuối, số tin thêm vào, mô hình).

Gọi lỗi thì giữ nguyên bản cũ — không có phương án dự phòng bằng từ khoá cho
việc tóm tắt, và một bản tóm tắt sai tệ hơn là không có.
"""
import json
import logging

from django.conf import settings
from django.utils import timezone

logger = logging.getLogger(__name__)

CHUNK_MAX_MESSAGES = 80
CHUNK_MAX_CHARS = 8000
MAX_CHUNKS_PER_RUN = 6
# Hội thoại một-hai câu thì "nhu cầu hiện tại" đã đủ; tóm tắt chỉ tốn tiền.
MIN_MESSAGES = 3
MAX_LIST_ITEMS = 5

READINESS = {
    'cao': ('Sẵn sàng cao', 'is-high'),
    'trung_binh': ('Đang cân nhắc', 'is-mid'),
    'thap': ('Còn xa', 'is-low'),
    'chua_ro': ('Chưa rõ', 'is-unknown'),
}

SUMMARY_SCHEMA = {
    'type': 'object',
    'properties': {
        'overview': {'type': 'string', 'description': '1–2 câu: khách là ai, cần gì, đang ở đâu trong quá trình.'},
        'situation': {'type': 'string', 'description': 'Tình trạng / hoàn cảnh của khách.'},
        'advised': {'type': 'string', 'description': 'Khách đã được tư vấn / báo những gì, ai báo.'},
        'concerns': {'type': 'array', 'items': {'type': 'string'}, 'description': 'Băn khoăn, rào cản còn lại.'},
        'commitments': {'type': 'array', 'items': {'type': 'string'}, 'description': 'Lịch hẹn, lời hứa của hai bên.'},
        'next_step': {'type': 'string', 'description': 'Một hành động cụ thể nhân viên nên làm tiếp.'},
        'readiness': {'type': 'string', 'enum': list(READINESS)},
        'readiness_reason': {'type': 'string'},
    },
    'required': ['overview', 'situation', 'advised', 'concerns', 'commitments',
                 'next_step', 'readiness', 'readiness_reason'],
    'additionalProperties': False,
}

SITUATION_LABELS = {
    'healthcare': 'Tình trạng',
    'beauty_spa': 'Tình trạng / mong muốn',
}

# Mục "situation" nghĩa là gì, theo ngành. Thử trên hội thoại IRC thật: không
# nói rõ thì mô hình dồn cả chuyện đi lại, lịch hẹn vào đây và lặp lại mục khác.
SITUATION_GUIDES = {
    'healthcare': 'situation = chấn thương / bệnh, bên nào, mổ hay chưa và khi nào, đang ở giai đoạn hồi phục nào, triệu chứng hiện tại. KHÔNG ghi chuyện đi lại, lịch hẹn hay giá vào mục này.',
    'beauty_spa': 'situation = tình trạng da / cơ thể và kết quả khách mong muốn. KHÔNG ghi lịch hẹn hay giá vào mục này.',
}
DEFAULT_SITUATION_GUIDE = 'situation = hoàn cảnh và nhu cầu cụ thể của khách (mua gì, cho ai, dùng vào việc gì). KHÔNG ghi lịch hẹn hay giá vào mục này.'

SYSTEM_PROMPT = """Bạn là trợ lý ghi hồ sơ chăm sóc khách hàng cho {company}{industry}.
Bạn nhận BẢN TÓM TẮT HIỆN TẠI (có thể rỗng) và các TIN NHẮN MỚI của cùng một khách, rồi viết BẢN TÓM TẮT MỚI để nhân viên đọc trong 15 giây trước khi gọi cho khách.

Nguyên tắc bắt buộc:
- Chỉ ghi điều có trong tin nhắn hoặc trong bản tóm tắt hiện tại. Không suy diễn, không tự chẩn đoán, không đoán giá.
- Giá, phí, địa chỉ cơ sở, lịch hẹn: chỉ ghi khi đã được nói RÕ trong chat, và ghi ai nói (vd "Tư vấn báo phí khám 600.000đ"). "Tư vấn" là bên trả lời khách (bot hoặc nhân viên).
- Cập nhật chứ không chép lại: giữ thông tin cũ còn đúng, thay thông tin đã đổi, bỏ băn khoăn đã được giải đáp, ghi rõ lịch hẹn đã qua hay đã đổi.
- Mốc thời gian: khi khách nói "mai", "thứ 5", "tuần sau", quy ra ngày cụ thể theo thời điểm của tin nhắn đó, vd "thứ 5 (03/10)".
- {situation_guide}
- Thời điểm hiện tại được cho ở đầu tin nhắn. Dùng nó để nói rõ lịch hẹn nào đã qua, và khách đã chờ phản hồi bao lâu nếu tin cuối là của khách (vd "Khách chờ được báo lịch từ 08/08, đã gần 2 tháng"). next_step phải hợp với thời điểm hiện tại, không phải thời điểm của tin cuối.
- Không chép số điện thoại hay địa chỉ nhà riêng của khách vào tóm tắt (hồ sơ đã có ô riêng).
- Ngắn gọn: mỗi mục tối đa 2 câu; mỗi danh sách tối đa {max_items} ý. Mục chưa có thông tin thì để chuỗi rỗng hoặc mảng rỗng.
- next_step: một hành động cụ thể cho nhân viên, dựa trên tình hình (vd "Gọi xác nhận lịch khám sáng thứ 5 (03/10)").
- readiness: "cao" = khách hỏi/đồng ý lịch, muốn đến, hoặc chủ động xin được gọi; "trung_binh" = đang hỏi giá/tư vấn cụ thể cho trường hợp của mình; "thap" = hỏi chung chung, hoặc vướng rào cản lớn (ở xa, chê đắt) chưa giải quyết; "chua_ro" = chưa đủ thông tin.
- Viết tiếng Việt có dấu, giọng ghi chú công việc, không chào hỏi."""


def _llm_available():
    from .profile_extraction import openai_api_key, resolve_backend

    return resolve_backend() == 'openai' and bool(openai_api_key())


def enabled():
    return bool(getattr(settings, 'CUSTOMER_SUMMARY_ENABLED', True))


def _line(message):
    who = 'Khách' if message['direction'] == 'in' else 'Tư vấn'
    text = ' '.join((message.get('text') or '').split())
    if not text:
        text = '[đính kèm]' if message.get('attachments') else ''
    if not text:
        return ''
    when = timezone.localtime(message['ts']).strftime('%d/%m %H:%M')
    return f'[{when}] {who}: {text[:1200]}'


def _pending_messages(customer):
    from .models import Message

    qs = Message.objects.filter(session_id=customer.conversation.session_id).order_by('ts')
    if customer.history_summary_until:
        qs = qs.filter(ts__gt=customer.history_summary_until)
    return list(qs.values('direction', 'text', 'attachments', 'ts'))


def _chunks(messages):
    """Đoạn liên tiếp theo thời gian, mỗi đoạn trong trần số tin và số ký tự."""
    chunk, size = [], 0
    for message in messages:
        line = _line(message)
        if not line:
            continue
        if chunk and (len(chunk) >= CHUNK_MAX_MESSAGES or size + len(line) > CHUNK_MAX_CHARS):
            yield chunk
            chunk, size = [], 0
        chunk.append((message, line))
        size += len(line) + 1
    if chunk:
        yield chunk


def _clean(data):
    def text(value, limit=400):
        return ' '.join(str(value or '').split())[:limit]

    def items(value):
        if not isinstance(value, list):
            return []
        return [text(v, 200) for v in value if text(v)][:MAX_LIST_ITEMS]

    readiness = data.get('readiness') if data.get('readiness') in READINESS else 'chua_ro'
    return {
        'overview': text(data.get('overview'), 500),
        'situation': text(data.get('situation')),
        'advised': text(data.get('advised')),
        'concerns': items(data.get('concerns')),
        'commitments': items(data.get('commitments')),
        'next_step': text(data.get('next_step'), 300),
        'readiness': readiness,
        'readiness_reason': text(data.get('readiness_reason'), 200),
    }


def _summarize_chunk(previous, lines, company, industry):
    from .profile_extraction import call_openai_json

    system = SYSTEM_PROMPT.format(
        company=company or 'doanh nghiệp',
        industry=f' (ngành {industry})' if industry else '',
        max_items=MAX_LIST_ITEMS,
        situation_guide=SITUATION_GUIDES.get(industry, DEFAULT_SITUATION_GUIDE),
    )
    current = json.dumps(previous, ensure_ascii=False) if previous else '(chưa có — đây là lần tóm tắt đầu tiên)'
    now = timezone.localtime().strftime('%H:%M %d/%m/%Y')
    user = (
        f'THỜI ĐIỂM HIỆN TẠI: {now}\n\n'
        f'BẢN TÓM TẮT HIỆN TẠI:\n{current}\n\nTIN NHẮN MỚI:\n' + '\n'.join(lines)
    )
    data = call_openai_json(system, user, 'customer_history_summary', SUMMARY_SCHEMA, max_tokens=900)
    return _clean(data) if data else None


def summarize_customer(customer, force=False):
    """
    Cập nhật bản tóm tắt của một khách. Trả về trạng thái:
    ``updated`` / ``up_to_date`` / ``too_short`` / ``no_llm`` / ``disabled`` /
    ``no_conversation`` / ``error`` (bản cũ được giữ nguyên, con trỏ không lùi).
    """
    from .models import Customer, CustomerSummarySnapshot
    from .profile_extraction import current_model

    if not enabled():
        return 'disabled'
    if not customer.conversation_id:
        return 'no_conversation'

    if force:
        customer.history_summary, customer.history_summary_until = {}, None
        customer.history_summary_messages = 0

    messages = _pending_messages(customer)
    if not messages:
        return 'up_to_date'
    if not customer.history_summary and len(messages) < MIN_MESSAGES:
        return 'too_short'
    if not _llm_available():
        return 'no_llm'

    company = getattr(customer.company, 'name', '') if customer.company_id else ''
    industry = (getattr(customer.company, 'industry', '') or '') if customer.company_id else ''
    summary = customer.history_summary or {}
    covered = customer.history_summary_messages
    status = 'up_to_date'

    for n, chunk in enumerate(_chunks(messages)):
        if n >= MAX_CHUNKS_PER_RUN:
            break  # phần còn lại chạy ở lượt sau, con trỏ đã lưu
        result = _summarize_chunk(summary, [line for _, line in chunk], company, industry)
        if result is None:
            return 'error' if status == 'up_to_date' else status
        summary = result
        until = chunk[-1][0]['ts']
        covered += len(chunk)
        now = timezone.now()
        # update() thay vì save(): tóm tắt không phải là "hồ sơ đổi", không được
        # đẩy updated_at — cột đó đang được dùng để xếp "hồ sơ mới cập nhật".
        Customer.objects.filter(pk=customer.pk).update(
            history_summary=summary, history_summary_at=now,
            history_summary_until=until, history_summary_messages=covered,
        )
        CustomerSummarySnapshot.objects.create(
            customer_id=customer.pk, data=summary, until=until,
            messages_added=len(chunk), model=current_model(),
        )
        customer.history_summary, customer.history_summary_until = summary, until
        customer.history_summary_messages, customer.history_summary_at = covered, now
        status = 'updated'
    return status


def summarize_customer_safely(customer):
    """Gọi sau khi trích xuất hồ sơ; không bao giờ làm hỏng tác vụ trích xuất."""
    try:
        return summarize_customer(customer)
    except Exception:
        logger.warning('Không tóm tắt được lịch sử customer=%s', customer.pk, exc_info=True)
        return None


# --------------------------------------------------------------- hiển thị

def display(summary, industry=''):
    """Dữ liệu đã sắp cho template; ``None`` nếu chưa có tóm tắt."""
    if not summary or not summary.get('overview'):
        return None
    label, css = READINESS.get(summary.get('readiness'), READINESS['chua_ro'])
    rows = [
        (SITUATION_LABELS.get(industry, 'Tình huống của khách'), summary.get('situation')),
        ('Đã được tư vấn', summary.get('advised')),
        ('Còn băn khoăn', summary.get('concerns') or []),
        ('Đã hẹn', summary.get('commitments') or []),
    ]
    return {
        'overview': summary.get('overview'),
        # Khoá là 'entries' chứ không phải 'items': với dòng dạng văn bản, template
        # Django tra row.items không thấy khoá sẽ gọi dict.items() và in ra
        # "('label', 'Tình trạng')" — lỗi này đã lên production một lần.
        'rows': [
            {'label': k, 'entries': v if isinstance(v, list) else [], 'text': '' if isinstance(v, list) else v}
            for k, v in rows if v
        ],
        'next_step': summary.get('next_step'),
        'readiness': summary.get('readiness'),
        'readiness_label': label,
        'readiness_class': css,
        'readiness_reason': summary.get('readiness_reason'),
    }
