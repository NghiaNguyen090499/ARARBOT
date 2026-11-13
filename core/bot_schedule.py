"""
Lịch chạy bot theo giờ.

**Từ 13/11/2026 (``DRAFT_REVIEW_ENABLED`` tắt):** lịch là *hẹn giờ gạt công tắc
bot*. Vào ca thì tự bật, hết ca thì tự tắt (``facebook_views.
apply_bot_schedule_to_switch``); bot chạy hay không chỉ do công tắc quyết định,
bật là chạy bất kể giờ. Phần mô tả "duyệt tin" dưới đây chỉ đúng khi bật lại cờ.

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

**Khung giờ phát sinh** (``extra``) bật bot thêm vào một ngày cụ thể, ngoài lịch
hằng tuần — vd chiều 05/10 người trực bận, cho bot tự trả lời 14:30–22:00::

    "extra": [{"date": "2026-10-05", "start": "14:30", "end": "22:00", "note": "..."}]

Chỉ cộng thêm giờ bot chạy, không bớt. Cùng quy ước qua đêm/trọn ngày như khung
hằng tuần. Khung đã kết thúc quá một ngày tự bị bỏ khi chuẩn hoá, nên danh sách
không phình ra và không ai phải nhớ đi xoá — thứ Hai tuần sau không bị lặp lại
như khi sửa thẳng vào lịch tuần.
"""
import logging
from datetime import date, datetime, time, timedelta

try:
    from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
except ImportError:  # pragma: no cover - Python < 3.9
    ZoneInfo = None
    ZoneInfoNotFoundError = Exception

from django.conf import settings
from django.utils import timezone

logger = logging.getLogger(__name__)

METADATA_KEY = 'bot_schedule'

# Trạng thái lịch lần gần nhất đã gạt vào công tắc (``{'within': bool, 'at': iso}``).
# Lịch chỉ gạt công tắc khi trạng thái này đổi — tức là đúng lúc qua mốc giờ —
# nên người trực bấm tay ở giữa ca thì được giữ tới mốc kế tiếp.
APPLIED_KEY = 'bot_schedule_applied'

# Page chọn "Luôn bật" phải thật sự chạy 24/7, kể cả khi workspace có lịch mặc
# định. Không có cờ này thì Page không có lịch riêng sẽ âm thầm thừa hưởng lịch
# của workspace — đúng cái kiểu "bật rồi mà bot không chạy".
IGNORE_WORKSPACE_KEY = 'bot_schedule_ignore_workspace'

# Ca đêm: giờ BOT tự trả lời, cả 7 ngày. Ban ngày người trực duyệt tin.
NIGHT_SHIFT_WINDOW = ('22:00', '08:00')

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

MAX_EXTRA_WINDOWS = 30
EXTRA_NOTE_MAX = 80
# Giữ khung phát sinh đã qua thêm chừng này để người đặt còn thấy nó vừa chạy.
EXTRA_KEEP_AFTER_END = timedelta(days=1)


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


def _parse_date(value):
    if isinstance(value, date) and not isinstance(value, datetime):
        return value
    try:
        return datetime.strptime(str(value or '').strip(), '%Y-%m-%d').date()
    except ValueError:
        return None


def _extra_bounds(entry, tzinfo):
    """(bắt đầu, kết thúc) của một khung phát sinh, theo múi giờ của lịch."""
    day = _parse_date(entry['date'])
    start = datetime.combine(day, time(0, 0), tzinfo=tzinfo) + timedelta(minutes=_to_minutes(entry['start']))
    end = datetime.combine(day, time(0, 0), tzinfo=tzinfo) + timedelta(minutes=_to_minutes(entry['end']))
    if end <= start:
        # Qua đêm (22:00 → 02:00), hoặc trọn 24 giờ khi bằng nhau.
        end += timedelta(days=1)
    return start, end


def invalid_extra_count(raw_extra):
    """Số khung phát sinh nhập thiếu/sai ngày hoặc giờ (để báo lỗi, không nuốt)."""
    if not isinstance(raw_extra, (list, tuple)):
        return 0
    return sum(
        1 for entry in raw_extra
        if not isinstance(entry, dict)
        or _parse_date(entry.get('date')) is None
        or parse_clock(entry.get('start')) is None
        or parse_clock(entry.get('end')) is None
    )


def _normalize_extra(raw_extra, timezone_name, now=None):
    if not isinstance(raw_extra, (list, tuple)):
        return []
    tzinfo = _tzinfo(timezone_name)
    cutoff = (now or timezone.now()) - EXTRA_KEEP_AFTER_END
    out = []
    for entry in raw_extra:
        if not isinstance(entry, dict):
            continue
        day = _parse_date(entry.get('date'))
        start, end = parse_clock(entry.get('start')), parse_clock(entry.get('end'))
        if day is None or start is None or end is None:
            continue
        item = {
            'date': day.isoformat(),
            'start': start,
            'end': end,
            'note': ' '.join(str(entry.get('note') or '').split())[:EXTRA_NOTE_MAX],
        }
        if _extra_bounds(item, tzinfo)[1] < cutoff:
            continue  # đã xong từ hơn một ngày trước
        out.append(item)
    out.sort(key=lambda item: (item['date'], item['start']))
    # Trùng hệt nhau thì giữ một.
    unique = []
    for item in out:
        if not unique or (item['date'], item['start'], item['end']) != (unique[-1]['date'], unique[-1]['start'], unique[-1]['end']):
            unique.append(item)
    return unique[:MAX_EXTRA_WINDOWS]


def normalize_schedule(raw):
    """
    Chuẩn hoá lịch thô (từ metadata hoặc từ form) về đúng hình dạng đã mô tả.

    Trả ``None`` khi không có lịch nào đáng lưu — gọi là "chưa cấu hình" và tầng
    dưới sẽ được hỏi tiếp.
    """
    if not isinstance(raw, dict):
        return None

    windows = _normalize_windows(raw.get('windows'))
    timezone_name = str(raw.get('timezone') or settings.TIME_ZONE)
    extra = _normalize_extra(raw.get('extra'), timezone_name)
    has_window = any(windows[key] for key in DAY_KEYS) or bool(extra)

    enabled = raw.get('enabled')
    if enabled is None:
        enabled = has_window
    enabled = bool(enabled)

    if not enabled and not has_window:
        # Không bật, cũng không có khung nào: coi như chưa từng đặt lịch.
        return None

    schedule = {
        'enabled': enabled,
        'timezone': timezone_name,
        'windows': windows,
    }
    if extra:
        schedule['extra'] = extra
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
    page_metadata = getattr(page, 'metadata', None)
    page_schedule = _schedule_from_metadata(page_metadata)
    if page_schedule is not None:
        return page_schedule
    if isinstance(page_metadata, dict) and page_metadata.get(IGNORE_WORKSPACE_KEY):
        return None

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

    return active_extra(schedule, local) is not None


def _extra_intervals(schedule):
    tzinfo = _tzinfo(schedule.get('timezone'))
    for entry in schedule.get('extra') or []:
        try:
            start, end = _extra_bounds(entry, tzinfo)
        except (KeyError, TypeError, ValueError):
            continue
        yield entry, start, end


def active_extra(schedule, now=None):
    """Khung phát sinh đang chạy lúc ``now`` (dict), hoặc ``None``."""
    if not schedule or not schedule.get('enabled'):
        return None
    local = _local_now(schedule, now)
    for entry, start, end in _extra_intervals(schedule):
        if start <= local < end:
            return entry
    return None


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

    horizon = local_now + timedelta(days=days_ahead)
    for _entry, start, end in _extra_intervals(schedule):
        for moment in (start, end):
            if moment <= horizon:
                boundaries.add(moment.astimezone(tzinfo))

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
            'extra': [],
            'extra_upcoming': 0,
            'next_change_at': None,
            'next_change_label': '',
            'stuck': False,
            'label': 'Chưa đặt lịch — bot chạy theo công tắc, không giới hạn giờ.',
        }

    enabled = bool(schedule.get('enabled'))
    within = is_within_schedule(schedule, now)
    upcoming = next_transition(schedule, now)
    current_extra = active_extra(schedule, now) if within else None
    local_now = _local_now(schedule, now)
    extra_view = []
    for entry, start, end in _extra_intervals(schedule):
        extra_view.append({
            **entry,
            'state': 'done' if end <= local_now else ('active' if start <= local_now else 'upcoming'),
        })

    # Lịch bật, đang ngoài giờ và không còn mốc mở cửa nào phía trước: bot sẽ
    # không bao giờ tự trả lời nữa. Hay gặp nhất khi chỉ đặt khung phát sinh,
    # khung đó hết hạn và lịch tuần trống — phải báo to, không được im lặng.
    stuck = enabled and not within and upcoming is None

    if not enabled:
        label = 'Lịch đang tắt — bot chạy theo công tắc, không giới hạn giờ.'
    elif stuck:
        label = 'Lịch không còn khung giờ nào sắp tới — bot sẽ không tự trả lời nữa.'
        if review_feature_enabled():
            label += ' AI chỉ soạn nháp chờ duyệt.'
    elif within:
        label = 'Trong giờ — bot tự trả lời khách.'
        if current_extra:
            note = f': {current_extra["note"]}' if current_extra.get('note') else ''
            label = f'Trong giờ (khung phát sinh{note}) — bot tự trả lời khách.'
        if upcoming:
            label += f' Dừng tự trả lời lúc {_format_moment(upcoming[0], now, schedule)}.'
    else:
        label = (
            'Ngoài giờ — AI vẫn soạn sẵn câu trả lời, chờ người duyệt rồi mới gửi.'
            if review_feature_enabled()
            else 'Ngoài ca bot — lịch đã tắt bot, người trực trả lời tay.'
        )
        if upcoming:
            label += f' Tự trả lời lại từ {_format_moment(upcoming[0], now, schedule)}.'

    return {
        'configured': True,
        'enabled': enabled,
        'within': within,
        'timezone': schedule.get('timezone'),
        'windows': schedule.get('windows'),
        'extra': extra_view,
        'extra_upcoming': sum(1 for e in extra_view if e['state'] != 'done'),
        'next_change_at': upcoming[0].isoformat() if upcoming else None,
        'next_change_label': _format_moment(upcoming[0], now, schedule) if upcoming else '',
        'stuck': stuck,
        'label': label,
    }


def night_shift_schedule(timezone_name=None):
    """Lịch "Ca đêm" dựng sẵn: bot tự trả lời 22:00–08:00 cả 7 ngày."""
    return normalize_schedule({
        'enabled': True,
        'timezone': timezone_name or settings.TIME_ZONE,
        'windows': {key: [list(NIGHT_SHIFT_WINDOW)] for key in DAY_KEYS},
    })


def is_night_shift(schedule, now=None):
    """Lịch có đúng là "Ca đêm" dựng sẵn không (không thêm khung phát sinh nào còn hiệu lực)."""
    if not schedule or not schedule.get('enabled'):
        return False
    night = [list(NIGHT_SHIFT_WINDOW)]
    if any([list(w) for w in schedule['windows'].get(key, [])] != night for key in DAY_KEYS):
        return False
    local = _local_now(schedule, now)
    return not any(end > local for _entry, _start, end in _extra_intervals(schedule))


def day_timeline(schedule, now=None, step_minutes=15):
    """
    Các đoạn bot tự trả lời trong ngày hôm nay, để vẽ thanh 24 giờ.

    Trả ``{'segments': [{'left': %, 'width': %}], 'now': %}``. Lấy mẫu theo
    ``is_within_schedule`` nên khung qua đêm và khung phát sinh tự đúng.
    """
    local = _local_now(schedule, now)
    midnight = local.replace(hour=0, minute=0, second=0, microsecond=0)
    slots = MINUTES_PER_DAY // step_minutes
    segments = []
    run_start = None
    for slot in range(slots + 1):
        inside = slot < slots and is_within_schedule(
            schedule, midnight + timedelta(minutes=slot * step_minutes)
        )
        if inside and run_start is None:
            run_start = slot
        elif not inside and run_start is not None:
            segments.append({
                'left': round(run_start * 100 / slots, 2),
                'width': round((slot - run_start) * 100 / slots, 2),
            })
            run_start = None
    now_pct = (local.hour * 60 + local.minute) * 100 / MINUTES_PER_DAY
    return {'segments': segments, 'now': round(now_pct, 2)}


def _format_moment(moment, now, schedule):
    local_now = _local_now(schedule, now)
    clock = moment.strftime('%H:%M')
    delta_days = (moment.date() - local_now.date()).days
    if delta_days == 0:
        return f'{clock} hôm nay'
    if delta_days == 1:
        return f'{clock} ngày mai'
    return f'{clock} {DAY_LABELS[DAY_KEYS[moment.weekday()]]} ({moment.strftime("%d/%m")})'


def review_feature_enabled():
    """Tính năng duyệt tin còn bật không (``settings.DRAFT_REVIEW_ENABLED``)."""
    return bool(getattr(settings, 'DRAFT_REVIEW_ENABLED', False))


def schedule_forces_review(page=None, conversation=None, company=None, now=None):
    """
    Ngoài giờ thì trả ``True`` — câu trả lời phải đi qua bước duyệt tin.

    Tính năng duyệt tin tắt thì lịch không ép gì lên từng tin nhắn nữa: nó chỉ
    gạt công tắc bot ở các mốc giờ (``apply_bot_schedule_to_switch``).
    """
    if not review_feature_enabled():
        return False
    schedule = resolve_bot_schedule(page=page, conversation=conversation, company=company)
    if not schedule:
        return False
    return not is_within_schedule(schedule, now)


def next_switch_change(schedule, switch_on, now=None):
    """
    Mốc kế tiếp lịch sẽ gạt công tắc khác đi so với ``switch_on``: ``(lúc, bật?)``.

    Người trực bật tay giữa ban ngày (lịch Ca đêm) thì mốc 22:00 không đổi gì,
    mốc thật sự là 08:00 sáng hôm sau tự tắt — nên phải bỏ qua các mốc trùng
    trạng thái đang có.
    """
    if not schedule or not schedule.get('enabled'):
        return None
    moment = now or timezone.now()
    for _ in range(4):
        upcoming = next_transition(schedule, moment)
        if upcoming is None:
            return None
        if upcoming[1] != bool(switch_on):
            return upcoming
        moment = upcoming[0]
    return None
