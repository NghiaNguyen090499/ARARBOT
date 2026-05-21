"""
Google Sheet Sync — đồng bộ SalesCustomer lên Google Sheets realtime
Sử dụng Google Apps Script Web App làm webhook.

Setup:
1. Mở Google Sheet → Extensions → Apps Script
2. Dán code Apps Script (xem README)
3. Deploy → Web app → Anyone → Copy URL
4. Set GSHEET_WEBAPP_URL trong settings.py hoặc biến môi trường
"""
import json
import logging
import os
import re
import time
import uuid
from datetime import date, datetime
from pathlib import Path

import requests
from django.conf import settings
from django.utils import timezone

from .utils import format_local_datetime, localize_datetime

logger = logging.getLogger(__name__)

# URL của Google Apps Script Web App — set trong settings.py
GSHEET_WEBAPP_URL = getattr(settings, 'GSHEET_WEBAPP_URL', '')
GSHEET_DAILY_WEBAPP_URL = getattr(settings, 'GSHEET_DAILY_WEBAPP_URL', '')
GSHEET_CELL_SAFE_MAX_CHARS = 45000
GSHEET_HISTORY_SAFE_MAX_CHARS = 4000
GSHEET_DETAIL_HISTORY_SAFE_MAX_CHARS = 12000
GSHEET_DETAIL_HISTORY_MAX_ITEMS = 20
GSHEET_SYNC_QUEUE = getattr(settings, 'GSHEET_SYNC_QUEUE', 'gsheet_sync')
GSHEET_REALTIME_SYNC_QUEUE = getattr(settings, 'GSHEET_REALTIME_SYNC_QUEUE', 'gsheet_sync_realtime')
GSHEET_COMPACT_SHEET_NAME = getattr(settings, 'GSHEET_COMPACT_SHEET_NAME', 'TheoDoiNhanh')
GSHEET_DAILY_SUMMARY_SHEET_NAME = getattr(settings, 'GSHEET_DAILY_SUMMARY_SHEET_NAME', 'TongHop')
GSHEET_SYNC_TASK_SOFT_TIME_LIMIT = getattr(settings, 'GSHEET_SYNC_TASK_SOFT_TIME_LIMIT', 600)
GSHEET_SYNC_TASK_TIME_LIMIT = getattr(settings, 'GSHEET_SYNC_TASK_TIME_LIMIT', GSHEET_SYNC_TASK_SOFT_TIME_LIMIT + 60)
GSHEET_UPSERT_TIMEOUT_SECONDS = max(int(getattr(settings, 'GSHEET_UPSERT_TIMEOUT_SECONDS', 20)), 1)
GSHEET_UPSERT_MAX_ATTEMPTS = max(int(getattr(settings, 'GSHEET_UPSERT_MAX_ATTEMPTS', 2)), 1)
GSHEET_UPSERT_RETRY_DELAY_SECONDS = max(int(getattr(settings, 'GSHEET_UPSERT_RETRY_DELAY_SECONDS', 2)), 0)
GSHEET_DAILY_FULL_SYNC_TIMEOUT_SECONDS = max(
    int(getattr(settings, 'GSHEET_DAILY_FULL_SYNC_TIMEOUT_SECONDS', 240)),
    30,
)
GSHEET_SYNC_STATUS_DIR = Path(settings.BASE_DIR) / 'logs' / 'gsheet_sync'
GSHEET_SYNC_LOCK_STALE_SECONDS = 30 * 60
GSHEET_SYNC_QUEUE_STALE_SECONDS = 60
EXTRA_NEED_LABELS = {
    'hoi_tinh_nang': 'Hỏi tính năng',
    'so_sanh_san_pham': 'So sánh sản phẩm',
    'chuyen_du_lieu': 'Chuyển dữ liệu',
    'dich_vu': 'Dịch vụ',
    'tim_san_pham': 'Tìm sản phẩm',
    'giao_hang': 'Giao hàng',
    'unlock_sim': 'Mở mạng / unlock SIM',
    'kiem_tra_hang': 'Kiểm tra hàng',
    'ngoai_luong': 'Ngoài luồng',
}

HEADERS = [
    'Thời điểm gần nhất', 'Họ tên', 'SĐT', 'Địa chỉ', 'Nguồn', 'Cửa hàng',
    'SP quan tâm mới nhất', 'Cấu hình mong muốn', 'Dung lượng mong muốn',
    'Budget min', 'Budget max', 'Nhu cầu mới nhất', 'Lịch sử nhu cầu',
    'Chi tiết nhu cầu mới nhất', 'Lịch sử chi tiết nhu cầu', 'Tổng chi tiêu',
    'Ngày tạo', 'Ghi chú',
    'Dung lượng', 'Ngân sách theo sản phẩm',
    'Màn hình', 'Chip', 'RAM', 'ROM', 'Camera sau', 'Camera trước',
]

COMPACT_HEADERS = [
    'Thời điểm',
    'Họ tên',
    'Sản phẩm',
    'Cửa hàng',
    'Nhu cầu mới nhất',
    'Chi tiết nhu cầu mới nhất',
    'Trạng thái',
]
GSHEET_PHONE_COLUMN_INDEX = HEADERS.index('SĐT') + 1
GSHEET_DAILY_GROUP_BY = 'activity_date'

COMPACT_STATUS_LABELS = {
    'new': 'Chưa liên hệ',
    'contacted': 'Đã liên hệ',
    'qualified': 'Đã xác nhận',
    'proposal': 'Đã báo giá',
    'negotiation': 'Đang thương lượng',
    'deposit': 'Đã đặt cọc',
    'won': 'Đã chốt',
    'lost': 'Mất lead',
    'dormant': 'Tạm dừng',
}

REPAIR_DETAIL_KEYWORDS = (
    'thay ',
    'sửa',
    'lỗi',
    'màn hình',
    'mặt lưng',
    'mặt sau',
    'kính',
    'pin',
    'camera',
    'cổng sạc',
    'loa',
    'mic',
    'main',
)
SERVICE_DETAIL_KEYWORDS = (
    'bootloader',
    'unlock',
    'mở mạng',
    'phần mềm',
    'app ngân hàng',
    'icloud',
    'bypass',
    'nâng cấp',
    'cài đặt',
)
ACCESSORY_DETAIL_KEYWORDS = (
    'kính cường lực',
    'ốp lưng',
    'cường lực',
    'tai nghe',
    'sạc',
    'cáp',
    'ốp ',
)


def _ensure_sync_dir():
    GSHEET_SYNC_STATUS_DIR.mkdir(parents=True, exist_ok=True)


def _status_file(scope):
    return GSHEET_SYNC_STATUS_DIR / f'{scope}_status.json'


def _lock_file(scope):
    return GSHEET_SYNC_STATUS_DIR / f'{scope}.lock'


def _read_json_file(path, default=None):
    fallback = {} if default is None else default
    try:
        if not path.exists():
            return fallback
        return json.loads(path.read_text(encoding='utf-8'))
    except Exception:
        return fallback


def _write_json_file(path, payload):
    _ensure_sync_dir()
    tmp_path = path.with_suffix(path.suffix + '.tmp')
    tmp_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding='utf-8')
    tmp_path.replace(path)


def _sync_now():
    return timezone.now().isoformat()


def _parse_iso_datetime(raw_value):
    if not raw_value:
        return None
    try:
        dt = datetime.fromisoformat(str(raw_value))
    except Exception:
        return None
    if timezone.is_naive(dt):
        dt = timezone.make_aware(dt, timezone.get_current_timezone())
    return dt


def _sync_status_age_seconds(status):
    raw_value = (status or {}).get('updated_at') or (status or {}).get('started_at')
    dt = _parse_iso_datetime(raw_value)
    if dt is None:
        return None
    return max(0, (timezone.now() - dt).total_seconds())


def _scope_label(scope):
    labels = {
        'master': 'Google Sheet master',
        'daily': 'Google Sheet daily',
        'targets': 'Google Sheet',
    }
    return labels.get(scope, scope)


def get_sync_status(scope):
    status = _read_json_file(_status_file(scope), {})
    if status:
        return status
    return {
        'ok': True,
        'scope': scope,
        'state': 'idle',
        'message': f'Chưa có lần sync {_scope_label(scope)} nào',
        'updated_at': '',
    }


def get_daily_sync_status():
    return get_sync_status('daily')


def get_sheet_targets_sync_status():
    return get_sync_status('targets')


def _update_sync_status(scope, state, **extra):
    payload = {
        'ok': state not in {'failed'},
        'scope': scope,
        'state': state,
        'updated_at': _sync_now(),
    }
    payload.update(extra)
    _write_json_file(_status_file(scope), payload)
    return payload


def _clear_stale_lock(scope):
    lock_path = _lock_file(scope)
    if not lock_path.exists():
        return

    age_seconds = timezone.now().timestamp() - lock_path.stat().st_mtime
    status = _read_json_file(_status_file(scope), {})
    status_age = _sync_status_age_seconds(status)
    state = status.get('state', '')

    is_stale = age_seconds > GSHEET_SYNC_LOCK_STALE_SECONDS
    if state in {'completed', 'failed', 'skipped', 'idle'}:
        is_stale = True
    if state == 'queued' and status_age is not None and status_age > GSHEET_SYNC_QUEUE_STALE_SECONDS:
        is_stale = True

    if not is_stale:
        return

    try:
        lock_path.unlink()
    except FileNotFoundError:
        return


def _try_acquire_lock(scope, job_id):
    lock_path = _lock_file(scope)
    _ensure_sync_dir()
    _clear_stale_lock(scope)

    try:
        fd = os.open(str(lock_path), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    except FileExistsError:
        return False

    with os.fdopen(fd, 'w', encoding='utf-8') as handle:
        json.dump({'job_id': job_id, 'started_at': _sync_now()}, handle, ensure_ascii=False)
    return True


def _release_lock(scope):
    try:
        _lock_file(scope).unlink()
    except FileNotFoundError:
        return


def _looks_like_google_auth_error(resp):
    """Detect login-required / private deployment responses from Google."""
    location = (resp.headers.get('Location') or '').lower()
    text = (resp.text or '').lower()
    url = (getattr(resp, 'url', '') or '').lower()

    return any([
        'accounts.google.com' in location,
        'servicelogin' in location,
        'accounts.google.com' in url,
        'servicelogin' in text,
        'rất tiếc, không thể mở tệp' in text,
        'sorry, unable to open the file' in text,
    ])


def _post_to_gsheet(payload, timeout=15, webapp_url=None):
    """
    POST to Google Apps Script Web App.
    Handles the 302 redirect that Google returns.
    """
    target_url = (webapp_url or GSHEET_WEBAPP_URL or '').strip()
    if not target_url:
        return {'ok': False, 'error': 'URL not configured'}

    # Google Apps Script returns 302 redirect after POST.
    # requests follows it but changes to GET → gets HTML.
    # Fix: don't follow redirects, then GET the redirect URL.
    resp = requests.post(
        target_url,
        json=payload,
        timeout=timeout,
        allow_redirects=False,  # Don't auto-follow
    )

    # Follow redirect manually
    if resp.status_code in (301, 302, 303, 307, 308):
        redirect_url = resp.headers.get('Location', '')
        if 'accounts.google.com' in redirect_url.lower():
            return {
                'ok': False,
                'error': (
                    'Apps Script Web App yêu cầu đăng nhập hoặc chưa public. '
                    'Hãy redeploy Web app với quyền Anyone và cập nhật GSHEET_WEBAPP_URL'
                ),
            }
        if redirect_url:
            resp = requests.get(redirect_url, timeout=timeout)

    if resp.status_code == 401 and _looks_like_google_auth_error(resp):
        return {
            'ok': False,
            'error': (
                'Apps Script Web App trả 401 vì deployment hiện tại yêu cầu đăng nhập '
                'hoặc URL không còn public. Hãy redeploy Web app với quyền Anyone '
                'và cập nhật GSHEET_WEBAPP_URL'
            ),
        }

    # Now parse JSON
    if resp.status_code == 200:
        try:
            return resp.json()
        except Exception:
            text = resp.text.strip()
            logger.warning(f'GSheet response not JSON: {text[:200]}')
            if _looks_like_google_auth_error(resp):
                return {
                    'ok': False,
                    'error': (
                        'Apps Script Web App yêu cầu đăng nhập hoặc chưa public. '
                        'Hãy redeploy Web app với quyền Anyone và cập nhật GSHEET_WEBAPP_URL'
                    ),
                }
            # Check if it's an error page from Google
            if '<title>Lỗi</title>' in text or '<title>Error</title>' in text or '<!DOCTYPE html>' in text:
                return {'ok': False, 'error': 'Apps Script lỗi — kiểm tra tên sheet tab hoặc code Apps Script'}
            return {'ok': False, 'error': f'Invalid response: {text[:100]}'}
    else:
        return {'ok': False, 'error': f'HTTP {resp.status_code}'}


def _get_gsheet_webapp_state(webapp_url, timeout=15):
    target_url = (webapp_url or '').strip()
    if not target_url:
        return None

    try:
        resp = requests.get(target_url, timeout=timeout, allow_redirects=True)
    except Exception as exc:
        logger.warning('Cannot read Google Sheet web app state %s: %s', target_url, exc)
        return None

    if resp.status_code == 200:
        try:
            return resp.json()
        except Exception:
            logger.warning('Google Sheet web app GET is not JSON: %s', resp.text[:200])
            return None

    if _looks_like_google_auth_error(resp):
        logger.warning('Google Sheet web app GET requires auth: %s', target_url)
        return None

    logger.warning('Google Sheet web app GET failed: status=%s url=%s', resp.status_code, target_url)
    return None


def _normalize_phone(phone):
    """Normalize phone into a stable 0xxxxxxxxx key for Sheet upserts."""
    if not phone:
        return ''

    clean = re.sub(r'\D', '', str(phone))
    if clean.startswith('84') and len(clean) == 11:
        clean = '0' + clean[2:]
    if len(clean) == 9:
        clean = '0' + clean
    return clean


def _truncate_gsheet_text(value, max_chars=GSHEET_CELL_SAFE_MAX_CHARS):
    """Google Sheets rejects cells longer than 50,000 chars; keep a safety margin."""
    if value is None:
        return ''

    text = value if isinstance(value, str) else str(value)
    if len(text) <= max_chars:
        return text

    suffix = ' ... [cat bot]'
    return text[: max_chars - len(suffix)] + suffix


def _format_multiline_items(items, max_chars):
    clean_items = [str(item).strip() for item in items if str(item).strip()]
    if not clean_items:
        return ''
    return _truncate_gsheet_text('\n'.join(f'- {item}' for item in clean_items), max_chars=max_chars)


def _format_need_history(customer):
    """Format need history into compact readable labels for Google Sheets."""
    raw_list = customer.need_type_list or []
    if not isinstance(raw_list, list):
        raw_list = [raw_list] if raw_list else []

    choice_map = dict(getattr(customer, 'NEED_CHOICES', []))
    items = []
    seen = set()

    if not raw_list and customer.need_type_latest:
        raw_list = [customer.need_type_latest]

    for value in raw_list:
        text = str(value or '').strip()
        if not text:
            continue

        normalized = customer.normalize_need(text)
        display = (
            choice_map.get(normalized)
            or EXTRA_NEED_LABELS.get(normalized)
            or EXTRA_NEED_LABELS.get(text.lower())
        )

        # Raw long-form descriptions were historically mixed into need_type_list.
        # Keep this column focused on short filterable labels only.
        if not display:
            if len(text) > 80 or ' ' in text:
                continue
            display = text.replace('_', ' ').strip().capitalize()

        if display in seen:
            continue
        seen.add(display)
        items.append(display)

    if not items and customer.need_type_latest:
        latest_display = customer.get_need_type_latest_display() if customer.need_type_latest else ''
        if latest_display:
            items.append(latest_display)

    return _format_multiline_items(items, max_chars=GSHEET_HISTORY_SAFE_MAX_CHARS)


def _format_need_detail_history(customer):
    """Export a longer readable history of need details without breaking Sheets limits."""
    raw_details = customer.intent_detail_list or []
    if not isinstance(raw_details, list):
        raw_details = [raw_details] if raw_details else []

    if not raw_details:
        fallback_details = []
        raw_needs = customer.need_type_list or []
        if not isinstance(raw_needs, list):
            raw_needs = [raw_needs] if raw_needs else []
        for value in raw_needs:
            text = str(value or '').strip()
            if not text:
                continue
            normalized = customer.normalize_need(text)
            if normalized in dict(getattr(customer, 'NEED_CHOICES', [])) or normalized in EXTRA_NEED_LABELS:
                continue
            if len(text) > 40 or ' ' in text:
                fallback_details.append(text)
        raw_details = fallback_details

    items = []
    seen = set()
    for value in raw_details:
        text = str(value or '').strip()
        if not text or text in seen:
            continue
        seen.add(text)
        items.append(text)

    if len(items) > GSHEET_DETAIL_HISTORY_MAX_ITEMS:
        items = items[-GSHEET_DETAIL_HISTORY_MAX_ITEMS:]

    return _format_multiline_items(items, max_chars=GSHEET_DETAIL_HISTORY_SAFE_MAX_CHARS)


def _sanitize_row_for_gsheet(row):
    """Ensure every exported cell fits within Google Sheets limits."""
    return [_truncate_gsheet_text(value) for value in row]


def _build_customer_link_formula(customer):
    from django.conf import settings

    domain = getattr(settings, 'SITE_URL', 'https://chat.mobilecity.vn').rstrip('/')
    customer_url = f"{domain}/sales/customer/{customer.id}/"
    customer_name = customer.name.replace('"', '""') if customer.name else 'Khách Hàng'
    return f'=HYPERLINK("{customer_url}"; "{customer_name}")'


def _normalize_compact_text(text):
    if text is None:
        return ''

    value = str(text).replace('\r', '\n')
    lines = [line.strip(' -\t') for line in value.split('\n') if line.strip(' -\t')]
    if not lines:
        return ''

    latest_line = lines[-1]
    latest_line = re.sub(r'^(khách hàng|khách|kh|khach hang|khach)\s+', '', latest_line, flags=re.IGNORECASE)
    latest_line = re.sub(r'^(muốn|muon)\s+', '', latest_line, flags=re.IGNORECASE)
    latest_line = re.sub(r'^(đang|dang)\s+', '', latest_line, flags=re.IGNORECASE)
    latest_line = re.sub(r'\s+', ' ', latest_line).strip(' .')
    if not latest_line:
        return ''
    return latest_line[:1].upper() + latest_line[1:]


def _compact_status_display(lead):
    if not lead:
        return 'Chưa liên hệ'
    return COMPACT_STATUS_LABELS.get(lead.status, lead.get_status_display())


def _compact_need_display(customer, lead):
    detail_text = ' '.join(
        filter(
            None,
            [
                getattr(customer, 'intent_detail_latest', ''),
                getattr(lead, 'customer_need_detail', '') if lead else '',
                getattr(lead, 'product_interest_text', '') if lead else '',
                getattr(customer, 'product_interest_latest', ''),
            ],
        )
    ).lower()
    need_code = (getattr(customer, 'need_type_latest', '') or '').strip().lower()
    lead_need = (getattr(lead, 'need_type', '') or '').strip().lower() if lead else ''
    intent_code = (getattr(customer, 'intent_latest', '') or '').strip().upper()

    if any(keyword in detail_text for keyword in ACCESSORY_DETAIL_KEYWORDS):
        return 'Mua máy/PK'
    if any(keyword in detail_text for keyword in REPAIR_DETAIL_KEYWORDS):
        return 'Sửa chữa'
    if any(keyword in detail_text for keyword in SERVICE_DETAIL_KEYWORDS):
        return 'Dịch vụ'

    if lead_need == 'repair' or need_code in {'sua_chua', 'bao_hanh'}:
        return 'Sửa chữa'
    if lead_need == 'accessory' or need_code == 'phu_kien':
        return 'Mua máy/PK'
    if lead_need == 'buy_new' or need_code in {'mua_hang', 'dat_coc'}:
        return 'Mua máy'
    if lead_need == 'installment' or need_code == 'tra_gop':
        return 'Trả góp'
    if lead_need == 'trade_in' or need_code == 'thu_cu':
        return 'Thu cũ'
    if lead_need == 'upgrade' or need_code == 'len_doi':
        return 'Lên đời'
    if need_code == 'tim_cua_hang':
        return 'Tìm cửa hàng'
    if intent_code == 'DICH_VU':
        return 'Dịch vụ'
    if intent_code == 'TU_VAN':
        return 'Tư vấn'
    return 'Tư vấn'


def _compact_need_detail_display(customer, lead, need_label):
    detail = _normalize_compact_text(
        getattr(customer, 'intent_detail_latest', '')
        or (getattr(lead, 'customer_need_detail', '') if lead else '')
        or getattr(lead, 'product_interest_text', '') if lead else ''
        or getattr(customer, 'product_interest_latest', '')
    )
    if not detail:
        return ''

    detail_lower = detail.lower()
    if '(hỏi giá)' not in detail_lower and (
        'hỏi giá' in detail_lower
        or 'biết giá' in detail_lower
        or 'bao nhiêu' in detail_lower
    ):
        detail = re.sub(
            r'\b(muốn\s+hỏi\s+giá|muốn\s+biết\s+giá|hỏi\s+giá|biết\s+giá)\b',
            '',
            detail,
            flags=re.IGNORECASE,
        ).strip(' ,.-')
        detail = f'{detail} (Hỏi giá)' if detail else 'Hỏi giá'

    if need_label == 'Dịch vụ' and 'lỗi' not in detail_lower and any(
        keyword in detail_lower for keyword in SERVICE_DETAIL_KEYWORDS
    ):
        return detail

    return detail


def _get_latest_leads_by_customer_ids(customer_ids):
    if not customer_ids:
        return {}

    from .sales_models import SalesLead

    latest_map = {}
    leads = (
        SalesLead.objects.filter(customer_id__in=customer_ids)
        .select_related('customer')
        .order_by('customer_id', '-updated_at', '-created_at')
    )
    for lead in leads:
        latest_map.setdefault(str(lead.customer_id), lead)
    return latest_map


def _get_daily_activity_dt(customer):
    source_dt = (
        getattr(customer, 'last_contact_at', None)
        or getattr(customer, 'created_at', None)
        or getattr(customer, 'updated_at', None)
    )
    if source_dt is None:
        return None
    return localize_datetime(source_dt)


def _get_daily_sheet_name_from_value(value):
    if isinstance(value, datetime):
        localized = localize_datetime(value)
        if localized is None:
            return 'KhongRoNgay'
        return localized.strftime('%Y_%m_%d')

    if isinstance(value, date):
        return value.strftime('%Y_%m_%d')

    return 'KhongRoNgay'


def _get_daily_sheet_name(customer):
    """
    Group the daily workbook by the recorded activity date.
    Each day a customer messages can keep its own historical tab.
    """
    return _get_daily_sheet_name_from_value(_get_daily_activity_dt(customer))


def _get_compact_sheet_day_name(customer):
    """
    Group quick-follow tabs by the most recent customer activity day.
    This compact view mirrors the operational day nhân viên cần xử lý lead.
    """
    source_dt = (
        getattr(customer, 'last_contact_at', None)
        or getattr(customer, 'updated_at', None)
        or getattr(customer, 'created_at', None)
    )
    localized = localize_datetime(source_dt)
    if localized is None:
        return 'KhongRoNgay'
    return localized.strftime('%Y_%m_%d')


def _get_compact_sheet_name(sheet_day_name):
    normalized_day = _normalize_daily_sheet_name(sheet_day_name)
    if not normalized_day or normalized_day == 'KhongRoNgay':
        return GSHEET_COMPACT_SHEET_NAME
    return f'{GSHEET_COMPACT_SHEET_NAME}_{normalized_day}'


def _get_current_daily_sheet_name():
    localized_now = localize_datetime(timezone.now())
    if localized_now is None:
        return timezone.now().strftime('%Y_%m_%d')
    return localized_now.strftime('%Y_%m_%d')


def _parse_daily_sheet_date(sheet_name):
    raw_value = str(sheet_name).strip()
    for fmt in ('%Y_%m_%d', '%Y-%m-%d'):
        try:
            return datetime.strptime(raw_value, fmt).date()
        except Exception:
            continue
    return None


def _format_daily_sheet_date(date_value):
    return date_value.strftime('%Y_%m_%d')


def _normalize_daily_sheet_name(sheet_name):
    parsed = _parse_daily_sheet_date(sheet_name)
    if parsed is not None:
        return _format_daily_sheet_date(parsed)
    return str(sheet_name).strip()


def _sort_daily_sheet_names(sheet_names, reverse=False):
    def _sort_key(value):
        normalized_value = _normalize_daily_sheet_name(value)
        parsed = _parse_daily_sheet_date(normalized_value)
        if parsed is not None:
            return (0, parsed, normalized_value)
        return (1, datetime.max.date(), normalized_value)

    normalized_names = {
        _normalize_daily_sheet_name(name)
        for name in sheet_names
        if str(name).strip()
    }
    return sorted(normalized_names, key=_sort_key, reverse=reverse)


def _get_existing_daily_sheet_names():
    state = _get_gsheet_webapp_state(GSHEET_DAILY_WEBAPP_URL, timeout=15)
    if not state or not state.get('ok'):
        return None

    sheet_names = set()
    for key in ('managedSheets', 'actualSheets', 'sheetNames'):
        for name in state.get(key, []) or []:
            normalized_name = _normalize_daily_sheet_name(name)
            if _parse_daily_sheet_date(normalized_name) is not None:
                sheet_names.add(normalized_name)
    return sheet_names


def _get_last_successful_daily_sync_at():
    timestamps = []

    daily_status = get_sync_status('daily')
    if daily_status.get('state') == 'completed':
        dt = _parse_iso_datetime(daily_status.get('finished_at') or daily_status.get('updated_at'))
        if dt is not None:
            timestamps.append(dt)

    targets_status = get_sync_status('targets')
    if targets_status.get('state') == 'completed':
        target_result = targets_status.get('result') or {}
        daily_result = target_result.get('daily') or {}
        if daily_result.get('ok') or daily_result.get('skipped'):
            dt = _parse_iso_datetime(targets_status.get('finished_at') or targets_status.get('updated_at'))
            if dt is not None:
                timestamps.append(dt)

    if not timestamps:
        return None
    return max(timestamps)


def _select_daily_sheet_names_to_sync(
    available_sheet_names,
    existing_sheet_names,
    dirty_sheet_names,
    target_sheet_name,
    include_missing_backfill=True,
):
    selected = set()
    available = {_normalize_daily_sheet_name(name) for name in available_sheet_names if name}
    dirty = {_normalize_daily_sheet_name(name) for name in dirty_sheet_names if name}
    existing = (
        None
        if existing_sheet_names is None
        else {_normalize_daily_sheet_name(name) for name in existing_sheet_names if name}
    )
    normalized_target_sheet_name = _normalize_daily_sheet_name(target_sheet_name) if target_sheet_name else ''

    if include_missing_backfill:
        if existing is None:
            selected.update(dirty or available)
        elif not existing:
            selected.update(available)
        else:
            selected.update(available - existing)
            selected.update(dirty)
    else:
        selected.update(dirty)

    ordered_sheet_names = _sort_daily_sheet_names(selected, reverse=True)
    if normalized_target_sheet_name and normalized_target_sheet_name in ordered_sheet_names:
        ordered_sheet_names.remove(normalized_target_sheet_name)
        ordered_sheet_names.insert(0, normalized_target_sheet_name)
    elif normalized_target_sheet_name:
        ordered_sheet_names.insert(0, normalized_target_sheet_name)

    return ordered_sheet_names


def _customer_to_row(customer):
    """Convert SalesCustomer → list of values matching FileDBchuan columns"""
    from .sales_views import _get_spec_for_customer, _get_ref_price_text

    spec = _get_spec_for_customer(customer)
    ref_price_text = _get_ref_price_text(customer)

    # Lưu ý: Google Sheets phiên bản Tiếng Việt dùng dấu chấm phẩy (;) để ngăn cách tham số hàm
    hyperlinked_name = _build_customer_link_formula(customer)

    row = [
        format_local_datetime(customer.last_contact_at),
        hyperlinked_name,
        _normalize_phone(customer.phone),
        customer.address or '',
        customer.get_source_display() if customer.source else '',
        customer.get_preferred_store_display() if customer.preferred_store else '',
        customer.product_interest_latest or '',
        customer.preferred_storage or '',
        customer.preferred_config or '',
        str(int(customer.budget_min)) if customer.budget_min else '',
        str(int(customer.budget_max)) if customer.budget_max else '',
        customer.get_need_type_latest_display() if customer.need_type_latest else '',
        _format_need_history(customer),
        customer.intent_detail_latest or '',
        _format_need_detail_history(customer),
        str(int(customer.total_spent)) if customer.total_spent else '0',
        format_local_datetime(customer.created_at),
        customer.notes or '',
        customer.preferred_storage or '',
        ref_price_text,
        (spec.man_hinh or '') if spec else '',
        (spec.chip or '') if spec else '',
        (spec.ram or '') if spec else '',
        (spec.rom_specs or '') if spec else '',
        (spec.camera_sau or '') if spec else '',
        (spec.camera_truoc or '') if spec else '',
    ]
    return _sanitize_row_for_gsheet(row)


def _customer_to_compact_row(customer, latest_lead=None):
    compact_name = _build_customer_link_formula(customer)
    store_display = customer.get_preferred_store_display() if customer.preferred_store else ''
    need_display = _compact_need_display(customer, latest_lead)
    detail_display = _compact_need_detail_display(customer, latest_lead, need_display)

    row = [
        format_local_datetime(customer.last_contact_at, fmt='%H:%M'),
        compact_name,
        customer.product_interest_latest or '',
        store_display,
        need_display,
        detail_display,
        _compact_status_display(latest_lead),
    ]
    return _sanitize_row_for_gsheet(row)


def _row_with_activity_dt(row, activity_dt):
    snapshot = list(row or [])
    if len(snapshot) < len(HEADERS):
        snapshot.extend([''] * (len(HEADERS) - len(snapshot)))
    elif len(snapshot) > len(HEADERS):
        snapshot = snapshot[:len(HEADERS)]

    if activity_dt is not None and snapshot:
        snapshot[0] = format_local_datetime(activity_dt)
    return _sanitize_row_for_gsheet(snapshot)


def _get_daily_activity_for_customer(customer, activity_date=None):
    from .sales_models import SalesCustomerDailyActivity

    customer_id = getattr(customer, 'id', None)
    if not customer_id:
        return None

    if activity_date is None:
        activity_dt = _get_daily_activity_dt(customer)
        if activity_dt is None:
            return None
        activity_date = activity_dt.date()

    return (
        SalesCustomerDailyActivity.objects
        .select_related('customer')
        .filter(customer_id=customer_id, activity_date=activity_date)
        .first()
    )


def record_customer_daily_activity(customer, activity_dt=None):
    from .sales_models import SalesCustomerDailyActivity

    customer_id = getattr(customer, 'id', None)
    if not customer_id:
        return None

    localized_activity_dt = activity_dt or _get_daily_activity_dt(customer)
    if localized_activity_dt is None:
        return None

    activity_date = localized_activity_dt.date()
    snapshot = _row_with_activity_dt(_customer_to_row(customer), localized_activity_dt)
    activity, _ = SalesCustomerDailyActivity.objects.update_or_create(
        customer_id=customer_id,
        activity_date=activity_date,
        defaults={
            'activity_at': localized_activity_dt,
            'row_snapshot': snapshot,
        },
    )
    return activity


def record_customer_daily_activity_by_id(customer_id):
    from .sales_models import SalesCustomer

    customer = (
        SalesCustomer.objects
        .filter(pk=customer_id)
        .first()
    )
    if customer is None:
        return None
    return record_customer_daily_activity(customer)


def _daily_activity_to_row(activity):
    snapshot = activity.row_snapshot if isinstance(activity.row_snapshot, list) else []
    if snapshot:
        row = snapshot
    else:
        row = _customer_to_row(activity.customer)
    return _row_with_activity_dt(row, getattr(activity, 'activity_at', None))


def _post_customer_upsert(payload, phone_label='', webapp_url=None):
    normalized_phone = payload.get('phone') or phone_label or ''
    sheet_name = payload.get('sheet_name') or 'KhachHang'

    for attempt in range(1, GSHEET_UPSERT_MAX_ATTEMPTS + 1):
        try:
            result = _post_to_gsheet(
                payload,
                timeout=GSHEET_UPSERT_TIMEOUT_SECONDS,
                webapp_url=webapp_url,
            )
        except requests.exceptions.RequestException as exc:
            is_last_attempt = attempt >= GSHEET_UPSERT_MAX_ATTEMPTS
            logger.warning(
                'GSheet sync transient error for %s [%s] (attempt %s/%s): %s',
                normalized_phone,
                sheet_name,
                attempt,
                GSHEET_UPSERT_MAX_ATTEMPTS,
                exc,
            )
            if is_last_attempt:
                raise
            if GSHEET_UPSERT_RETRY_DELAY_SECONDS:
                time.sleep(GSHEET_UPSERT_RETRY_DELAY_SECONDS)
            continue

        logger.info('GSheet sync [%s]: %s → %s', sheet_name, normalized_phone, result)
        if result.get('ok', False):
            return True

        if attempt >= GSHEET_UPSERT_MAX_ATTEMPTS:
            return False

        logger.warning(
            'GSheet sync returned non-ok for %s [%s] (attempt %s/%s): %s',
            normalized_phone,
            sheet_name,
            attempt,
            GSHEET_UPSERT_MAX_ATTEMPTS,
            result,
        )
        if GSHEET_UPSERT_RETRY_DELAY_SECONDS:
            time.sleep(GSHEET_UPSERT_RETRY_DELAY_SECONDS)

    return False


def _build_daily_customer_payload(customer, daily_activity=None):
    if daily_activity is None:
        daily_activity = _get_daily_activity_for_customer(customer)

    if daily_activity is not None:
        sheet_name = _get_daily_sheet_name_from_value(daily_activity.activity_date)
        row = _daily_activity_to_row(daily_activity)
    else:
        activity_dt = _get_daily_activity_dt(customer)
        sheet_name = _get_daily_sheet_name_from_value(activity_dt)
        row = _row_with_activity_dt(_customer_to_row(customer), activity_dt)

    return {
        'action': 'upsert_daily_customer',
        'phone': _normalize_phone(customer.phone),
        'customer_id': str(customer.id),
        'headers': HEADERS,
        'summary_sheet_name': GSHEET_DAILY_SUMMARY_SHEET_NAME,
        'sheet_name': sheet_name,
        'phone_column_index': GSHEET_PHONE_COLUMN_INDEX,
        'row': row,
        'group_by': GSHEET_DAILY_GROUP_BY,
    }


def _sync_full_sheet(sheet_name, headers, rows, timeout=60):
    payload = {
        'action': 'sync_all',
        'headers': headers,
        'rows': rows,
        'sheet_name': sheet_name,
    }
    result = _post_to_gsheet(payload, timeout=timeout)
    logger.info('GSheet full sync [%s]: %s rows → %s', sheet_name, len(rows), result)
    if result.get('ok'):
        result['rows'] = len(rows)
    return result


def sync_customer_to_sheet(customer):
    """
    Đồng bộ 1 KH lên Google Sheet (upsert by phone).
    Gọi hàm này sau khi SalesCustomer.save().
    """
    if not GSHEET_WEBAPP_URL:
        logger.debug('GSHEET_WEBAPP_URL not configured, skip sync')
        return False

    try:
        normalized_phone = _normalize_phone(customer.phone)
        latest_lead = _get_latest_leads_by_customer_ids([customer.id]).get(str(customer.id))
        compact_day_name = _get_compact_sheet_day_name(customer)
        compact_sheet_name = _get_compact_sheet_name(compact_day_name)
        targets = [
            {
                'sheet_name': 'KhachHang',
                'headers': HEADERS,
                'row': _customer_to_row(customer),
            },
            {
                'sheet_name': compact_sheet_name,
                'headers': COMPACT_HEADERS,
                'row': _customer_to_compact_row(customer, latest_lead=latest_lead),
            },
        ]
        if compact_day_name == _get_current_daily_sheet_name():
            targets.append(
                {
                    'sheet_name': GSHEET_COMPACT_SHEET_NAME,
                    'headers': COMPACT_HEADERS,
                    'row': _customer_to_compact_row(customer, latest_lead=latest_lead),
                }
            )

        overall_ok = True
        for target in targets:
            payload = {
                'action': 'upsert',
                'phone': normalized_phone,
                'customer_id': str(customer.id),
                'row': target['row'],
                'headers': target['headers'],
                'sheet_name': target['sheet_name'],
            }
            target_ok = _post_customer_upsert(payload, phone_label=normalized_phone)
            overall_ok = overall_ok and target_ok

        if GSHEET_DAILY_WEBAPP_URL:
            daily_activity = record_customer_daily_activity(customer)
            daily_payload = _build_daily_customer_payload(customer, daily_activity=daily_activity)
            daily_ok = _post_customer_upsert(
                daily_payload,
                phone_label=normalized_phone,
                webapp_url=GSHEET_DAILY_WEBAPP_URL,
            )
            overall_ok = overall_ok and daily_ok
        return overall_ok
    except Exception as e:
        logger.error(f'GSheet sync error for {customer.phone}: {e}')
        return False


def sync_all_customers_to_sheet():
    """
    Đồng bộ TOÀN BỘ KH lên Google Sheet (clear & rewrite).
    Dùng cho sync ban đầu hoặc nút "Sync tất cả".
    """
    if not GSHEET_WEBAPP_URL:
        logger.warning('GSHEET_WEBAPP_URL not configured')
        return {'ok': False, 'error': 'URL not configured'}

    from django.db.models import F
    from .sales_models import SalesCustomer

    customers = SalesCustomer.objects.all().order_by(
        F('last_contact_at').desc(nulls_last=True),
        F('updated_at').desc(nulls_last=True),
        'phone',
    )
    customers = list(customers)
    latest_leads = _get_latest_leads_by_customer_ids([customer.id for customer in customers])
    rows = [_customer_to_row(c) for c in customers]
    compact_rows_by_day = {}
    for customer in customers:
        day_name = _get_compact_sheet_day_name(customer)
        compact_rows_by_day.setdefault(day_name, []).append(
            _customer_to_compact_row(customer, latest_lead=latest_leads.get(str(customer.id)))
        )
    current_day_name = _get_current_daily_sheet_name()
    compact_today_rows = compact_rows_by_day.get(current_day_name, [])

    try:
        master_result = _sync_full_sheet('KhachHang', HEADERS, rows, timeout=60)
        compact_today_result = _sync_full_sheet(
            GSHEET_COMPACT_SHEET_NAME,
            COMPACT_HEADERS,
            compact_today_rows,
            timeout=60,
        )
        compact_daily_results = []
        compact_sheet_names = []
        for day_name in _sort_daily_sheet_names(compact_rows_by_day.keys(), reverse=True):
            sheet_name = _get_compact_sheet_name(day_name)
            compact_sheet_names.append(sheet_name)
            compact_daily_results.append(
                _sync_full_sheet(
                    sheet_name,
                    COMPACT_HEADERS,
                    compact_rows_by_day.get(day_name, []),
                    timeout=60,
                )
            )
        compact_ok = compact_today_result.get('ok', False) and all(
            result.get('ok', False) for result in compact_daily_results
        )
        return {
            'ok': bool(master_result.get('ok')) and bool(compact_ok),
            'action': 'sync_all',
            'sheetName': 'KhachHang',
            'rows': len(rows),
            'lastRow': master_result.get('lastRow'),
            'lastColumn': master_result.get('lastColumn'),
            'compact_sheet_name': GSHEET_COMPACT_SHEET_NAME,
            'compact_rows': len(compact_today_rows),
            'compact_ok': bool(compact_ok),
            'compact_result': compact_today_result,
            'compact_daily_sheet_names': compact_sheet_names,
            'compact_daily_results': compact_daily_results,
            'master_result': master_result,
            'error': (
                master_result.get('error')
                or compact_today_result.get('error')
                or next(
                    (result.get('error', '') for result in compact_daily_results if not result.get('ok')),
                    '',
                )
                or ''
            ),
        }
    except Exception as e:
        logger.error(f'GSheet full sync error: {e}')
        return {'ok': False, 'error': str(e)}


def sync_all_customers_to_daily_sheet(include_missing_backfill=True, full_refresh=False):
    """
    Đồng bộ file daily workbook.

    - `full_refresh=True`: rebuild toàn bộ workbook theo lịch sử hoạt động từng ngày
      và xoá các tab ngày cũ không còn dữ liệu.
    - `full_refresh=False`: refresh các tab hiện tại/dirty để giữ auto-sync nhẹ.
    """
    if not GSHEET_DAILY_WEBAPP_URL:
        logger.info('GSHEET_DAILY_WEBAPP_URL not configured, skip daily workbook sync')
        return {
            'ok': True,
            'skipped': True,
            'configured': False,
            'message': 'Daily Google Sheet chưa cấu hình URL',
            'rows': 0,
            'daily_sheets': 0,
        }

    from django.db.models import F
    from .sales_models import SalesCustomer, SalesCustomerDailyActivity

    target_sheet_name = _get_current_daily_sheet_name()
    customers = SalesCustomer.objects.all().order_by(
        F('last_contact_at').desc(nulls_last=True),
        F('updated_at').desc(nulls_last=True),
        'phone',
    )
    customers = list(customers)
    activities = list(
        SalesCustomerDailyActivity.objects
        .select_related('customer')
        .order_by('-activity_date', '-activity_at', 'customer__phone')
    )
    last_successful_daily_sync_at = _get_last_successful_daily_sync_at()
    existing_sheet_names = _get_existing_daily_sheet_names()
    grouped_rows = {}
    dirty_sheet_names = set()
    summary_rows = [_customer_to_row(customer) for customer in customers]

    for activity in activities:
        sheet_name = _get_daily_sheet_name_from_value(activity.activity_date)
        grouped_rows.setdefault(sheet_name, []).append(_daily_activity_to_row(activity))

        updated_at = (
            getattr(activity, 'updated_at', None)
            or getattr(activity, 'activity_at', None)
            or getattr(activity, 'created_at', None)
        )
        if last_successful_daily_sync_at is None or (updated_at and updated_at >= last_successful_daily_sync_at):
            dirty_sheet_names.add(sheet_name)

    total_daily_rows = sum(len(rows) for rows in grouped_rows.values())

    if full_refresh:
        sheet_names = _sort_daily_sheet_names(grouped_rows.keys(), reverse=True)
        payload = {
            'action': 'sync_daily_workbook',
            'headers': HEADERS,
            'summary_sheet_name': GSHEET_DAILY_SUMMARY_SHEET_NAME,
            'summary_rows': summary_rows,
            'daily_sheets': [
                {
                    'sheet_name': sheet_name,
                    'rows': grouped_rows.get(sheet_name, []),
                }
                for sheet_name in sheet_names
            ],
            'group_by': GSHEET_DAILY_GROUP_BY,
        }

        try:
            result = _post_to_gsheet(
                payload,
                timeout=GSHEET_DAILY_FULL_SYNC_TIMEOUT_SECONDS,
                webapp_url=GSHEET_DAILY_WEBAPP_URL,
            )
            logger.info(
                'GSheet daily workbook full sync: %s tab / %s rows → %s',
                len(sheet_names),
                total_daily_rows,
                result,
            )
            if not result.get('ok'):
                return {
                    'ok': False,
                    'error': result.get('error', 'Unknown error'),
                    'sheet_name': target_sheet_name,
                    'sheet_names': sheet_names,
                    'rows': total_daily_rows,
                    'daily_sheets': len(sheet_names),
                }

            message = (
                f'Daily full sync {len(sheet_names)} tab: '
                f'{", ".join(sheet_names) if sheet_names else "không có tab ngày"} / {total_daily_rows} dòng ngày'
            )
            return {
                'ok': True,
                'action': 'sync_daily_workbook',
                'sheet_name': target_sheet_name,
                'sheet_names': sheet_names,
                'rows': total_daily_rows,
                'daily_sheets': len(sheet_names),
                'message': message,
            }
        except Exception as e:
            logger.error(f'GSheet daily workbook full sync error: {e}')
            return {
                'ok': False,
                'error': str(e),
                'sheet_name': target_sheet_name,
                'sheet_names': sheet_names,
                'rows': total_daily_rows,
                'daily_sheets': len(sheet_names),
            }

    sheet_names_to_sync = _select_daily_sheet_names_to_sync(
        available_sheet_names=grouped_rows.keys(),
        existing_sheet_names=existing_sheet_names,
        dirty_sheet_names=dirty_sheet_names,
        target_sheet_name=target_sheet_name,
        include_missing_backfill=include_missing_backfill,
    )

    if not sheet_names_to_sync:
        sheet_names_to_sync = [target_sheet_name]

    synced_sheet_names = []
    failed_sheets = []
    total_rows = 0

    try:
        for sheet_name in sheet_names_to_sync:
            rows = grouped_rows.get(sheet_name, [])
            payload = {
                'action': 'sync_daily_sheet',
                'headers': HEADERS,
                'sheet_name': sheet_name,
                'rows': rows,
                'group_by': GSHEET_DAILY_GROUP_BY,
            }
            result = _post_to_gsheet(payload, timeout=60, webapp_url=GSHEET_DAILY_WEBAPP_URL)
            logger.info(
                'GSheet daily sheet sync: %s / %s rows → %s',
                sheet_name,
                len(rows),
                result,
            )
            if result.get('ok'):
                synced_sheet_names.append(sheet_name)
                total_rows += len(rows)
            else:
                failed_sheets.append({
                    'sheet_name': sheet_name,
                    'rows': len(rows),
                    'error': result.get('error', 'Unknown error'),
                })

        if failed_sheets:
            error_text = '; '.join(
                f'{item["sheet_name"]}: {item["error"]}'
                for item in failed_sheets
            )
            return {
                'ok': False,
                'error': error_text,
                'rows': total_rows,
                'daily_sheets': len(synced_sheet_names),
                'sheet_name': target_sheet_name,
                'sheet_names': synced_sheet_names,
                'failed_sheets': failed_sheets,
            }

        message = (
            f'Daily sync {len(synced_sheet_names)} tab: '
            f'{", ".join(synced_sheet_names)} / {total_rows} dòng ngày'
        )
        return {
            'ok': True,
            'action': 'sync_daily_sheet',
            'sheet_name': target_sheet_name,
            'sheet_names': synced_sheet_names,
            'rows': total_rows,
            'daily_sheets': len(synced_sheet_names),
            'message': message,
        }
    except Exception as e:
        logger.error(f'GSheet daily workbook sync error: {e}')
        return {
            'ok': False,
            'error': str(e),
            'rows': total_rows,
            'daily_sheets': len(synced_sheet_names),
            'sheet_name': target_sheet_name,
            'sheet_names': synced_sheet_names,
        }


def _queued_sync_response(scope, status):
    return {
        'ok': True,
        'started': False,
        'running': True,
        'scope': scope,
        'message': status.get('message', f'{_scope_label(scope)} đang chạy'),
        'status': status,
    }


def sync_all_customers_to_sheet_targets():
    """
    Sync tuần tự:
    - File master hiện tại
    - File daily workbook rebuild toàn bộ theo lịch sử hoạt động từng ngày
    """
    master_result = sync_all_customers_to_sheet()
    daily_result = sync_all_customers_to_daily_sheet(
        include_missing_backfill=True,
        full_refresh=True,
    )

    master_ok = bool(master_result.get('ok'))
    daily_ok = bool(daily_result.get('ok'))
    daily_skipped = bool(daily_result.get('skipped'))

    overall_ok = master_ok and (daily_ok or daily_skipped)

    messages = []
    if master_ok:
        messages.append(f'Master: {master_result.get("rows", 0)} KH')
    else:
        messages.append(f'Master lỗi: {master_result.get("error", "Unknown error")}')

    if daily_skipped:
        messages.append(daily_result.get('message', 'Daily workbook chưa cấu hình'))
    elif daily_ok:
        daily_sheet_names = daily_result.get('sheet_names') or []
        if len(daily_sheet_names) > 1:
            preview = ', '.join(daily_sheet_names[:3])
            if len(daily_sheet_names) > 3:
                preview = f'{preview}, ...'
            messages.append(
                f'Daily: {daily_result.get("daily_sheets", len(daily_sheet_names))} tab ({preview}) / {daily_result.get("rows", 0)} dòng ngày'
            )
        else:
            messages.append(
                f'Daily: {daily_result.get("sheet_name", "sheet hôm nay")} / {daily_result.get("rows", 0)} dòng ngày'
            )
    else:
        messages.append(f'Daily lỗi: {daily_result.get("error", "Unknown error")}')

    return {
        'ok': overall_ok,
        'master': master_result,
        'daily': daily_result,
        'message': ' | '.join(messages),
        'rows': master_result.get('rows', 0),
    }


def sync_recent_customers_to_sheet(window_minutes=15):
    """Sync recently active customers to the master/compact/daily sheets."""
    if not GSHEET_WEBAPP_URL:
        logger.debug('GSHEET_WEBAPP_URL not configured, skip recent sync')
        return {'ok': True, 'skipped': True, 'configured': False, 'synced': 0}

    from datetime import timedelta
    from django.db.models import F, Q
    from .sales_models import SalesCustomer

    time_threshold = timezone.now() - timedelta(minutes=window_minutes)
    recent_customers = (
        SalesCustomer.objects
        .filter(Q(updated_at__gte=time_threshold) | Q(last_contact_at__gte=time_threshold))
        .order_by(
            F('last_contact_at').asc(nulls_last=True),
            F('updated_at').asc(nulls_last=True),
            'phone',
        )
    )

    synced = 0
    failed = 0
    for customer in recent_customers:
        if sync_customer_to_sheet(customer):
            synced += 1
        else:
            failed += 1

    result = {
        'ok': failed == 0,
        'window_minutes': window_minutes,
        'synced': synced,
        'failed': failed,
    }
    logger.info(
        'GSheet recent sync finished: window=%s synced=%s failed=%s',
        window_minutes,
        synced,
        failed,
    )
    return result


def _run_sync_job(scope, job_id, task_id='', include_missing_backfill=True):
    started_at = _sync_now()
    sheet_name = _get_current_daily_sheet_name() if scope in {'daily', 'targets'} else ''

    running_payload = {
        'job_id': job_id,
        'task_id': task_id,
        'started_at': started_at,
        'message': f'{_scope_label(scope)} đang chạy nền',
    }
    if sheet_name:
        running_payload['sheet_name'] = sheet_name
    _update_sync_status(scope, 'running', **running_payload)

    try:
        if scope == 'master':
            result = sync_all_customers_to_sheet()
        elif scope == 'daily':
            result = sync_all_customers_to_daily_sheet(
                include_missing_backfill=include_missing_backfill,
                full_refresh=include_missing_backfill,
            )
        elif scope == 'targets':
            result = sync_all_customers_to_sheet_targets()
        else:
            raise ValueError(f'Unsupported gsheet sync scope: {scope}')

        if result.get('ok'):
            message = result.get('message') or f'{_scope_label(scope)} sync hoàn tất'
            completed_payload = {
                'ok': True,
                'job_id': job_id,
                'task_id': task_id,
                'started_at': started_at,
                'finished_at': _sync_now(),
                'message': message,
                'result': result,
            }
            if result.get('sheet_name'):
                completed_payload['sheet_name'] = result.get('sheet_name')
            _update_sync_status(scope, 'completed', **completed_payload)
        else:
            failed_payload = {
                'ok': False,
                'job_id': job_id,
                'task_id': task_id,
                'started_at': started_at,
                'finished_at': _sync_now(),
                'message': result.get('error') or result.get('message') or f'{_scope_label(scope)} sync thất bại',
                'result': result,
            }
            if result.get('sheet_name'):
                failed_payload['sheet_name'] = result.get('sheet_name')
            _update_sync_status(scope, 'failed', **failed_payload)
        return result
    except Exception as exc:
        logger.exception('Google Sheet sync background job failed: scope=%s job_id=%s', scope, job_id)
        result = {'ok': False, 'error': str(exc)}
        failed_payload = {
            'ok': False,
            'job_id': job_id,
            'task_id': task_id,
            'started_at': started_at,
            'finished_at': _sync_now(),
            'message': str(exc),
            'result': result,
        }
        if sheet_name:
            failed_payload['sheet_name'] = sheet_name
        _update_sync_status(scope, 'failed', **failed_payload)
        return result
    finally:
        _release_lock(scope)


def _enqueue_sync_job(scope, include_missing_backfill=True):
    job_id = uuid.uuid4().hex
    _clear_stale_lock(scope)
    current_status = get_sync_status(scope)
    if current_status.get('state') in {'queued', 'running'} and _lock_file(scope).exists():
        return _queued_sync_response(scope, current_status)

    if not _try_acquire_lock(scope, job_id):
        return _queued_sync_response(scope, get_sync_status(scope))

    _update_sync_status(
        scope,
        'queued',
        ok=True,
        job_id=job_id,
        started_at=_sync_now(),
        message=f'Đã xếp hàng {_scope_label(scope)}',
    )

    from .tasks import run_gsheet_sync_job_task

    try:
        async_result = run_gsheet_sync_job_task.apply_async(
            args=[scope, job_id],
            kwargs={'include_missing_backfill': include_missing_backfill},
            queue=GSHEET_SYNC_QUEUE,
            soft_time_limit=GSHEET_SYNC_TASK_SOFT_TIME_LIMIT,
            time_limit=GSHEET_SYNC_TASK_TIME_LIMIT,
        )
    except Exception as exc:
        logger.exception('Failed to enqueue Google Sheet sync job: scope=%s', scope)
        _release_lock(scope)
        _update_sync_status(
            scope,
            'failed',
            ok=False,
            job_id=job_id,
            started_at=_sync_now(),
            finished_at=_sync_now(),
            message=f'Không thể đẩy {_scope_label(scope)} vào worker: {exc}',
            result={'ok': False, 'error': str(exc)},
        )
        return {
            'ok': False,
            'started': False,
            'scope': scope,
            'error': str(exc),
            'message': f'Không thể đẩy {_scope_label(scope)} vào worker',
        }

    return {
        'ok': True,
        'started': True,
        'scope': scope,
        'job_id': job_id,
        'task_id': async_result.id,
        'sheet_name': _get_current_daily_sheet_name() if scope in {'daily', 'targets'} else '',
        'message': f'Đã đưa {_scope_label(scope)} vào worker riêng',
    }


def start_master_sync_background():
    return _enqueue_sync_job('master')


def start_daily_sync_background(include_missing_backfill=True):
    if not GSHEET_DAILY_WEBAPP_URL:
        result = {
            'ok': True,
            'started': False,
            'skipped': True,
            'configured': False,
            'message': 'Daily Google Sheet chưa cấu hình URL',
        }
        _update_sync_status('daily', 'skipped', **result)
        return result
    return _enqueue_sync_job(
        'daily',
        include_missing_backfill=include_missing_backfill,
    )


def start_sheet_targets_background():
    return _enqueue_sync_job('targets')


def enqueue_customer_sync(customer_id):
    """Queue a single-customer upsert onto the dedicated Google Sheet worker."""
    if not GSHEET_WEBAPP_URL:
        logger.debug('GSHEET_WEBAPP_URL not configured, skip enqueue customer sync')
        return False

    from .tasks import sync_sales_customer_to_gsheet_task

    try:
        sync_sales_customer_to_gsheet_task.apply_async(
            args=[str(customer_id)],
            queue=GSHEET_REALTIME_SYNC_QUEUE,
        )
    except Exception:
        logger.exception('Failed to enqueue Google Sheet customer sync: customer_id=%s', customer_id)
        return False
    return True


def enqueue_recent_customers_sync(window_minutes=15):
    """Queue a recent-customer safety sync onto the dedicated Google Sheet worker."""
    if not GSHEET_WEBAPP_URL:
        logger.debug('GSHEET_WEBAPP_URL not configured, skip enqueue recent sync')
        return False

    from .tasks import sync_recent_sales_customers_to_gsheet_task

    try:
        sync_recent_sales_customers_to_gsheet_task.apply_async(
            args=[int(window_minutes)],
            queue=GSHEET_SYNC_QUEUE,
        )
    except Exception:
        logger.exception(
            'Failed to enqueue Google Sheet recent sync: window_minutes=%s',
            window_minutes,
        )
        return False
    return True
