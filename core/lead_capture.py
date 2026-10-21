"""
Nhận yêu cầu tư vấn từ trang public.

Trước đây trang giải pháp chỉ có một anchor ``#contact``, một link ``mailto:`` và
một nút trỏ ra domain khác — nghĩa là mọi lượt truy cập từ tìm kiếm đều rơi ra
ngoài mà không để lại gì. Endpoint này là chỗ nhận, và nó lưu luôn nguồn (UTM +
trang đích) để sau này trả lời được câu "kênh nào ra khách".

Form là public nên phải tự phòng lạm dụng: honeypot, giới hạn theo IP, và
chuẩn hoá + kiểm tra số điện thoại Việt Nam trước khi lưu.
"""
import hashlib
import json
import logging
import re

from django.conf import settings
from django.core.cache import cache
from django.core.validators import validate_email
from django.core.exceptions import ValidationError
from django.http import JsonResponse
from django.shortcuts import redirect
from django.views.decorators.http import require_POST

from . import meta_capi
from .models import MarketingLead

logger = logging.getLogger(__name__)

# Đầu số di động Việt Nam sau khi chuẩn hoá về dạng 0xxxxxxxxx (10 số),
# cộng đầu số cố định 11 số theo vùng.
PHONE_CLEAN_RE = re.compile(r'[\s.\-()]+')
PHONE_RE = re.compile(r'^0(?:3[2-9]|5[25689]|7[06-9]|8[1-9]|9[0-9])\d{7}$|^0(?:2\d{9})$')

MAX_PER_IP_PER_HOUR = 5
RATE_WINDOW_SECONDS = 3600

FIELD_LIMITS = {
    'name': 120,
    'business_name': 160,
    'industry': 80,
    'note': 2000,
    'referrer': 500,
    'landing_path': 255,
    'user_agent': 400,
}
UTM_FIELDS = ('utm_source', 'utm_medium', 'utm_campaign', 'utm_term', 'utm_content')
UTM_LIMIT = 160


def normalize_phone(raw):
    """Đưa số về dạng 0xxxxxxxxx; trả về '' nếu không phải số Việt Nam hợp lệ."""
    value = PHONE_CLEAN_RE.sub('', str(raw or ''))
    if value.startswith('+84'):
        value = '0' + value[3:]
    elif value.startswith('84') and len(value) >= 11:
        value = '0' + value[2:]
    if not value.isdigit():
        return ''
    return value if PHONE_RE.match(value) else ''


def _client_ip(request):
    forwarded = request.META.get('HTTP_X_FORWARDED_FOR', '')
    if forwarded:
        return forwarded.split(',')[0].strip()
    return request.META.get('REMOTE_ADDR', '') or ''


def _hash_ip(ip):
    if not ip:
        return ''
    salted = f'{settings.SECRET_KEY}:{ip}'.encode('utf-8')
    return hashlib.sha256(salted).hexdigest()


def _payload(request):
    """Đọc dữ liệu từ JSON (fetch) hoặc form-encoded (không có JS)."""
    if request.content_type and 'application/json' in request.content_type:
        try:
            data = json.loads(request.body or '{}')
        except json.JSONDecodeError:
            return None, True
        return (data if isinstance(data, dict) else {}), True
    return request.POST, False


def _clean(value, limit):
    return str(value or '').strip()[:limit]


def _clean_path(value):
    """Chỉ nhận đường dẫn nội bộ. Trường này do client gửi nên không được tin:
    lưu URL tuyệt đối của người khác vào DB rồi có ngày ai đó render nó ra link."""
    path = _clean(value, FIELD_LIMITS['landing_path'])
    return path if path.startswith('/') and not path.startswith('//') else ''


def _known_industry_slugs():
    from core.industry_pages import landing_pages

    return {page['url_slug'] for page in landing_pages()}


def _respond(wants_json, request, ok, message, status=200, event_id=''):
    if wants_json:
        body = {'ok': ok, 'error': None if ok else message, 'message': message}
        if event_id:
            # Trình duyệt dùng lại id này cho fbq('track', 'Lead') để Meta khử trùng với CAPI.
            body['event_id'] = event_id
        return JsonResponse(body, status=status)
    # Không có JS: quay lại đúng trang vừa gửi kèm cờ để template hiện thông báo.
    target = _clean_path(request.POST.get('landing_path')) or '/'
    return redirect(f"{target}?lead={'ok' if ok else 'error'}#contact")


@require_POST
def submit_lead(request):
    """POST /lien-he/ — nhận yêu cầu tư vấn từ trang public."""
    data, wants_json = _payload(request)
    if data is None:
        return _respond(True, request, False, 'Dữ liệu không hợp lệ.', status=400)

    # Honeypot: trường ẩn mà người thật không bao giờ điền. Trả về "thành công"
    # để bot không biết mình bị chặn, nhưng không lưu gì.
    if _clean(data.get('website'), 200):
        logger.info('Lead honeypot triggered path=%s', _clean(data.get('landing_path'), 255))
        return _respond(wants_json, request, True, 'Đã nhận yêu cầu của bạn.')

    ip = _client_ip(request)
    ip_hash = _hash_ip(ip)
    used = 0
    if ip_hash:
        used = cache.get(f'lead_rate:{ip_hash}', 0)
        if used >= MAX_PER_IP_PER_HOUR:
            return _respond(
                wants_json, request, False,
                'Bạn đã gửi nhiều yêu cầu trong thời gian ngắn. Vui lòng gọi trực tiếp hoặc thử lại sau.',
                status=429,
            )

    name = _clean(data.get('name'), FIELD_LIMITS['name'])
    phone = normalize_phone(data.get('phone'))
    email = _clean(data.get('email'), 254)
    industry = _clean(data.get('industry'), FIELD_LIMITS['industry'])
    volume = _clean(data.get('volume'), 20) or 'unknown'

    if len(name) < 2:
        return _respond(wants_json, request, False, 'Vui lòng nhập tên của bạn.', status=400)
    if not phone:
        return _respond(
            wants_json, request, False,
            'Số điện thoại chưa đúng. Nhập dạng 0912345678 giúp em nhé.',
            status=400,
        )
    if email:
        try:
            validate_email(email)
        except ValidationError:
            return _respond(wants_json, request, False, 'Email chưa đúng định dạng.', status=400)

    valid_volumes = {choice for choice, _ in MarketingLead.VOLUME_CHOICES}
    if volume not in valid_volumes:
        volume = 'unknown'
    if industry and industry not in _known_industry_slugs():
        industry = ''

    lead = MarketingLead(
        name=name,
        phone=phone,
        email=email,
        business_name=_clean(data.get('business_name'), FIELD_LIMITS['business_name']),
        industry=industry,
        volume=volume,
        note=_clean(data.get('note'), FIELD_LIMITS['note']),
        landing_path=_clean_path(data.get('landing_path')),
        referrer=_clean(data.get('referrer') or request.META.get('HTTP_REFERER'), FIELD_LIMITS['referrer']),
        user_agent=_clean(request.META.get('HTTP_USER_AGENT'), FIELD_LIMITS['user_agent']),
        ip_hash=ip_hash,
    )
    for field in UTM_FIELDS:
        setattr(lead, field, _clean(data.get(field), UTM_LIMIT))
    lead.save()

    if ip_hash:
        # Đặt lại TTL mỗi lần ghi: cửa sổ một giờ tính từ lượt gửi gần nhất.
        cache.set(f'lead_rate:{ip_hash}', used + 1, RATE_WINDOW_SECONDS)

    logger.info(
        'Marketing lead mới id=%s industry=%s utm_source=%s path=%s',
        lead.id, lead.industry or '-', lead.utm_source or '-', lead.landing_path or '-',
    )
    _notify(lead)
    meta_capi.send_lead_async(lead, request)

    return _respond(
        wants_json, request, True,
        'Đã nhận yêu cầu. Bên em sẽ gọi lại trong giờ làm việc.',
        event_id=meta_capi.lead_event_id(lead),
    )


def notify_configured():
    return bool(
        [a for a in getattr(settings, 'LEAD_NOTIFY_EMAILS', []) if a]
        and getattr(settings, 'EMAIL_HOST_USER', '')
    )


def _lead_email_body(lead):
    host = (getattr(settings, 'SEO_CANONICAL_HOST', '') or '').rstrip('/')
    return (
        f'Tên: {lead.name}\n'
        f'SĐT: {lead.phone}\n'
        f'Email: {lead.email or "-"}\n'
        f'Doanh nghiệp: {lead.business_name or "-"}\n'
        f'Lĩnh vực: {lead.industry or "-"}\n'
        f'Lượng tin: {lead.get_volume_display()}\n'
        f'Ghi chú: {lead.note or "-"}\n\n'
        f'Trang gửi: {lead.landing_path or "-"}\n'
        f'UTM source/medium/campaign/content: '
        f'{lead.utm_source or "-"} / {lead.utm_medium or "-"} / {lead.utm_campaign or "-"} / {lead.utm_content or "-"}\n\n'
        f'Xử lý (đánh dấu đã liên hệ): {host}/marketing/\n'
    )


def send_lead_email(subject, body):
    """Gửi email cho danh sách LEAD_NOTIFY_EMAILS. Trả True nếu gửi được."""
    if not notify_configured():
        logger.warning('Có lead nhưng chưa cấu hình email báo lead (LEAD_NOTIFY_EMAILS / EMAIL_HOST_USER)')
        return False
    from django.core.mail import send_mail

    try:
        send_mail(
            subject=subject,
            message=body,
            from_email=getattr(settings, 'DEFAULT_FROM_EMAIL', '') or None,
            recipient_list=[a for a in settings.LEAD_NOTIFY_EMAILS if a],
            fail_silently=False,
        )
        return True
    except Exception:
        logger.exception('Không gửi được email báo lead: %s', subject)
        return False


def _notify(lead):
    """Báo sale ngay khi có lead. Gửi ở luồng nền: SMTP chậm không được làm form chờ.

    Trước đây hàm này im lặng bỏ qua khi thiếu cấu hình — đó là lý do một lead từ
    04/09 nằm "Mới" suốt 6 tuần. Giờ thiếu cấu hình thì ghi cảnh báo vào log, và
    console vẫn hiện badge lead mới cho người có vai trò marketing.
    """
    import threading

    subject = f'[Lead website] {lead.name} · {lead.phone}'
    body = _lead_email_body(lead)
    threading.Thread(target=send_lead_email, args=(subject, body), name='lead-email', daemon=True).start()


CONTACT_CHANNELS = {'zalo', 'messenger', 'form', 'phone'}
CONTACT_MAX_PER_IP_PER_HOUR = 30


def record_contact_click(request):
    """POST /lien-he/bam/ — ghi một lượt bấm nút liên hệ (gửi bằng sendBeacon từ trình duyệt).

    Không cần CSRF: không đổi gì của người dùng, chỉ thêm một dòng đếm; và được
    chặn theo IP + kiểm tra chặt mọi trường nên không thành kênh spam.
    """
    from django.http import HttpResponse

    from .models import ContactClick

    data, _ = _payload(request)
    data = data or {}
    channel = _clean(data.get('channel'), 20)
    if request.method != 'POST' or channel not in CONTACT_CHANNELS:
        return HttpResponse(status=400)

    ip_hash = _hash_ip(_client_ip(request))
    key = f'contact_click:{ip_hash}'
    used = cache.get(key, 0) if ip_hash else 0
    if used >= CONTACT_MAX_PER_IP_PER_HOUR:
        return HttpResponse(status=204)
    if ip_hash:
        cache.set(key, used + 1, RATE_WINDOW_SECONDS)

    ContactClick.objects.create(
        channel=channel,
        placement=_clean(data.get('placement'), 20),
        path=_clean_path(data.get('path')),
        utm_source=_clean(data.get('utm_source'), 120),
        utm_medium=_clean(data.get('utm_medium'), 120),
        utm_campaign=_clean(data.get('utm_campaign'), 160),
        utm_content=_clean(data.get('utm_content'), 160),
        referrer=_clean(data.get('referrer'), 300),
        ip_hash=ip_hash,
    )
    return HttpResponse(status=204)
