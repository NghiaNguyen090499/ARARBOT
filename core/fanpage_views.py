"""
Trang `/fanpage/`: lịch đăng, duyệt nháp, viết bài, theo dõi bài đã đăng lên Fanpage ARAR.

Phân quyền ("soạn ≠ duyệt"):

* admin   — soạn, sửa, duyệt & hẹn giờ, huỷ lịch.
* manager — soạn và sửa nháp, bỏ nháp; KHÔNG được gửi lên Facebook.
* agent   — chỉ xem.
* viewer / người ngoài — không thấy trang.

Vai trò lấy từ ``UserRole`` trong công ty nội bộ ``FANPAGE_COMPANY_SLUG``;
superuser luôn là admin. Đây là Fanpage của chính ARAR chứ không phải của khách,
nên không dùng phạm vi công ty theo session như các trang vận hành.

Trang render phía server, mọi thao tác là form POST rồi quay lại đúng tab — đủ
cho vài người dùng nội bộ, không cần API JSON riêng.
"""
from datetime import datetime, timedelta

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_GET, require_POST

from . import fanpage
from .models import FanpagePost

TABS = ('lich', 'nhap', 'viet', 'da-dang')
CALENDAR_DAYS = 28
MESSAGE_LIMIT = 5000


# --------------------------------------------------------------------------
# Phân quyền
# --------------------------------------------------------------------------

def fanpage_role(user):
    """'admin' | 'manager' | 'agent' | None."""
    if not user or not getattr(user, 'is_authenticated', False):
        return None
    if user.is_superuser:
        return 'admin'
    slug = getattr(settings, 'FANPAGE_COMPANY_SLUG', '')
    if not slug:
        return None

    from .admin_models import UserRole

    role = (
        UserRole.objects.filter(user=user, company__slug=slug, is_active=True)
        .values_list('role', flat=True)
        .first()
    )
    return role if role in ('admin', 'manager', 'agent') else None


def can_edit(role):
    return role in ('admin', 'manager')


def can_publish(role):
    return role == 'admin'


# --------------------------------------------------------------------------
# Trang
# --------------------------------------------------------------------------

def _calendar(posts, now):
    """4 tuần tới, theo tuần: mỗi ngày có bài đã hẹn và các khung giờ còn trống."""
    tz = timezone.get_current_timezone()
    today = timezone.localtime(now, tz).date()
    start = today - timedelta(days=today.weekday())
    weekdays, at = fanpage._slot_weekdays(), fanpage._slot_time()

    by_day = {}
    for post in posts:
        if post.scheduled_for:
            by_day.setdefault(timezone.localtime(post.scheduled_for, tz).date(), []).append(post)

    weeks = []
    for week in range(5):
        days = []
        for offset in range(7):
            day = start + timedelta(days=week * 7 + offset)
            day_posts = sorted(by_day.get(day, []), key=lambda p: p.scheduled_for)
            slot_taken = any(timezone.localtime(p.scheduled_for, tz).time() == at for p in day_posts)
            days.append({
                'date': day,
                'is_today': day == today,
                'is_past': day < today,
                'posts': day_posts,
                'open_slot': (
                    at if day.weekday() in weekdays and not slot_taken and day >= today else None
                ),
            })
        weeks.append(days)
        if (start + timedelta(days=(week + 1) * 7) - today).days >= CALENDAR_DAYS:
            break
    return weeks


@login_required
@require_GET
def fanpage_page(request):
    role = fanpage_role(request.user)
    if not role:
        raise PermissionDenied('Bạn không có quyền xem trang Fanpage.')

    tab = request.GET.get('tab', 'lich')
    if tab not in TABS:
        tab = 'lich'

    if fanpage.is_configured():
        fanpage.sync_due()

    now = timezone.now()
    posts = list(FanpagePost.objects.select_related('created_by', 'approved_by'))
    drafts = [p for p in posts if p.status in ('draft', 'failed')]
    scheduled = sorted((p for p in posts if p.status == 'scheduled'), key=lambda p: p.scheduled_for)
    published = sorted((p for p in posts if p.status == 'published'),
                       key=lambda p: p.published_at or p.updated_at, reverse=True)
    leads = fanpage.lead_counts(scheduled + published)
    for post in scheduled + published:
        post.lead_count = leads.get(post.pk)

    try:
        suggested = timezone.localtime(fanpage.next_free_slot(now))
    except fanpage.FanpageError:
        suggested = None

    context = {
        'tab': tab,
        'role': role,
        'can_edit': can_edit(role),
        'can_publish': can_publish(role),
        'configured': fanpage.is_configured(),
        'drafts': sorted(drafts, key=lambda p: (p.status != 'failed', p.created_at)),
        'scheduled': scheduled,
        'published': published,
        'weeks': _calendar(scheduled + published, now),
        'suggested_slot': suggested,
        'suggested_input': suggested.strftime('%Y-%m-%dT%H:%M') if suggested else '',
        'min_input': timezone.localtime(now + fanpage.MIN_LEAD).strftime('%Y-%m-%dT%H:%M'),
        'max_input': timezone.localtime(now + fanpage.MAX_LEAD).strftime('%Y-%m-%dT%H:%M'),
        'counts': {
            'drafts': len(drafts),
            'scheduled': len(scheduled),
            'published': len(published),
            'leads': sum(v for v in leads.values() if v),
        },
        'slot_label': _slot_label(),
        'message_limit': MESSAGE_LIMIT,
    }
    return render(request, 'core/fanpage.html', context)


def _slot_label():
    names = ['T2', 'T3', 'T4', 'T5', 'T6', 'T7', 'CN']
    days = '/'.join(names[d] for d in fanpage._slot_weekdays())
    return f'{days} {fanpage._slot_time().strftime("%H:%M")}'


# --------------------------------------------------------------------------
# Thao tác
# --------------------------------------------------------------------------

def _back(tab):
    return redirect(f'/fanpage/?tab={tab}')


def _clean_message(request):
    text = (request.POST.get('message') or '').replace('\r\n', '\n').strip()
    if not text:
        raise fanpage.FanpageError('Nội dung không được để trống.')
    if len(text) > MESSAGE_LIMIT:
        raise fanpage.FanpageError(f'Nội dung dài quá {MESSAGE_LIMIT} ký tự.')
    return text


def _clean_link(request):
    link = (request.POST.get('link') or '').strip()
    if link and not link.startswith(('https://', 'http://')):
        raise fanpage.FanpageError('Link phải bắt đầu bằng https://')
    return link[:500]


def _parse_local(value):
    try:
        naive = datetime.strptime(value, '%Y-%m-%dT%H:%M')
    except (TypeError, ValueError):
        raise fanpage.FanpageError('Giờ đăng không hợp lệ.')
    return timezone.make_aware(naive, timezone.get_current_timezone())


@login_required
@require_POST
def fanpage_action(request):
    role = fanpage_role(request.user)
    if not role:
        raise PermissionDenied
    action = request.POST.get('action', '')
    tab = request.POST.get('tab') if request.POST.get('tab') in TABS else 'nhap'

    needs = {
        'generate': can_edit, 'create': can_edit, 'save': can_edit, 'reject': can_edit,
        'approve': can_publish, 'cancel': can_publish, 'stats': can_edit,
    }
    check = needs.get(action)
    if check is None:
        messages.error(request, 'Thao tác không hợp lệ.')
        return _back(tab)
    if not check(role):
        messages.error(request, 'Vai trò của bạn không được làm thao tác này.'
                       + (' Chỉ admin được gửi bài lên Facebook.' if check is can_publish else ''))
        return _back(tab)

    try:
        if action == 'generate':
            created = fanpage.create_drafts(limit=6)
            for post in created:
                post.created_by = request.user
                post.save(update_fields=['created_by'])
            if created:
                messages.success(request, f'Đã soạn {len(created)} nháp mới từ bài hướng dẫn.')
            else:
                messages.warning(request, 'Mọi bài và mẹo đều đã có nháp, chưa có nội dung mới để soạn.')
            return _back('nhap')

        if action == 'create':
            message = _clean_message(request)
            link = _clean_link(request)
            post = FanpagePost.objects.create(
                kind='custom', source_key=f'custom:{timezone.now().timestamp():.6f}:{request.user.pk}',
                message=message, created_by=request.user,
            )
            post.source_key = f'custom:{post.pk}'
            post.link = fanpage.tag_link(link, post.pk)
            post.save(update_fields=['source_key', 'link'])
            messages.success(request, 'Đã lưu bài vào danh sách nháp chờ duyệt.')
            return _back('nhap')

        post = get_object_or_404(FanpagePost, pk=request.POST.get('post_id'))

        if action == 'save':
            if post.status not in ('draft', 'failed'):
                raise fanpage.FanpageError('Bài đã gửi lên Facebook, không sửa ở đây được nữa. Huỷ lịch trước.')
            post.message = _clean_message(request)
            link = _clean_link(request)
            post.link = fanpage.tag_link(link, post.pk) if post.kind == 'custom' else link
            post.save(update_fields=['message', 'link', 'updated_at'])
            messages.success(request, 'Đã lưu nháp.')
        elif action == 'reject':
            if post.status not in ('draft', 'failed'):
                raise fanpage.FanpageError('Chỉ bỏ được bài đang là nháp.')
            post.status = 'rejected'
            post.save(update_fields=['status', 'updated_at'])
            messages.success(request, 'Đã bỏ nháp.')
        elif action == 'approve':
            raw = request.POST.get('scheduled_for', '').strip()
            at = _parse_local(raw) if raw else None
            # Form duyệt gửi kèm nội dung đang hiện trên màn hình: lưu trước để
            # thứ lên Facebook đúng là thứ admin vừa đọc, kể cả khi vừa sửa.
            if 'message' in request.POST and post.status in ('draft', 'failed'):
                post.message = _clean_message(request)
                link = _clean_link(request)
                post.link = fanpage.tag_link(link, post.pk) if post.kind == 'custom' else link
                post.save(update_fields=['message', 'link', 'updated_at'])
            slot = fanpage.schedule(post, user=request.user, at=at)
            messages.success(request, f'Đã hẹn đăng lúc {timezone.localtime(slot):%H:%M ngày %d/%m}.')
            tab = 'lich'
        elif action == 'cancel':
            fanpage.cancel(post)
            messages.success(request, 'Đã huỷ lịch, bài quay về nháp.')
            tab = 'nhap'
        elif action == 'stats':
            fanpage.refresh_stats(post)
            messages.success(request, 'Đã cập nhật số liệu.')
    except fanpage.FanpageError as exc:
        messages.error(request, str(exc))

    return _back(tab)
