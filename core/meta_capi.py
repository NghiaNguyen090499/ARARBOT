"""
Gửi sự kiện chuyển đổi lên Meta Conversions API (CAPI) cho quảng cáo Facebook.

Vì sao cần cả CAPI lẫn Pixel: Pixel chạy trong trình duyệt nên bị trình chặn quảng
cáo, Safari ITP và người tắt cookie bỏ mất một phần đáng kể. Cùng một lead được
gửi từ cả hai phía với chung ``event_id``; Meta gộp lại thành một, nên không đếm
trùng mà cũng không sót.

Nguyên tắc:

* Chỉ chạy khi có cả ``META_PIXEL_ID`` lẫn ``META_CAPI_ACCESS_TOKEN``.
* Không bao giờ làm hỏng form: gửi trong luồng nền, có timeout, mọi lỗi chỉ ghi log.
* Dữ liệu cá nhân (SĐT, email) được chuẩn hoá rồi băm SHA-256 trước khi rời máy
  chủ, đúng yêu cầu của Meta. IP và user agent gửi nguyên vì Meta cần để khớp
  người dùng, và đó cũng là thứ trình duyệt đã gửi cho Facebook khi Pixel chạy.
"""
import hashlib
import logging
import threading
import time

import requests
from django.conf import settings

logger = logging.getLogger(__name__)

TIMEOUT_SECONDS = 5


def is_enabled():
    return bool(getattr(settings, 'META_PIXEL_ID', '') and getattr(settings, 'META_CAPI_ACCESS_TOKEN', ''))


def lead_event_id(lead):
    """event_id dùng chung cho Pixel (trình duyệt) và CAPI (server) để Meta khử trùng."""
    return f'lead-{lead.id}'


def _sha256(value):
    value = str(value or '').strip().lower()
    return hashlib.sha256(value.encode('utf-8')).hexdigest() if value else ''


def phone_to_e164_digits(phone):
    """'0912345678' -> '84912345678'. Meta muốn mã quốc gia, không dấu +, không số 0 đầu."""
    digits = ''.join(ch for ch in str(phone or '') if ch.isdigit())
    if digits.startswith('84'):
        return digits
    if digits.startswith('0'):
        return '84' + digits[1:]
    return digits


def build_lead_event(lead, *, client_ip='', user_agent='', fbp='', fbc='', source_url=''):
    """Dựng một sự kiện Lead theo định dạng của Conversions API."""
    user_data = {
        'ph': [_sha256(phone_to_e164_digits(lead.phone))],
        'external_id': [_sha256(str(lead.id))],
    }
    if lead.email:
        user_data['em'] = [_sha256(lead.email)]
    if client_ip:
        user_data['client_ip_address'] = client_ip
    if user_agent:
        user_data['client_user_agent'] = user_agent
    if fbp:
        user_data['fbp'] = fbp
    if fbc:
        user_data['fbc'] = fbc

    custom_data = {}
    if lead.industry:
        custom_data['content_category'] = lead.industry
    if lead.utm_campaign:
        custom_data['utm_campaign'] = lead.utm_campaign

    event = {
        'event_name': 'Lead',
        'event_time': int(time.time()),
        'event_id': lead_event_id(lead),
        'action_source': 'website',
        'user_data': user_data,
    }
    if source_url:
        event['event_source_url'] = source_url
    if custom_data:
        event['custom_data'] = custom_data
    return event


def send_events(events):
    """POST lên /{pixel_id}/events. Trả về True nếu Meta nhận, False nếu không gửi được."""
    pixel_id = settings.META_PIXEL_ID
    version = getattr(settings, 'META_GRAPH_API_VERSION', 'v25.0')
    payload = {
        'data': events,
        'access_token': settings.META_CAPI_ACCESS_TOKEN,
    }
    test_code = getattr(settings, 'META_CAPI_TEST_EVENT_CODE', '')
    if test_code:
        payload['test_event_code'] = test_code

    try:
        response = requests.post(
            f'https://graph.facebook.com/{version}/{pixel_id}/events',
            json=payload,
            timeout=TIMEOUT_SECONDS,
        )
    except requests.RequestException as exc:
        logger.warning('Meta CAPI không gửi được: %s', exc.__class__.__name__)
        return False

    if response.status_code != 200:
        # Không log nguyên body request (có token); body phản hồi của Meta thì không chứa token.
        logger.warning('Meta CAPI trả về %s: %s', response.status_code, response.text[:300])
        return False
    return True


def send_lead_async(lead, request):
    """Gửi sự kiện Lead trong luồng nền. Không cấu hình thì không làm gì."""
    if not is_enabled():
        return

    from .lead_capture import _client_ip

    event = build_lead_event(
        lead,
        client_ip=_client_ip(request),
        user_agent=request.META.get('HTTP_USER_AGENT', '')[:400],
        fbp=request.COOKIES.get('_fbp', '')[:200],
        fbc=request.COOKIES.get('_fbc', '')[:200],
        source_url=request.build_absolute_uri(lead.landing_path or '/'),
    )

    def _run():
        if send_events([event]):
            logger.info('Meta CAPI đã nhận Lead event_id=%s', event['event_id'])

    threading.Thread(target=_run, name='meta-capi-lead', daemon=True).start()
