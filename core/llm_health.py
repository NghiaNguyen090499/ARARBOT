"""
Tình trạng của lớp gọi LLM, để lỗi không còn im lặng.

Sự cố 30/09–02/10/2026: tài khoản OpenRouter hết tiền, mọi lượt đọc hồ sơ nhận
402 và lặng lẽ rơi về bảng từ khoá. Hai ngày rưỡi không ai biết — trang vẫn
chạy, chỉ có dữ liệu mới là kém đi — cho tới khi tình cờ thấy trong log.

Mỗi lượt gọi ghi kết quả vào cache (Redis trên production, dùng chung giữa web
và worker Celery):

* gọi lỗi lần đầu → ghi thời điểm bắt đầu sự cố + log ERROR một lần;
* gọi thành công sau sự cố → đóng sự cố, giữ lại khung thời gian
  (``last_outage``) để ``backfill_customer_profiles --since-outage`` biết phải
  đọc lại những hội thoại nào.

``context_processors`` đọc trạng thái này để hiện dải cảnh báo trên mọi trang.
"""
import logging

from django.core.cache import cache
from django.utils import timezone
from django.utils.dateparse import parse_datetime

logger = logging.getLogger(__name__)

CACHE_KEY = 'llm_health:v1'
# Đủ lâu để một sự cố cuối tuần vẫn còn khi có người vào xem thứ Hai.
CACHE_TIMEOUT = 30 * 24 * 3600

REASONS = {
    402: 'tài khoản nhà cung cấp AI (OpenRouter) hết tiền hoặc chạm hạn mức',
    401: 'khoá API của nhà cung cấp AI không hợp lệ',
    403: 'khoá API bị từ chối quyền',
    429: 'nhà cung cấp AI đang giới hạn tốc độ gọi',
}


def reason_for(status):
    if status in REASONS:
        return REASONS[status]
    if status and status >= 500:
        return 'nhà cung cấp AI đang gặp sự cố'
    if status is None:
        return 'không kết nối được tới nhà cung cấp AI'
    return f'nhà cung cấp AI trả lỗi {status}'


def _read():
    try:
        return cache.get(CACHE_KEY) or {}
    except Exception:
        return {}


def _write(state):
    try:
        cache.set(CACHE_KEY, state, CACHE_TIMEOUT)
    except Exception:
        logger.warning('Không ghi được trạng thái LLM vào cache', exc_info=True)


def record_failure(status, detail=''):
    state = _read()
    now = timezone.now().isoformat()
    if state.get('ok', True):
        # Chuyển từ tốt sang lỗi: đây là dòng log người trực cần thấy.
        logger.error(
            'LLM bắt đầu lỗi (%s): %s — hồ sơ khách mới chỉ được đọc bằng từ khoá cho tới khi khắc phục.',
            status, reason_for(status),
        )
        state['since'] = now
        state['failures'] = 0
    state.update({
        'ok': False,
        'status': status,
        'detail': (detail or '')[:200],
        'last_failure_at': now,
        'failures': int(state.get('failures', 0)) + 1,
    })
    _write(state)


def record_success():
    state = _read()
    if state.get('ok', True) and state:
        return  # đã tốt, khỏi ghi lại mỗi lượt gọi
    now = timezone.now().isoformat()
    new_state = {'ok': True, 'checked_at': now}
    if state.get('since'):
        new_state['last_outage'] = {
            'start': state['since'],
            'end': now,
            'status': state.get('status'),
            'failures': state.get('failures', 0),
        }
        logger.warning(
            'LLM hoạt động lại sau sự cố từ %s (%s lượt lỗi). Chạy '
            '"manage.py backfill_customer_profiles --since-outage --refresh" để đọc lại các hội thoại bị lỡ.',
            state['since'], state.get('failures', 0),
        )
    elif state.get('last_outage'):
        new_state['last_outage'] = state['last_outage']
    _write(new_state)


def status():
    """
    Trạng thái cho giao diện. ``degraded`` = lượt gọi gần nhất bị lỗi.
    ``recovered_outage`` = sự cố đã qua nhưng chưa ai đọc lại hội thoại bị lỡ.
    """
    state = _read()
    since = parse_datetime(state['since']) if state.get('since') else None
    outage = state.get('last_outage') or {}
    return {
        'degraded': state.get('ok') is False,
        'since': since,
        'status': state.get('status'),
        'reason': reason_for(state.get('status')) if state.get('ok') is False else '',
        'failures': state.get('failures', 0),
        'recovered_outage': (
            {
                'start': parse_datetime(outage['start']),
                'end': parse_datetime(outage['end']),
                'reason': reason_for(outage.get('status')),
            }
            if outage and not outage.get('backfilled') else None
        ),
    }


def last_outage_start():
    """Đầu khung sự cố gần nhất (đang diễn ra hoặc vừa qua), hoặc None."""
    state = _read()
    raw = state.get('since') if state.get('ok') is False else (state.get('last_outage') or {}).get('start')
    return parse_datetime(raw) if raw else None


def mark_outage_backfilled():
    state = _read()
    if state.get('last_outage'):
        state['last_outage']['backfilled'] = True
        _write(state)
