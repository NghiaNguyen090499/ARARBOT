"""
Lịch chạy bot theo giờ.

Bot không bị tắt ngoài giờ — nó bị hạ xuống chế độ duyệt tin: AI vẫn đọc tin và
soạn sẵn câu trả lời, nhưng câu đó dừng ở ``/duyet-tin/`` chờ người trực bấm
gửi. Sáng hôm sau mở cửa, hội thoại tự quay lại chạy tự động.

Lịch nằm trong ``metadata['bot_schedule']`` và phân tầng đúng như công tắc bot
với chế độ duyệt tin: Facebook Page đè lên workspace, workspace đè lên "không
giới hạn giờ". Đặt lịch ở Page (kể cả lịch tắt) là quyết định có ý thức nên nó
thắng lịch mặc định của workspace.

Hình dạng dữ liệu sau khi chuẩn hoá::

    {
        "enabled": True,
        "timezone": "Asia/Ho_Chi_Minh",
        "windows": {
            "mon": [["08:00", "17:30"]],
            "tue": [["08:00", "12:00"], ["13:30", "17:30"]],
            ...
            "sun": [],
        },
    }

Khung giờ có ``end`` nhỏ hơn ``start`` là khung qua đêm (22:00 → 02:00), còn
``end`` bằng ``start`` nghĩa là chạy trọn 24 giờ của ngày đó.
"""
import logging
from datetime import datetime, time, timedelta

try:
    from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
except ImportError:  # pragma: no cover - Python < 3.9
    ZoneInfo = None
    ZoneInfoNotFoundError = Exception

from django.conf import settings
from django.utils import timezone

logger = logging.getLogger(__name__)

METADATA_KEY = 'bot_schedule'

DAY_KEYS = ('mon', 'tue', 'wed', 'thu', 'fri', 'sat', 'sun')

DAY_LABELS = {
    'mon': 'Thứ Hai',
    'tue': 'Thứ Ba',
    'wed': 'Thứ Tư',
    'thu': 'Thứ Năm',
    'fri': 'Thứ Sáu',
    'sat': 'Thứ Bảy',
    'sun': 'Chủ Nhật',
}

# Mỗi ngày nhiều hơn chừng này khung giờ thì gần như chắc chắn là dữ liệu hỏng
# chứ không phải lịch thật; chặn sớm để không phải quét vô hạn lúc tính giờ mở
# lại.
MAX_WINDOWS_PER_DAY = 8

MINUTES_PER_DAY = 24 * 60


def _tzinfo(name):
    """Múi giờ của lịch; hỏng thì lùi về múi giờ của hệ thống."""
    if name and ZoneInfo is not None:
        try:
            return ZoneInfo(str(name))
        except (ZoneInfoNotFoundError, ValueError, TypeError):
            logger.warning('Bot schedule timezone không hợp lệ: %r', name)
    return timezone.get_default_timezone()


def parse_clock(value):
    """Đọc ``"HH:MM"`` thành chuỗi đã chuẩn hoá, trả ``None`` nếu không hợp lệ."""
    if isinstance(value, time):
        return f'{value.hour:02d}:{value.minute:02d}'
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    parts = text.split(':')
    if len(parts) < 2:
        return None
    try:
        hour = int(parts[0])
        minute = int(parts[1])
    except (TypeError, ValueError):
        return None
    # 24:00 là cách viết quen thuộc cho "hết ngày"; quy về 00:00 để khung giờ
    # 08:00 → 24:00 thành khung qua nửa đêm và vẫn phủ trọn buổi tối.
    if hour == 24 and minute == 0:
        return '00:00'
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        return None
    return f'{hour:02d}:{minute:02d}'


def _to_minutes(clock):
    hour, minute = clock.split(':')
    return int(hour) * 60 + int(minute)


def _normalize_windows(raw_windows):
    windows = {key: [] for key in DAY_KEYS}
    if not isinstance(raw_windows, dict):
        return windows

    for index, key in enumerate(DAY_KEYS):
        # Chấp nhận cả khoá số ("0".."6") để lịch gửi từ API khác vẫn đọc được.
        raw_day = raw_windows.get(key)
        if raw_day is None:
            raw_day = raw_windows.get(index, raw_windows.get(str(index)))
        if not isinstance(raw_day, (list, tuple)):
            continue

        day_windows = []
        for entry in raw_day:
            if isinstance(entry, dict):
                start_raw, end_raw = entry.get('start'), entry.get('end')
            elif isinstance(entry, (list, tuple)) and len(entry) >= 2:
                start_raw, end_raw = entry[0], entry[1]
            else:
                continue
            start = parse_clock(start_raw)
            end = parse_clock(end_raw)
            if start is None or end is None:
                continue
            day_windows.append([start, end])
            if len(day_windows) >= MAX_WINDOWS_PER_DAY:
                break

        day_windows.sort(key=lambda window: _to_minutes(window[0]))
        windows[key] = day_windows

    return windows


def normalize_schedule(raw):
    """
    Chuẩn hoá lịch thô (từ metadata hoặc từ form) về đúng hình dạng đã mô tả.

    Trả ``None`` khi không có lịch nào đáng lưu — gọi là "chưa cấu hình" và tầng
    dưới sẽ được hỏi tiếp.
    """
    if not isinstance(raw, dict):
        return None

    windows = _normalize_windows(raw.get('windows'))
    has_window = any(windows[key] for key in DAY_KEYS)

    enabled = raw.get('enabled')
    if enabled is None:
        enabled = has_window
    enabled = bool(enabled)

    if not enabled and not has_window:
        # Không bật, cũng không có khung nào: coi như chưa từng đặt lịch.
        return None

    schedule = {
        'enabled': enabled,
        'timezone': str(raw.get('timezone') or settings.TIME_ZONE),
        'windows': windows,
    }
    for passthrough in ('updated_at', 'updated_by'):
        if raw.get(passthrough) is not None:
            schedule[passthrough] = raw[passthrough]
    return schedule


def _schedule_from_metadata(metadata):
    if not isinstance(metadata, dict):
        return None
    return normalize_schedule(metadata.get(METADATA_KEY))


def resolve_bot_schedule(page=None, conversation=None, company=None):
    """Lịch áp dụng cho hội thoại này: Page đè lên workspace."""
    page_schedule = _schedule_from_metadata(getattr(page, 'metadata', None))
    if page_schedule is not None:
        return page_schedule

    resolved_company = (
        company
        or getattr(page, 'company', None)
        or getattr(conversation, 'company', None)
    )
    return _schedule_from_metadata(getattr(resolved_company, 'metadata', None))


def _local_now(schedule, now=None):
    now = now or timezone.now()
    if timezone.is_naive(now):
        now = timezone.make_aware(now, timezone.get_default_timezone())
    return now.astimezone(_tzinfo(schedule.get('timezone')))


def _minute_windows(schedule, weekday):
    """Khung giờ của một thứ trong tuần, quy về số phút kể từ 00:00."""
    out = []
    for start, end in schedule['windows'].get(DAY_KEYS[weekday % 7], []):
        start_minutes = _to_minutes(start)
        end_minutes = _to_minutes(end)
        if start_minutes == end_minutes:
            # Trọn ngày: viết thành khung không vắt qua nửa đêm cho dễ so sánh.
            out.append((0, MINUTES_PER_DAY))
        else:
            out.append((start_minutes, end_minutes))
    return out


def is_within_schedule(schedule, now=None):
    """
    Thời điểm ``now`` có nằm trong giờ bot tự trả lời không.

    Chưa đặt lịch hoặc lịch đang tắt thì luôn coi là trong giờ — tính năng này
    chỉ thu hẹp, không bao giờ tự mở rộng quyền trả lời của bot.
    """
    if not schedule or not schedule.get('enabled'):
        return True

    local = _local_now(schedule, now)
    minutes = local.hour * 60 + local.minute
    today = local.weekday()

    for start, end in _minute_windows(schedule, today):
        if end > start:
            if start <= minutes < end:
                return True
        elif minutes >= start:
            # Khung qua đêm, phần nằm trong hôm nay.
            return True

    # Khung qua đêm mở từ hôm qua và còn kéo sang sáng nay.
    for start, end in _minute_windows(schedule, today - 1):
        if end < start and minutes < end:
            return True

    return False


def _boundary_datetimes(schedule, local_now, days_ahead=8):
    """Các mốc mở/đóng cửa trong ``days_ahead`` ngày tới, theo giờ địa phương."""
    tzinfo = local_now.tzinfo
    boundaries = set()
    start_day = (local_now - timedelta(days=1)).date()

    for offset in range(days_ahead + 1):
        day = start_day + timedelta(days=offset)
        base = datetime.combine(day, time(0, 0), tzinfo=tzinfo)
        for start, end in _minute_windows(schedule, day.weekday()):
            boundaries.add(base + timedelta(minutes=start))
            boundaries.add(base + timedelta(minutes=end))

    return sorted(boundary for boundary in boundaries if boundary > local_now)


def next_transition(schedule, now=None):
    """
    Mốc đổi trạng thái kế tiếp: ``(thời điểm, sắp mở cửa hay không)``.

    Trả ``None`` khi lịch không bao giờ đổi trạng thái (chưa đặt, đang tắt, hoặc
    kín tuần).
    """
    if not schedule or not schedule.get('enabled'):
        return None

    local = _local_now(schedule, now)
    current = is_within_schedule(schedule, local)

    for boundary in _boundary_datetimes(schedule, local):
        if is_within_schedule(schedule, boundary) != current:
            return boundary, not current
    return None


def schedule_status(page=None, conversation=None, company=None, now=None, schedule=None):
    """Tóm tắt lịch cho giao diện: đang trong giờ chưa, và đổi trạng thái lúc nào."""
    if schedule is None:
        schedule = resolve_bot_schedule(page=page, conversation=conversation, company=company)

    if not schedule:
        return {
            'configured': False,
            'enabled': False,
            'within': True,
            'timezone': settings.TIME_ZONE,
            'windows': {key: [] for key in DAY_KEYS},
            'next_change_at': None,
            'label': 'Chưa đặt lịch — bot chạy theo công tắc, không giới hạn giờ.',
        }

    enabled = bool(schedule.get('enabled'))
    within = is_within_schedule(schedule, now)
    upcoming = next_transition(schedule, now)

    if not enabled:
        label = 'Lịch đang tắt — bot chạy theo công tắc, không giới hạn giờ.'
    elif within:
        label = 'Trong giờ — bot tự trả lời khách.'
        if upcoming:
            label += f' Dừng tự trả lời lúc {_format_moment(upcoming[0], now, schedule)}.'
    else:
        label = 'Ngoài giờ — AI vẫn soạn sẵn câu trả lời, chờ người duyệt rồi mới gửi.'
        if upcoming:
            label += f' Tự trả lời lại từ {_format_moment(upcoming[0], now, schedule)}.'

    return {
        'configured': True,
        'enabled': enabled,
        'within': within,
        'timezone': schedule.get('timezone'),
        'windows': schedule.get('windows'),
        'next_change_at': upcoming[0].isoformat() if upcoming else None,
        'label': label,
    }


def _format_moment(moment, now, schedule):
    local_now = _local_now(schedule, now)
    clock = moment.strftime('%H:%M')
    delta_days = (moment.date() - local_now.date()).days
    if delta_days == 0:
        return f'{clock} hôm nay'
    if delta_days == 1:
        return f'{clock} ngày mai'
    return f'{clock} {DAY_LABELS[DAY_KEYS[moment.weekday()]]} ({moment.strftime("%d/%m")})'


def schedule_forces_review(page=None, conversation=None, company=None, now=None):
    """Ngoài giờ thì trả ``True`` — câu trả lời phải đi qua bước duyệt tin."""
    schedule = resolve_bot_schedule(page=page, conversation=conversation, company=company)
    if not schedule:
        return False
    return not is_within_schedule(schedule, now)
