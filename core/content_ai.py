"""
AI soạn NHÁP nội dung marketing: bài SEO, bài Fanpage, mẫu quảng cáo, meta description, FAQ.

Nguyên tắc (đã chốt với chủ sản phẩm, xem /bai-viet/ và /fanpage/):

* AI chỉ soạn nháp. Không đường nào trong module này xuất bản hay đăng bài —
  mọi thứ đi qua đúng luồng duyệt "manager soạn, admin duyệt" như bài người viết.
* AI chỉ được nói về ARARBOT trong phạm vi ``PRODUCT_FACTS``. Không bịa số liệu,
  lời khách hàng, tên khách hàng. ``find_claims()`` tô ra những chỗ vẫn lọt để
  người duyệt kiểm.
* Hạn mức chi tiêu tháng riêng (``CONTENT_AI_MONTHLY_BUDGET_USD``) để việc soạn
  nội dung không bao giờ ăn hết số dư OpenRouter mà bot trả lời khách đang dùng.
* Lỗi ở đây KHÔNG ghi vào ``llm_health``: dải cảnh báo đỏ trong console là cho
  việc đọc hội thoại khách; hết hạn mức soạn bài không phải sự cố vận hành.

Gọi qua endpoint OpenAI-compatible (OpenRouter) giống ``profile_extraction``,
dùng chung khoá và hàng rào SSRF, nhưng model riêng (``CONTENT_AI_MODEL``):
viết bài cần model viết tốt, còn đọc-điền-ô dùng model rẻ.
"""
import logging
import re
import threading
from decimal import Decimal

import requests
from django.conf import settings
from django.db import close_old_connections
from django.db.models import Sum
from django.utils import timezone

from .llm_json import parse_json_object
from .network_security import validate_outbound_url

logger = logging.getLogger(__name__)

TIMEOUT_SECONDS = 300

# Chỉ những gì sản phẩm làm được thật — đối chiếu với menu console và code.
# Thêm tính năng mới vào đây khi nó đã chạy trên production, không trước.
PRODUCT_FACTS = """
ARARBOT (asa.arar.vn) là phần mềm của Công ty CP Tự động hoá ARAR. Những gì sản phẩm LÀM ĐƯỢC:
- Hộp thư đa kênh: gom tin nhắn Facebook Messenger, Zalo OA và khung chat website về một màn hình.
- Chatbot AI trả lời tự động theo bộ tình huống (ý định) dựng sẵn cho từng ngành: y tế & nha khoa,
  spa & thẩm mỹ, nhà hàng & F&B, thời trang & mỹ phẩm, điện thoại & điện máy, bất động sản,
  du lịch & khách sạn, giáo dục & trung tâm, sửa chữa & dịch vụ tại nhà, dịch vụ tổng quát.
- Bot nhận ra ý định khách, hỏi thêm thông tin còn thiếu, và chuyển hội thoại cho nhân viên khi cần
  (ví dụ khách kể triệu chứng thì luôn chuyển người, bot không tư vấn chuyên môn y tế).
- Chế độ "duyệt tin AI": AI soạn câu trả lời, nhân viên đọc/sửa rồi mới gửi cho khách.
- Kho tri thức: nạp tài liệu (giá, chính sách, sản phẩm) để bot trả lời theo dữ liệu của doanh nghiệp.
- Mẫu tin nhắn gõ tắt: nhân viên gõ dấu "/" + từ khoá trong ô chat để chèn câu mẫu.
- CRM bán hàng: hồ sơ khách tự điền từ hội thoại (tên, SĐT, nhu cầu), pipeline theo dõi khách tới lúc chốt.
- Thống kê & KPI hội thoại: tỉ lệ xin được số điện thoại, xác định được nhu cầu, thời gian phản hồi.
- Hàng đợi xử lý, phân công hội thoại, phân quyền 4 cấp (admin, manager, agent, viewer).
- Bot chạy 24/7, kể cả ngoài giờ làm việc.
KHÔNG được khẳng định: tích hợp phần mềm kế toán, quản lý kho/tồn kho, công nợ, gửi tin hàng loạt,
gọi điện tự động, số lượng khách hàng đang dùng, tên khách hàng cụ thể, kết quả % / doanh thu tăng bao nhiêu.
""".strip()

HOUSE_RULES = """
Quy tắc viết (bắt buộc):
- Tiếng Việt tự nhiên, xưng "bạn", giọng người làm nghề chia sẻ kinh nghiệm thực tế, không sáo rỗng, không quảng cáo lộ liễu.
- KHÔNG bịa số liệu, phần trăm, nghiên cứu, lời khách hàng, tên doanh nghiệp, câu chuyện "một khách hàng của chúng tôi".
  Nếu cần ví dụ, dùng tình huống giả định nói rõ là ví dụ ("ví dụ: khách nhắn lúc 22h…").
- Chỉ nhắc tính năng ARARBOT có trong danh sách sự thật. Phần lớn bài là kiến thức hữu ích tự thân; ARARBOT chỉ xuất hiện ở 1–2 đoạn cuối.
- Không hứa hẹn kết quả ("chắc chắn", "đảm bảo", "100%", "tăng gấp đôi doanh thu").
- Nội dung liên quan sức khoẻ: không chẩn đoán, không khuyên điều trị; nói về cách trung tâm tư vấn khách.
""".strip()

# Những mẫu câu cần người duyệt nhìn lại: số liệu, lời hứa, lời khách, câu nhắm vào bệnh của người đọc.
CLAIM_PATTERNS = [
    (re.compile(r'\d+(?:[.,]\d+)?\s*(?:%|phần trăm|lần|x\b)', re.I), 'Số liệu / tỉ lệ — có nguồn không?'),
    # "không đảm bảo", "chưa chắc chắn" là câu nói thật có trách nhiệm, không phải lời hứa.
    (re.compile(r'(?<!không )(?<!chưa )(?<!chẳng )\b(?:đảm bảo|cam kết|chắc chắn|100%|tuyệt đối|số 1|hàng đầu|duy nhất)\b', re.I),
     'Lời hứa / so sánh tuyệt đối'),
    (re.compile(r'(?:khách hàng|anh|chị|chủ shop|chủ spa)[^.!?\n]{0,40}(?:chia sẻ|nói|kể|cho biết)', re.I), 'Có vẻ là lời khách hàng — có thật không?'),
    (re.compile(r'(?:theo (?:nghiên cứu|thống kê|khảo sát|báo cáo))', re.I), 'Trích nghiên cứu/thống kê — nguồn nào?'),
    (re.compile(r'\bbạn (?:đang )?(?:bị|mắc|đau)\b', re.I), 'Nhắm vào bệnh của người đọc — Meta cấm trong quảng cáo'),
]


class ContentAIError(Exception):
    """Lỗi người dùng đọc được (hết hạn mức, chưa cấu hình, AI trả sai định dạng…)."""


# --------------------------------------------------------------------------
# Hạn mức
# --------------------------------------------------------------------------

def monthly_budget():
    return Decimal(str(getattr(settings, 'CONTENT_AI_MONTHLY_BUDGET_USD', '10') or '0'))


def monthly_spend(now=None):
    from .models import ContentAIRun

    now = timezone.localtime(now or timezone.now())
    start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    total = ContentAIRun.objects.filter(created_at__gte=start).aggregate(total=Sum('cost_usd'))['total']
    return total or Decimal('0')


def budget_status():
    budget, spent = monthly_budget(), monthly_spend()
    return {
        'budget': budget,
        'spent': spent.quantize(Decimal('0.01')),
        'left': max(budget - spent, Decimal('0')).quantize(Decimal('0.01')),
        'exhausted': spent >= budget,
        'model': model_name(),
        'configured': bool(_api_key()),
    }


def model_name():
    return str(getattr(settings, 'CONTENT_AI_MODEL', '') or 'anthropic/claude-sonnet-5.5').strip()


def _api_key():
    from .profile_extraction import openai_api_key

    return openai_api_key()


# --------------------------------------------------------------------------
# Gọi model
# --------------------------------------------------------------------------
# Trần token đầu ra đặt rộng có chủ đích: tiếng Việt có dấu tốn ~2 token/chữ, và
# JSON bị cắt là mất trắng cả lượt gọi (vẫn tính tiền). Chỉ trả tiền cho token
# thực dùng, nên trần cao không làm lượt gọi đắt hơn.

def _call(run, system, user, max_tokens):
    """Một lượt gọi, trả về dict JSON. Ghi token + chi phí vào ``run``."""
    if not _api_key():
        raise ContentAIError('Chưa có khoá OpenRouter (OPENROUTER_API_KEY).')
    if monthly_spend() >= monthly_budget():
        raise ContentAIError(f'Đã dùng hết hạn mức {monthly_budget()} USD tháng này cho AI soạn nội dung.')

    api_url = str(getattr(settings, 'PROFILE_EXTRACTION_API_URL', '') or '').strip()
    allowed = list(getattr(settings, 'PROFILE_EXTRACTION_ALLOWED_HOSTS', []) or [])
    ok, reason = validate_outbound_url(api_url, allowed_schemes=('https',), allowed_hosts=allowed or None)
    if not ok:
        raise ContentAIError(f'URL gọi AI bị chặn: {reason}')

    payload = {
        'model': run.model,
        'messages': [{'role': 'system', 'content': system}, {'role': 'user', 'content': user}],
        'temperature': 0.7,
        'max_tokens': max_tokens,
        'response_format': {'type': 'json_object'},
        # OpenRouter trả kèm chi phí thật của lượt gọi -> tính hạn mức chính xác.
        'usage': {'include': True},
    }
    try:
        response = requests.post(api_url, json=payload, timeout=TIMEOUT_SECONDS, headers={
            'Authorization': f'Bearer {_api_key()}',
            'Content-Type': 'application/json',
            'X-Title': 'ARARBOT content',
        })
    except requests.RequestException as exc:
        raise ContentAIError(f'Không kết nối được AI ({exc.__class__.__name__}).') from exc

    try:
        body = response.json()
    except ValueError:
        body = {}
    if response.status_code != 200 or 'error' in body:
        message = (body.get('error') or {}).get('message') if isinstance(body.get('error'), dict) else body.get('error')
        if response.status_code == 402:
            message = 'Tài khoản OpenRouter hết số dư.'
        raise ContentAIError(f'AI trả lỗi {response.status_code}: {str(message or response.text[:200])[:300]}')

    usage = body.get('usage') or {}
    run.prompt_tokens += int(usage.get('prompt_tokens') or 0)
    run.completion_tokens += int(usage.get('completion_tokens') or 0)
    run.cost_usd += Decimal(str(usage.get('cost') or 0))
    run.save(update_fields=['prompt_tokens', 'completion_tokens', 'cost_usd'])

    choice = (body.get('choices') or [{}])[0]
    if choice.get('finish_reason') == 'length':
        # Tiếng Việt có dấu tốn token hơn tiếng Anh nhiều: hết trần là JSON bị cắt giữa chừng.
        raise ContentAIError('AI viết dài quá giới hạn và bị cắt giữa chừng. Thử lại, hoặc thu hẹp chủ đề.')
    try:
        content = body['choices'][0]['message']['content']
        if isinstance(content, list):
            content = ''.join(str(b.get('text', '')) for b in content if isinstance(b, dict))
        data = parse_json_object(str(content or ''))
    except (KeyError, IndexError, TypeError, ValueError):
        data = None
    if not isinstance(data, dict):
        raise ContentAIError('AI trả nội dung không đúng định dạng. Thử lại.')
    return data


def start(kind, params, user=None, article=None, background=True):
    """Tạo lượt chạy và thực hiện (mặc định trong luồng nền). Trả về ContentAIRun."""
    from .models import ContentAIRun

    if monthly_spend() >= monthly_budget():
        raise ContentAIError(f'Đã dùng hết hạn mức {monthly_budget()} USD tháng này cho AI soạn nội dung.')
    if kind not in JOBS:
        raise ContentAIError('Loại việc không hợp lệ.')
    run = ContentAIRun.objects.create(
        kind=kind, params=params, model=model_name(), article=article,
        created_by=user if getattr(user, 'is_authenticated', False) else None,
    )
    if background:
        threading.Thread(target=_execute, args=(run.pk,), name=f'content-ai-{run.pk}', daemon=True).start()
    else:
        _execute(run.pk)
        run.refresh_from_db()
    return run


def _execute(run_id):
    from .models import ContentAIRun

    close_old_connections()
    run = ContentAIRun.objects.get(pk=run_id)
    try:
        run.output = JOBS[run.kind](run)
        run.status = 'done'
    except ContentAIError as exc:
        run.status, run.error = 'failed', str(exc)
    except Exception as exc:  # noqa: BLE001 — luồng nền: ghi lỗi chứ không được chết im lặng
        logger.exception('Content AI run %s lỗi', run_id)
        run.status, run.error = 'failed', f'Lỗi không mong đợi: {exc.__class__.__name__}'
    run.finished_at = timezone.now()
    run.save(update_fields=['output', 'status', 'error', 'finished_at', 'article'])
    close_old_connections()


# --------------------------------------------------------------------------
# Ngữ cảnh đưa cho model
# --------------------------------------------------------------------------

def _style_sample():
    """Một bài đã xuất bản, rút gọn, làm mẫu giọng văn và cấu trúc khối."""
    import json

    from .article_pages import articles

    published = articles()
    if not published:
        return ''
    sample = max(published, key=lambda a: a['word_count'])
    blocks = sample['blocks'][:12]
    return json.dumps({'title': sample['title'], 'lead': sample['lead'], 'blocks': blocks}, ensure_ascii=False)[:6000]


def _industry_slugs():
    from .industry_pages import landing_pages

    return {page['url_slug']: page['label'] for page in landing_pages()}


def find_claims(texts):
    """Những đoạn cần người duyệt kiểm: [{text, reason}] — tối đa 20."""
    found, seen = [], set()
    for text in texts:
        for pattern, reason in CLAIM_PATTERNS:
            for match in pattern.finditer(str(text or '')):
                start = max(0, match.start() - 40)
                snippet = str(text)[start:match.end() + 40].strip()
                if snippet not in seen:
                    seen.add(snippet)
                    found.append({'text': snippet, 'reason': reason})
    return found[:20]


def article_texts(data):
    texts = [data.get('title'), data.get('description'), data.get('lead')]
    for block in data.get('blocks') or []:
        texts += [block.get('text'), block.get('note'), block.get('caption')]
        for item in block.get('items') or []:
            texts += [item] if isinstance(item, str) else [item.get('q'), item.get('a')]
    return [t for t in texts if t]


# --------------------------------------------------------------------------
# Các việc
# --------------------------------------------------------------------------

BLOCK_SPEC = """
"blocks" là mảng các khối, mỗi khối một trong các dạng:
{"type":"h2","text":"..."} | {"type":"h3","text":"..."} | {"type":"p","text":"..."} |
{"type":"list","items":["...","..."]} | {"type":"steps","items":["...","..."]} |
{"type":"callout","text":"..."} |
{"type":"template","shortcut":"tu-khoa-khong-dau","title":"Tên mẫu","text":"Câu mẫu, có thể dùng {ten_khach}","note":"Vì sao câu này hiệu quả"} |
{"type":"faq","items":[{"q":"...","a":"..."}]}
""".strip()


def job_article(run):
    """Bài SEO đầy đủ -> tạo Article nháp. params: topic, keyword, audience, notes."""
    from .article_admin_views import clean_blocks
    from .article_pages import vi_slug
    from .models import Article, ContentTopic

    p = run.params
    industries = _industry_slugs()
    system = (
        'Bạn là biên tập viên nội dung SEO tiếng Việt cho ARARBOT. Trả về DUY NHẤT một JSON object.\n\n'
        f'{PRODUCT_FACTS}\n\n{HOUSE_RULES}'
    )
    user = f"""Viết một bài hướng dẫn chuẩn SEO.
Chủ đề: {p.get('topic')}
Từ khoá chính: {p.get('keyword') or '(tự chọn cụm người Việt hay gõ tìm)'}
Người đọc: {p.get('audience') or 'chủ doanh nghiệp nhỏ bán hàng/dịch vụ qua Facebook, Zalo'}
Ghi chú thêm: {p.get('notes') or '(không)'}

Yêu cầu:
- title 40–62 ký tự, chứa nguyên cụm từ khoá chính.
- description 130–155 ký tự, chứa từ khoá, nói rõ bài giúp được gì.
- lead 2–3 câu, câu đầu chứa từ khoá.
- 1300–1800 chữ; ít nhất 5 khối h2 đặt theo câu hỏi người đọc thật sự có; có list/steps; 1–3 khối template mẫu tin nhắn nếu hợp chủ đề; 1 callout; kết bằng 1 khối faq 4–5 câu.
- related_industries: 1–4 slug trong danh sách: {', '.join(industries)}.
{BLOCK_SPEC}

Định dạng trả về:
{{"title":"...","keyword":"...","description":"...","lead":"...","related_industries":["..."],"blocks":[...]}}

Mẫu giọng văn và cấu trúc (bài đã đăng, chỉ tham khảo, KHÔNG chép):
{_style_sample()}"""
    data = _call(run, system, user, max_tokens=16000)

    title = str(data.get('title') or p.get('topic') or '').strip()[:200]
    if not title:
        raise ContentAIError('AI không trả về tiêu đề.')
    base = vi_slug(title)[:100] or 'bai-viet'
    slug, n = base, 2
    while Article.objects.filter(slug=slug).exists():
        slug, n = f'{base}-{n}', n + 1

    article = Article.objects.create(
        slug=slug,
        title=title,
        keyword=str(data.get('keyword') or p.get('keyword') or '').strip()[:120],
        description=str(data.get('description') or '').strip()[:300],
        lead=str(data.get('lead') or '').strip(),
        related_industries=[s for s in (data.get('related_industries') or []) if s in industries],
        blocks=clean_blocks(data.get('blocks') or []),
        status='draft',
        ai_generated=True,
        created_by=run.created_by,
        updated_by=run.created_by,
    )
    run.article = article
    if p.get('topic_id'):
        ContentTopic.objects.filter(pk=p['topic_id']).update(status='drafted', article=article)
    return {'article_id': article.pk, 'title': article.title}


def job_topics(run):
    """Gợi ý chủ đề mới cho hàng chờ. params: count, audience."""
    from .article_pages import articles
    from .industry_pages import landing_pages
    from .models import ContentTopic

    count = max(1, min(int(run.params.get('count') or 5), 10))
    existing = [a['title'] for a in articles()] + list(
        ContentTopic.objects.exclude(status='skipped').values_list('title', flat=True)
    )
    intents = []
    for page in landing_pages():
        asked = '; '.join(
            f"{i['name']} (vd: “{i['examples'][0]}”)" if i['examples'] else i['name']
            for i in page['intents'][:8]
        )
        intents.append(f"- {page['label']}: {asked}")
    system = f'Bạn là chiến lược gia nội dung SEO tiếng Việt cho ARARBOT. Trả về DUY NHẤT JSON.\n\n{PRODUCT_FACTS}'
    user = f"""Đề xuất {count} chủ đề bài hướng dẫn mới, mỗi chủ đề nhắm một cụm từ khoá người Việt thật sự gõ trên Google.
Nhóm khách ưu tiên: {run.params.get('audience') or 'chủ shop online, trung tâm phục hồi chức năng / vật lý trị liệu, người buôn bán sỉ'}.
Gợi ý từ câu khách hay hỏi theo ngành (bộ tình huống chatbot):
{chr(10).join(intents)}
KHÔNG trùng ý với các bài/chủ đề đã có:
{chr(10).join('- ' + t for t in existing)}

Trả về: {{"topics":[{{"title":"tiêu đề dự kiến","keyword":"từ khoá chính","audience":"nhóm khách","notes":"vì sao người đọc cần, ý chính"}}]}}"""
    data = _call(run, system, user, max_tokens=4000)
    created = []
    for item in (data.get('topics') or [])[:count]:
        if not isinstance(item, dict) or not str(item.get('title') or '').strip():
            continue
        topic = ContentTopic.objects.create(
            title=str(item['title']).strip()[:200],
            keyword=str(item.get('keyword') or '').strip()[:120],
            audience=str(item.get('audience') or '').strip()[:120],
            notes=str(item.get('notes') or '').strip()[:1000],
            source='ai',
            created_by=run.created_by,
        )
        created.append(topic.pk)
    if not created:
        raise ContentAIError('AI không đề xuất được chủ đề nào.')
    return {'topic_ids': created}


def _article_brief(article):
    """Rút gọn một bài (dict) để làm đầu vào cho bài Fanpage / quảng cáo / FAQ."""
    import json

    return json.dumps({
        'title': article.get('title'), 'keyword': article.get('keyword'),
        'description': article.get('description'), 'lead': article.get('lead'),
        'blocks': (article.get('blocks') or [])[:20],
    }, ensure_ascii=False)[:9000]


def _load_article(run):
    from .article_pages import from_model
    from .models import Article

    obj = Article.objects.filter(pk=run.params.get('article_id')).first()
    if not obj:
        raise ContentAIError('Không tìm thấy bài.')
    run.article = obj
    return obj, from_model(obj)


def job_descriptions(run):
    _, article = _load_article(run)
    system = f'Bạn viết meta description tiếng Việt. Trả về DUY NHẤT JSON.\n\n{HOUSE_RULES}'
    user = f"""Viết 3 meta description khác nhau cho bài dưới đây. Mỗi cái 130–155 ký tự, chứa nguyên cụm từ khoá "{article.get('keyword')}", nói rõ lợi ích, không dấu ngoặc kép.
Trả về: {{"options":["...","...","..."]}}
Bài: {_article_brief(article)}"""
    data = _call(run, system, user, max_tokens=1500)
    options = [str(o).strip()[:300] for o in (data.get('options') or []) if str(o).strip()][:3]
    if not options:
        raise ContentAIError('AI không trả về mô tả nào.')
    return {'options': [{'text': o, 'length': len(o)} for o in options]}


def job_faq(run):
    _, article = _load_article(run)
    system = f'Bạn viết phần Hỏi đáp (FAQ) tiếng Việt cho bài SEO. Trả về DUY NHẤT JSON.\n\n{PRODUCT_FACTS}\n\n{HOUSE_RULES}'
    user = f"""Viết 5 câu hỏi người đọc thật sự hay hỏi về chủ đề bài này (mỗi câu một ý, không trùng nội dung bài đã có FAQ), trả lời 2–4 câu mỗi câu.
Trả về: {{"items":[{{"q":"...","a":"..."}}]}}
Bài: {_article_brief(article)}"""
    data = _call(run, system, user, max_tokens=4000)
    items = [
        {'q': str(i.get('q')).strip()[:300], 'a': str(i.get('a')).strip()[:2000]}
        for i in (data.get('items') or []) if isinstance(i, dict) and i.get('q') and i.get('a')
    ][:6]
    if not items:
        raise ContentAIError('AI không trả về câu hỏi nào.')
    return {'items': items, 'claims': find_claims([x['a'] for x in items])}


def job_ads(run):
    _, article = _load_article(run)
    audience = run.params.get('audience') or 'chủ doanh nghiệp nhỏ bán hàng qua Facebook, Zalo'
    system = (
        'Bạn viết nội dung quảng cáo Facebook tiếng Việt, tuân thủ chính sách quảng cáo Meta. Trả về DUY NHẤT JSON.\n\n'
        f'{PRODUCT_FACTS}\n\n{HOUSE_RULES}\n'
        '- Quảng cáo KHÔNG được khẳng định hay ngụ ý đặc điểm cá nhân của người xem (bệnh, tài chính, tuổi…): '
        'không viết "Bạn đang bị đau…", "Bạn đang nợ…". Nói về vấn đề của doanh nghiệp/công việc, không về người xem.'
    )
    user = f"""Viết 3 mẫu quảng cáo dẫn về bài viết dưới đây, nhắm nhóm: {audience}.
Mỗi mẫu một góc mở đầu khác nhau (nỗi đau / mẹo nhanh / câu hỏi), cùng một lời mời đọc bài.
primary_text 60–120 chữ, dòng đầu là câu mở đầu gây chú ý; headline ≤ 40 ký tự; description ≤ 30 ký tự.
Trả về: {{"ads":[{{"angle":"...","primary_text":"...","headline":"...","description":"..."}}]}}
Bài: {_article_brief(article)}"""
    data = _call(run, system, user, max_tokens=4000)
    ads = [
        {k: str(a.get(k) or '').strip()[:1200] for k in ('angle', 'primary_text', 'headline', 'description')}
        for a in (data.get('ads') or []) if isinstance(a, dict) and a.get('primary_text')
    ][:3]
    if not ads:
        raise ContentAIError('AI không trả về mẫu quảng cáo nào.')
    for ad in ads:
        ad['claims'] = find_claims([ad['primary_text'], ad['headline']])
    return {'ads': ads, 'audience': audience}


def job_fanpage(run):
    """3 bài Fanpage từ một bài đã xuất bản -> nháp trong /fanpage/ (vẫn chờ admin duyệt)."""
    from . import fanpage
    from .models import FanpagePost

    obj, article = _load_article(run)
    if obj.status != 'published':
        raise ContentAIError('Chỉ viết bài Fanpage từ bài đã xuất bản (link phải mở được).')
    system = f'Bạn viết bài đăng Fanpage Facebook tiếng Việt. Trả về DUY NHẤT JSON.\n\n{PRODUCT_FACTS}\n\n{HOUSE_RULES}'
    user = f"""Viết 3 bài đăng Fanpage khác nhau dẫn về bài viết dưới đây. Mỗi bài:
- Dòng đầu IN HOA, là một nỗi đau hoặc tình huống cụ thể (không giới thiệu sản phẩm ở dòng đầu).
- 60–140 chữ, mỗi bài chỉ một ý lấy từ bài viết (3 bài 3 ý khác nhau), câu ngắn, xuống dòng nhiều.
- Kết bằng lời mời đọc bài đầy đủ ở link bên dưới; 2–3 hashtag cuối, có #ARARBOT.
Trả về: {{"posts":["...","...","..."]}}
Bài: {_article_brief(article)}"""
    data = _call(run, system, user, max_tokens=5000)
    posts = [str(p).strip()[:4000] for p in (data.get('posts') or []) if str(p).strip()][:3]
    if not posts:
        raise ContentAIError('AI không trả về bài đăng nào.')
    stamp = timezone.now().strftime('%Y%m%d%H%M%S')
    ids = []
    for index, message in enumerate(posts):
        post = FanpagePost.objects.create(
            kind='article', source_key=f'ai:{obj.slug}:{stamp}:{index}', message=message,
            link=fanpage.article_link(obj.slug), ai_generated=True, created_by=run.created_by,
        )
        ids.append(post.pk)
    return {'post_ids': ids, 'claims': find_claims(posts)}


def job_fanpage_idea(run):
    """3 phiên bản một bài Fanpage từ ý tưởng tự do (tab Viết bài). Chỉ trả gợi ý, không tạo gì."""
    p = run.params
    system = f'Bạn viết bài đăng Fanpage Facebook tiếng Việt cho ARARBOT. Trả về DUY NHẤT JSON.\n\n{PRODUCT_FACTS}\n\n{HOUSE_RULES}'
    link_note = (
        f'Bài có kèm link: {p.get("link")} — kết bằng lời mời bấm link bên dưới (không dán lại link trong chữ).'
        if p.get('link') else 'Bài không kèm link — kết bằng một câu hỏi mời bình luận hoặc lời mời nhắn tin cho trang.'
    )
    user = f"""Viết 3 phiên bản khác nhau cho MỘT bài đăng Fanpage.
Ý tưởng: {p.get('idea')}
Người đọc: {p.get('audience') or 'chủ doanh nghiệp nhỏ bán hàng/dịch vụ qua Facebook, Zalo'}
{link_note}
Mỗi phiên bản một kiểu mở đầu: (1) nỗi đau cụ thể, (2) mẹo nhanh dùng ngay, (3) câu hỏi gợi tò mò.
Dòng đầu IN HOA; 60–150 chữ; câu ngắn, xuống dòng nhiều; 2–3 hashtag cuối, có #ARARBOT.
Trả về: {{"posts":[{{"angle":"nỗi đau|mẹo nhanh|câu hỏi","text":"..."}}]}}"""
    data = _call(run, system, user, max_tokens=5000)
    posts = [
        {'angle': str(i.get('angle') or '').strip()[:40], 'text': str(i.get('text') or '').strip()[:4000]}
        for i in (data.get('posts') or []) if isinstance(i, dict) and str(i.get('text') or '').strip()
    ][:3]
    if not posts:
        raise ContentAIError('AI không trả về bài nào.')
    for post in posts:
        post['claims'] = find_claims([post['text']])
    return {'posts': posts}


JOBS = {
    'article': job_article,
    'topics': job_topics,
    'descriptions': job_descriptions,
    'faq': job_faq,
    'ads': job_ads,
    'fanpage': job_fanpage,
    'fanpage_idea': job_fanpage_idea,
}
