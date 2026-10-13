"""
Tình trạng của lớp gọi LLM, để lỗi không còn im lặng.

Sự cố 30/09–02/10/2026: tài khoản OpenRouter hết tiền, mọi lượt đọc hồ sơ nhận
402 và lặng lẽ rơi về bảng từ khoá. Hai ngày rưỡi không ai biết — trang vẫn
chạy, chỉ có dữ liệu mới là kém đi — cho tới khi tình cờ thấy trong log.

Mỗi lượt gọi ghi kết quả vào cache (Redis trên production, dùng chung giữa web
và worker Celery):

* gọi lỗi lần đầu → ghi thời điểm bắt đầu sự cố + log ERROR một lần;
* gọi thành công sau sự cố → đóng sự cố, giữ lại khung thời gian
  (``last_outage``) và xếp một tác vụ nền tự đọc lại đúng những hội thoại rơi
  vào khung đó (``backfill_customer_profiles --since-outage --refresh``).

``context_processors`` đọc trạng thái này để hiện dải cảnh báo trên mọi trang,
nhưng chỉ khi lỗi lặp lại ``ALERT_MIN_FAILURES`` lần: ngày 12/10/2026 một lượt
400 lẻ (OpenRouter chuyển nhầm sang Google AI Studio, bị chặn theo vùng) đã
dựng cả dải cảnh báo cho một sự cố kéo dài hai giây.
"""
import logging

from django.core.cache import cache
from django.utils import timezone
from django.utils.dateparse import parse_datetime

logger = logging.getLogger(__name__)

CACHE_KEY = 'llm_health:v1'
# Đủ lâu để một sự cố cuối tuần vẫn còn khi có người vào xem thứ Hai.
CACHE_TIMEOUT = 30 * 24 * 3600

# Số lượt lỗi liên tiếp trước khi giao diện báo. Lỗi lẻ vẫn được ghi khung
# thời gian và tự đọc lại, chỉ là không đáng làm phiền người trực.
ALERT_MIN_FAILURES = 3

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
            'LLM hoạt động lại sau sự cố từ %s (%s lượt lỗi). Tự đọc lại các hội thoại bị lỡ.',
            state['since'], state.get('failures', 0),
        )
    elif state.get('last_outage'):
        new_state['last_outage'] = state['last_outage']
    _write(new_state)
    if state.get('since'):
        _schedule_backfill()


def _schedule_backfill():
    try:
        from .tasks import backfill_outage_task
        backfill_outage_task.delay()
    except Exception:
        logger.error(
            'Không xếp được tác vụ đọc lại sau sự cố AI. Chạy tay: '
            'manage.py backfill_customer_profiles --since-outage --refresh',
            exc_info=True,
        )


def status():
    """
    Trạng thái cho giao diện. ``degraded`` = lượt gọi gần nhất bị lỗi.
    ``alert`` = lỗi đã lặp đủ ``ALERT_MIN_FAILURES`` lần, đáng hiện dải cảnh báo.
    ``recovered_outage`` = sự cố đã qua nhưng chưa đọc lại xong hội thoại bị lỡ.
    """
    state = _read()
    since = parse_datetime(state['since']) if state.get('since') else None
    outage = state.get('last_outage') or {}
    return {
        'degraded': state.get('ok') is False,
        'alert': state.get('ok') is False and int(state.get('failures', 0)) >= ALERT_MIN_FAILURES,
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


def last_outage_window():
    """
    ``(start, end)`` của sự cố gần nhất, hoặc ``None``. Sự cố còn đang diễn ra
    thì ``end`` là ``None``.
    """
    state = _read()
    if state.get('ok') is False:
        start, end = state.get('since'), None
    else:
        outage = state.get('last_outage') or {}
        start, end = outage.get('start'), outage.get('end')
    if not start:
        return None
    return parse_datetime(start), parse_datetime(end) if end else None


def last_outage_start():
    """Đầu khung sự cố gần nhất (đang diễn ra hoặc vừa qua), hoặc None."""
    window = last_outage_window()
    return window[0] if window else None


def mark_outage_backfilled():
    state = _read()
    if state.get('last_outage'):
        state['last_outage']['backfilled'] = True
        _write(state)
