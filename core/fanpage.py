"""
Đăng bài lên Fanpage của ARARBOT: soạn nháp từ bài hướng dẫn, người duyệt, Facebook đăng.

Ba quyết định thiết kế:

* Nháp lấy nguyên văn từ ``core/articles/*.json`` — nội dung đã được người viết
  và duyệt khi lên website. Không sinh thêm chữ mới, nên không có đường nào để
  một câu chưa kiểm chứng lọt lên trang chính của công ty.
* Không bài nào được gửi đi khi chưa có người bấm duyệt trong admin.
* Lịch đăng giao cho Facebook (``published=false`` + ``scheduled_publish_time``):
  không cần celery beat, và bài đã hẹn hiện trong Meta Business Suite để xem,
  sửa hoặc huỷ ở phía Facebook.

Token là của System User (``META_PAGE_TOKEN``); mỗi lần gọi đổi sang page access
token bằng ``GET /{page_id}?fields=access_token`` vì endpoint feed đòi token trang.
"""
import logging
from datetime import datetime, time as dt_time, timedelta
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

import requests
from django.conf import settings
from django.urls import reverse
from django.utils import timezone

from .article_pages import articles

logger = logging.getLogger(__name__)

TIMEOUT_SECONDS = 15
# Facebook đòi giờ hẹn cách lúc gọi ít nhất 10 phút; chừa thêm cho chắc.
MIN_LEAD = timedelta(minutes=20)
# Và không quá xa: giữ dưới mốc 30 ngày.
MAX_LEAD = timedelta(days=29)


class FanpageError(Exception):
    """Lỗi khi gọi Facebook — thông điệp đủ rõ để hiện thẳng trong admin."""


def is_configured():
    return bool(getattr(settings, 'META_PAGE_ID', '') and getattr(settings, 'META_PAGE_TOKEN', ''))


# --------------------------------------------------------------------------
# Soạn nháp
# --------------------------------------------------------------------------

def _site_base():
    host = (getattr(settings, 'SEO_CANONICAL_HOST', '') or 'https://asa.arar.vn').rstrip('/')
    return host if host.startswith(('http://', 'https://')) else f'https://{host}'


def article_link(slug):
    """Link bài có UTM, để lead đến từ Fanpage tách được khỏi quảng cáo và SEO."""
    query = urlencode({
        'utm_source': 'facebook',
        'utm_medium': 'social',
        'utm_campaign': 'fanpage',
        'utm_content': slug,
    })
    return f"{_site_base()}{reverse('article_detail', args=[slug])}?{query}"


def tag_link(link, post_id):
    """Gắn UTM cho link về chính site trong bài tự viết; link ra ngoài giữ nguyên.

    Link đã có utm_* thì tôn trọng, không ghi đè: người viết có thể chủ đích đặt
    campaign riêng.
    """
    link = (link or '').strip()
    if not link:
        return ''
    parsed = urlparse(link)
    if parsed.netloc != urlparse(_site_base()).netloc:
        return link
    query = dict(parse_qsl(parsed.query))
    if any(key.startswith('utm_') for key in query):
        return link
    query.update({
        'utm_source': 'facebook',
        'utm_medium': 'social',
        'utm_campaign': 'fanpage',
        'utm_content': f'post-{post_id}',
    })
    return urlunparse(parsed._replace(query=urlencode(query)))


def _first_sentence(text, limit=160):
    text = ' '.join(str(text or '').split())
    for mark in ('. ', '? ', '! '):
        cut = text.find(mark)
        if 0 < cut < limit:
            return text[:cut + 1]
    return text if len(text) <= limit else text[:limit].rsplit(' ', 1)[0] + '…'


def _key_points(article, count=3):
    """Vài ý chính lấy từ khối list/steps đầu tiên của bài."""
    for block in article['blocks']:
        items = block.get('items') if block['type'] in ('list', 'steps') else None
        if items and all(isinstance(item, str) for item in items):
            return [_first_sentence(item, 120) for item in items[:count]]
    return []


def article_share_message(article):
    lines = [article['title'].upper(), '', article['lead']]
    points = _key_points(article)
    if points:
        lines += [''] + [f'✅ {point}' for point in points]
    lines += ['', 'Đọc bài đầy đủ ở link bên dưới 👇', '', '#ARARBOT #chatbot #banhangonline']
    return '\n'.join(lines)


def tip_messages(article):
    """Mẹo ngắn: mỗi khối callout hoặc mẫu tin nhắn trong bài thành một bài đăng.

    Trả về [(source_key, message)]. Đầu mục lấy từ tiêu đề h2/h3 đứng trước khối,
    nên mẹo vẫn có ngữ cảnh khi đứng riêng.
    """
    tips = []
    heading = ''
    for index, block in enumerate(article['blocks']):
        kind = block['type']
        if kind in ('h2', 'h3'):
            heading = block.get('text', '')
            continue
        if kind == 'callout' and block.get('text'):
            body = [f'💡 {heading.upper()}' if heading else '💡 MẸO BÁN HÀNG QUA TIN NHẮN', '', block['text']]
        elif kind == 'template' and block.get('text'):
            body = [f"📝 MẪU TIN NHẮN: {block.get('title') or heading}".upper(), '', f"“{block['text']}”"]
            if block.get('note'):
                body += ['', block['note']]
        else:
            continue
        body += ['', f'Trích từ hướng dẫn “{article["title"]}” của ARARBOT.', '', '#ARARBOT #meobanhang']
        tips.append((f"tip:{article['slug']}:{index}", '\n'.join(body)))
    return tips


def create_drafts(limit=6):
    """Soạn tối đa ``limit`` nháp mới, ưu tiên chia sẻ bài chưa từng đăng.

    Xen kẽ: mỗi bài hướng dẫn chưa chia sẻ trước, sau đó lần lượt mẹo của từng bài
    để Fanpage không đăng liền ba mẹo từ cùng một bài.
    """
    from .models import FanpagePost

    used = set(FanpagePost.objects.values_list('source_key', flat=True))
    candidates = []
    for article in articles():
        key = f"article:{article['slug']}"
        if key not in used:
            candidates.append(('article', key, article_share_message(article), article_link(article['slug'])))

    tip_lists = [[t for t in tip_messages(a) if t[0] not in used] for a in articles()]
    while any(tip_lists):
        for tips in tip_lists:
            if tips:
                key, message = tips.pop(0)
                candidates.append(('tip', key, message, ''))

    created = []
    for kind, key, message, link in candidates[:limit]:
        created.append(FanpagePost.objects.create(kind=kind, source_key=key, message=message, link=link))
    return created


# --------------------------------------------------------------------------
# Lịch đăng
# --------------------------------------------------------------------------

def _slot_weekdays():
    raw = getattr(settings, 'FANPAGE_POST_WEEKDAYS', '0,2,4')
    days = sorted({int(d) for d in str(raw).split(',') if d.strip().isdigit() and 0 <= int(d) <= 6})
    return days or [0, 2, 4]


def _slot_time():
    raw = str(getattr(settings, 'FANPAGE_POST_TIME', '20:00'))
    try:
        hour, minute = (int(part) for part in raw.split(':', 1))
        return dt_time(hour, minute)
    except ValueError:
        return dt_time(20, 0)


def next_free_slot(now=None):
    """Khung giờ đăng kế tiếp chưa có bài nào hẹn (mặc định T2/T4/T6 lúc 20:00 giờ VN)."""
    from .models import FanpagePost

    now = now or timezone.now()
    taken = set(
        FanpagePost.objects.filter(status='scheduled', scheduled_for__isnull=False)
        .values_list('scheduled_for', flat=True)
    )
    tz = timezone.get_current_timezone()
    weekdays, at = _slot_weekdays(), _slot_time()
    day = timezone.localtime(now, tz).date()
    for offset in range(60):
        candidate_day = day + timedelta(days=offset)
        if candidate_day.weekday() not in weekdays:
            continue
        slot = timezone.make_aware(datetime.combine(candidate_day, at), tz)
        if slot - now < MIN_LEAD:
            continue
        if slot - now > MAX_LEAD:
            break
        if slot not in taken:
            return slot
    raise FanpageError('Lịch 4 tuần tới đã kín. Đợi bớt bài đã hẹn rồi duyệt tiếp.')


# --------------------------------------------------------------------------
# Graph API
# --------------------------------------------------------------------------

def _graph_url(path):
    version = getattr(settings, 'META_GRAPH_API_VERSION', 'v25.0')
    return f'https://graph.facebook.com/{version}/{path}'


def _call(method, path, token, **params):
    params['access_token'] = token
    try:
        if method == 'GET':
            response = requests.get(_graph_url(path), params=params, timeout=TIMEOUT_SECONDS)
        else:
            response = requests.request(method, _graph_url(path), data=params, timeout=TIMEOUT_SECONDS)
    except requests.RequestException as exc:
        raise FanpageError(f'Không kết nối được Facebook ({exc.__class__.__name__}).') from exc
    try:
        data = response.json()
    except ValueError:
        data = {}
    if response.status_code != 200 or 'error' in data:
        message = (data.get('error') or {}).get('message') or f'HTTP {response.status_code}'
        raise FanpageError(f'Facebook từ chối: {message}')
    return data


def _page_token():
    if not is_configured():
        raise FanpageError('Chưa cấu hình META_PAGE_ID / META_PAGE_TOKEN trong .env.asa.')
    data = _call('GET', settings.META_PAGE_ID, settings.META_PAGE_TOKEN, fields='access_token')
    token = data.get('access_token')
    if not token:
        raise FanpageError('System User chưa được gán Fanpage này (không lấy được page token).')
    return token


def validate_time(at, now=None):
    """Giờ đăng người dùng tự chọn phải nằm trong cửa sổ Facebook cho phép."""
    now = now or timezone.now()
    if at - now < MIN_LEAD:
        raise FanpageError('Giờ đăng phải cách hiện tại ít nhất 20 phút.')
    if at - now > MAX_LEAD:
        raise FanpageError('Facebook chỉ cho hẹn trong vòng 29 ngày tới.')
    return at


def schedule(post, user=None, now=None, at=None):
    """Gửi một nháp lên Facebook ở chế độ hẹn giờ. Trả về giờ đã hẹn.

    ``at`` trống thì lấy khung trống kế tiếp (T2/T4/T6 20:00); có ``at`` thì
    dùng đúng giờ đó, kể cả khi trùng giờ một bài khác — người duyệt chủ đích.
    """
    if post.status not in ('draft', 'failed'):
        raise FanpageError('Chỉ hẹn giờ được bài đang ở trạng thái nháp hoặc lỗi.')
    if not post.message.strip():
        raise FanpageError('Bài trống nội dung.')

    slot = validate_time(at, now) if at else next_free_slot(now)
    params = {
        'message': post.message,
        'published': 'false',
        'scheduled_publish_time': int(slot.timestamp()),
    }
    if post.link:
        params['link'] = post.link

    try:
        data = _call('POST', f'{settings.META_PAGE_ID}/feed', _page_token(), **params)
    except FanpageError as exc:
        post.status = 'failed'
        post.error = str(exc)
        post.save(update_fields=['status', 'error', 'updated_at'])
        raise

    post.status = 'scheduled'
    post.scheduled_for = slot
    post.fb_post_id = data.get('id', '')
    post.error = ''
    post.approved_by = user if getattr(user, 'is_authenticated', False) else None
    post.save(update_fields=['status', 'scheduled_for', 'fb_post_id', 'error', 'approved_by', 'updated_at'])
    logger.info('Fanpage: đã hẹn bài id=%s lúc %s fb=%s', post.pk, slot.isoformat(), post.fb_post_id)
    return slot


def publish_now(post, user=None):
    """Đăng ngay lên Fanpage (bỏ qua lịch). Bài đang hẹn giờ thì huỷ bản hẹn trước rồi đăng.

    Không đăng lại bài đã đăng; lỗi ở bước đăng thì bài thành 'failed' kèm lý do.
    """
    if post.status not in ('draft', 'failed', 'scheduled'):
        raise FanpageError('Bài này đã đăng hoặc đã bị bỏ.')
    if not post.message.strip():
        raise FanpageError('Bài trống nội dung.')

    token = _page_token()
    if post.status == 'scheduled' and post.fb_post_id:
        # Facebook không cho đổi bài hẹn giờ thành bài đăng ngay một cách đáng tin
        # trên mọi loại bài, nên xoá bản hẹn rồi đăng mới — tránh lên hai lần.
        _call('DELETE', post.fb_post_id, token)
        post.fb_post_id = ''

    params = {'message': post.message}
    if post.link:
        params['link'] = post.link
    try:
        data = _call('POST', f'{settings.META_PAGE_ID}/feed', token, **params)
    except FanpageError as exc:
        post.status = 'failed'
        post.error = str(exc)
        post.scheduled_for = None
        post.save(update_fields=['status', 'error', 'scheduled_for', 'fb_post_id', 'updated_at'])
        raise

    post.status = 'published'
    post.fb_post_id = data.get('id', '')
    post.published_at = timezone.now()
    post.scheduled_for = None
    post.error = ''
    post.approved_by = user if getattr(user, 'is_authenticated', False) else post.approved_by
    try:
        info = _call('GET', post.fb_post_id, token, fields='permalink_url')
        post.permalink = str(info.get('permalink_url') or '')[:500]
    except FanpageError:
        post.permalink = ''
    post.save(update_fields=[
        'status', 'fb_post_id', 'published_at', 'scheduled_for', 'error', 'approved_by', 'permalink', 'updated_at',
    ])
    logger.info('Fanpage: đã đăng ngay bài id=%s fb=%s', post.pk, post.fb_post_id)
    return post


def cancel(post):
    """Huỷ bài đã hẹn trên Facebook và đưa về nháp để sửa hoặc duyệt lại."""
    if post.status != 'scheduled':
        raise FanpageError('Chỉ huỷ được bài đang hẹn giờ.')
    if post.fb_post_id:
        _call('DELETE', post.fb_post_id, _page_token())
    post.status = 'draft'
    post.scheduled_for = None
    post.fb_post_id = ''
    post.save(update_fields=['status', 'scheduled_for', 'fb_post_id', 'updated_at'])


def sync(post):
    """Hỏi Facebook bài đã hẹn đã lên chưa. Trả về True nếu đã đăng."""
    if post.status != 'scheduled' or not post.fb_post_id:
        return False
    data = _call('GET', post.fb_post_id, _page_token(), fields='is_published,permalink_url')
    if not data.get('is_published'):
        return False
    post.status = 'published'
    post.published_at = post.scheduled_for or timezone.now()
    post.permalink = data.get('permalink_url', '')[:500]
    post.save(update_fields=['status', 'published_at', 'permalink', 'updated_at'])
    return True


def refresh_stats(post):
    """Lượt cảm xúc, bình luận, chia sẻ của bài đã đăng (cần pages_read_engagement).

    Lượt tiếp cận (reach) cần thêm quyền read_insights nên chưa lấy ở đây.
    """
    if post.status != 'published' or not post.fb_post_id:
        raise FanpageError('Chỉ xem được số liệu của bài đã đăng.')
    data = _call(
        'GET', post.fb_post_id, _page_token(),
        fields='reactions.summary(true).limit(0),comments.summary(true).limit(0),shares',
    )
    post.stats = {
        'reactions': ((data.get('reactions') or {}).get('summary') or {}).get('total_count', 0),
        'comments': ((data.get('comments') or {}).get('summary') or {}).get('total_count', 0),
        'shares': (data.get('shares') or {}).get('count', 0),
    }
    post.stats_updated_at = timezone.now()
    post.save(update_fields=['stats', 'stats_updated_at', 'updated_at'])
    return post.stats


def lead_counts(posts):
    """Số lead website mang đúng utm_content của từng bài: {post_id: số lead}."""
    from django.db.models import Count

    from .models import MarketingLead

    keys = {post.pk: post.utm_content for post in posts if post.utm_content}
    if not keys:
        return {}
    rows = dict(
        MarketingLead.objects.filter(
            utm_source='facebook', utm_medium='social', utm_content__in=set(keys.values()),
        ).values_list('utm_content').annotate(total=Count('id'))
    )
    return {pk: rows.get(key, 0) for pk, key in keys.items()}


def sync_due(now=None):
    """Đồng bộ các bài đã quá giờ hẹn. Lỗi mạng chỉ ghi log: dùng khi mở trang admin."""
    from .models import FanpagePost

    now = now or timezone.now()
    due = FanpagePost.objects.filter(status='scheduled', scheduled_for__lte=now)[:20]
    for post in due:
        try:
            sync(post)
        except FanpageError as exc:
            logger.warning('Fanpage: không đồng bộ được bài id=%s: %s', post.pk, exc)
