"""
Trang `/marketing/`: một chỗ xem hiệu quả marketing mỗi tuần.

Gom: lead từ form (MarketingLead), lượt bấm nút liên hệ (ContactClick), bài nào
và bài Fanpage nào mang lead về, chi phí AI soạn nội dung — và danh sách lead
để sale đánh dấu đã liên hệ ngay tại chỗ (lead "Mới" quá 24 giờ bị tô đỏ).

Nguồn được suy ra từ UTM trước, referrer sau, theo cùng một hàm ``classify_source``
cho cả lead lẫn lượt bấm để hai con số so được với nhau.
"""
from collections import Counter, OrderedDict
from datetime import timedelta
from urllib.parse import urlparse

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_GET, require_POST

from .marketing_access import can_edit, marketing_role
from .models import Article, ContactClick, FanpagePost, MarketingLead

PERIODS = (7, 30, 90)
STALE_HOURS = 24


def classify_source(utm_source='', utm_medium='', referrer=''):
    """Gom UTM/referrer về một nhãn nguồn dễ đọc."""
    source = (utm_source or '').strip().lower()
    medium = (utm_medium or '').strip().lower()
    if source:
        paid = medium in ('paid', 'cpc', 'ads', 'ppc', 'paid_social')
        if source in ('facebook', 'fb', 'instagram', 'ig', 'meta'):
            return 'Quảng cáo Facebook' if paid else 'Fanpage / Facebook'
        if 'group' in source and ('facebook' in source or source.startswith('fb')):
            return 'Nhóm Facebook'
        if source == 'zalo':
            return 'Zalo'
        if source == 'google':
            return 'Quảng cáo Google' if paid else 'Google'
        return source.capitalize()

    host = urlparse(referrer or '').netloc.lower()
    if not host:
        return 'Trực tiếp / không rõ'
    if 'google.' in host:
        return 'Google (tự nhiên)'
    if any(h in host for h in ('bing.', 'coccoc.', 'duckduckgo.', 'yahoo.')):
        return 'Tìm kiếm khác'
    if any(h in host for h in ('facebook.', 'fb.', 'messenger.', 'instagram.')):
        return 'Fanpage / Facebook'
    if 'zalo' in host:
        return 'Zalo'
    if 'arar.vn' in host:
        return 'Nội bộ arar.vn'
    return f'Website khác ({host[:40]})'


def _page_labels():
    """path -> nhãn dễ đọc cho trang đích."""
    from .industry_pages import landing_pages

    labels = {'/': 'Trang chủ', '/huong-dan/': 'Danh sách hướng dẫn', '/giai-phap/': 'Danh sách lĩnh vực'}
    for slug, title in Article.objects.values_list('slug', 'title'):
        labels[f'/huong-dan/{slug}/'] = f'Bài: {title}'
    for page in landing_pages():
        labels[f"/giai-phap/{page['url_slug']}/"] = f"Ngành: {page['label']}"
    return labels


def _bars(counter, limit=10):
    """Counter -> [{label, count, pct}] để vẽ thanh ngang bằng CSS."""
    items = counter.most_common(limit)
    top = items[0][1] if items else 0
    return [{'label': k, 'count': v, 'pct': round(v * 100 / top) if top else 0} for k, v in items]


@login_required
@require_GET
def marketing_dashboard(request):
    role = marketing_role(request.user)
    if not role:
        raise PermissionDenied('Bạn không có quyền xem trang marketing.')

    try:
        days = int(request.GET.get('days', 30))
    except ValueError:
        days = 30
    days = days if days in PERIODS else 30
    now = timezone.now()
    since = now - timedelta(days=days)

    leads = list(MarketingLead.objects.filter(created_at__gte=since).exclude(status='spam'))
    clicks = list(ContactClick.objects.filter(created_at__gte=since))
    labels = _page_labels()

    lead_sources = Counter(classify_source(l.utm_source, l.utm_medium, l.referrer) for l in leads)
    click_sources = Counter(classify_source(c.utm_source, c.utm_medium, c.referrer) for c in clicks)
    lead_pages = Counter(labels.get(l.landing_path, l.landing_path or '—') for l in leads)
    click_pages = Counter(labels.get(c.path, c.path or '—') for c in clicks)
    click_channels = Counter(c.get_channel_display() for c in clicks)

    # Bài Fanpage nào mang về lead / lượt bấm (khớp utm_content của link trong bài).
    posts = {}
    for post in FanpagePost.objects.filter(status='published'):
        key = post.utm_content
        if key:
            posts.setdefault(key, post)
    fanpage_rows = []
    for key, post in posts.items():
        n_leads = sum(1 for l in leads if l.utm_source == 'facebook' and l.utm_content == key)
        n_clicks = sum(1 for c in clicks if c.utm_source == 'facebook' and c.utm_content == key)
        if post.published_at and post.published_at >= since or n_leads or n_clicks:
            fanpage_rows.append({'post': post, 'leads': n_leads, 'clicks': n_clicks})
    fanpage_rows.sort(key=lambda r: (r['leads'], r['clicks']), reverse=True)

    # Xu hướng theo tuần (8 tuần gần nhất), luôn đủ 8 cột kể cả tuần trống.
    weeks = OrderedDict()
    start = timezone.localtime(now).date() - timedelta(days=timezone.localtime(now).weekday())
    for i in range(7, -1, -1):
        weeks[start - timedelta(weeks=i)] = {'leads': 0, 'clicks': 0}
    eight = now - timedelta(weeks=8)
    for created in MarketingLead.objects.filter(created_at__gte=eight).exclude(status='spam').values_list('created_at', flat=True):
        d = timezone.localtime(created).date()
        key = d - timedelta(days=d.weekday())
        if key in weeks:
            weeks[key]['leads'] += 1
    for created in ContactClick.objects.filter(created_at__gte=eight).values_list('created_at', flat=True):
        d = timezone.localtime(created).date()
        key = d - timedelta(days=d.weekday())
        if key in weeks:
            weeks[key]['clicks'] += 1
    peak = max([w['leads'] + w['clicks'] for w in weeks.values()] + [1])
    trend = [{'week': k, **v, 'pct': round((v['leads'] + v['clicks']) * 100 / peak)} for k, v in weeks.items()]

    stale_before = now - timedelta(hours=STALE_HOURS)
    recent = list(MarketingLead.objects.select_related('handled_by').order_by('-created_at')[:30])
    for lead in recent:
        lead.source_label = classify_source(lead.utm_source, lead.utm_medium, lead.referrer)
        lead.page_label = labels.get(lead.landing_path, lead.landing_path or '—')
        lead.is_stale = lead.status == 'new' and lead.created_at < stale_before

    from . import content_ai
    from .lead_capture import notify_configured

    return render(request, 'core/marketing_dashboard.html', {
        'role': role,
        'can_edit': can_edit(role),
        'days': days,
        'periods': PERIODS,
        'totals': {
            'leads': len(leads),
            'clicks': len(clicks),
            'stale': MarketingLead.objects.filter(status='new', created_at__lt=stale_before).count(),
            'articles': Article.objects.filter(status='published').count(),
            'fanpage': FanpagePost.objects.filter(status='published', published_at__gte=since).count(),
        },
        'lead_sources': _bars(lead_sources),
        'click_sources': _bars(click_sources),
        'lead_pages': _bars(lead_pages),
        'click_pages': _bars(click_pages),
        'click_channels': _bars(click_channels),
        'fanpage_rows': fanpage_rows[:10],
        'trend': trend,
        'recent': recent,
        'status_choices': MarketingLead.STATUS_CHOICES,
        'ai': content_ai.budget_status(),
        'email_ready': notify_configured(),
        'stale_hours': STALE_HOURS,
    })


@login_required
@require_POST
def lead_update(request):
    """Sale đổi trạng thái lead ngay trên trang /marketing/."""
    if not can_edit(marketing_role(request.user)):
        raise PermissionDenied
    lead = get_object_or_404(MarketingLead, pk=request.POST.get('lead_id'))
    status = request.POST.get('status', '')
    if status not in dict(MarketingLead.STATUS_CHOICES):
        messages.error(request, 'Trạng thái không hợp lệ.')
    else:
        lead.status = status
        note = (request.POST.get('handled_note') or '').strip()[:2000]
        if note:
            lead.handled_note = note
        lead.handled_by = request.user
        if status != 'new' and not lead.contacted_at:
            lead.contacted_at = timezone.now()
        lead.save(update_fields=['status', 'handled_note', 'handled_by', 'contacted_at', 'updated_at'])
        messages.success(request, f'Đã cập nhật lead {lead.name}.')
    return redirect(reverse('marketing_dashboard') + f"?days={request.POST.get('days', 30)}#leads")
