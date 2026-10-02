"""
Sales Dashboard Views
Giao diện quản lý KH Sales, Leads, Activities, Price Quotes
"""
import json
import re
from django.conf import settings
from django.http import JsonResponse
from django.shortcuts import render, get_object_or_404
from django.contrib.auth.decorators import login_required
from django.views.decorators.http import require_http_methods
from django.core.paginator import Paginator
from django.db.models import Q, Count, F, OuterRef, Subquery, Sum
from django.utils import timezone
from datetime import timedelta

from .company_scope import company_required, request_scope, scope_queryset
from .permissions import can_write_sales, require_sales_write
from .sales_models import SalesCustomer, SalesLead, SalesActivity, PriceQuote, SalesProductInterest
from .utils import format_local_datetime


_INTEREST_STRIP_RE = re.compile(
    r'\b(cũ|cu|mới|moi|chính hãng|chinh hang|xách tay|xach tay|'
    r'like new|likenew|99%|98%|fullbox|chưa kích|vn/?a|quốc tế|quoc te)\b',
    re.IGNORECASE,
)


def _normalize_interest_text(text):
    """Normalize customer product interest text before matching."""
    if not text:
        return ''
    normalized = _INTEREST_STRIP_RE.sub('', text).strip()
    normalized = re.sub(r'\s+', ' ', normalized).strip()
    return normalized.strip(' -–·•,')


def _truncate_text(value, limit):
    """Clamp text before writing into CharField-backed columns."""
    value = (value or '').strip()
    if len(value) <= limit:
        return value
    return value[:limit].rstrip()


def _find_product_for_interest_name(interest_name):
    """
    Match a Product for the customer's free-text interest.

    Avoid broad icontains fallbacks like "iphone 13" -> "iPhone 13 Pro Max cũ".
    """
    from .product_models import Product

    normalized = _normalize_interest_text(interest_name)
    if not normalized:
        return None

    product = Product.objects.filter(
        base_name__iexact=normalized,
        is_active=True,
    ).first()
    if product:
        return product

    candidates = list(
        Product.objects.filter(
            base_name__icontains=normalized,
            is_active=True,
        ).order_by('base_name')[:25]
    )
    normalized_lower = normalized.lower()
    normalized_matches = [
        p for p in candidates
        if _normalize_interest_text(p.base_name).lower() == normalized_lower
    ]
    if not normalized_matches:
        return None

    return sorted(normalized_matches, key=lambda p: (len(p.base_name), p.base_name))[0]


# Cửa sổ quét lead nóng. Chấm điểm chạy trong Python nên không quét cả bảng
# được; 300 lead mở cập nhật gần nhất phủ hết phần sales thực sự đang chăm.
HOT_LEAD_SCAN_LIMIT = 300
HOT_LEAD_SCORE_THRESHOLD = 50


def _customer_activity_range_filter(start=None, end=None):
    """
    Filter customers by the day they were active, not only by creation day.
    Returning customers should appear in the new day's Sales view when they message again.
    """
    filters = Q()
    if start:
        filters &= Q(last_contact_at__gte=start) | Q(last_contact_at__isnull=True, created_at__gte=start)
    if end:
        filters &= Q(last_contact_at__lte=end) | Q(last_contact_at__isnull=True, created_at__lte=end)
    return filters


# Hàng "Cần gọi lại" trên đầu Bảng Sales: đủ để biết việc tiếp theo mà không
# biến thành một bảng thứ ba.
CALL_QUEUE_LIMIT = 12


def _profile_needs(request, conversation_ids=(), phones=()):
    """
    Nhu cầu khách đọc được từ hội thoại (Customer.needs_latest) kèm chủ đề LLM
    đã phân loại sẵn, tra theo hội thoại rồi theo SĐT.

    Lead/khách Sales tự sinh từ chat gần như luôn để trống
    ``product_interest_text``/``customer_need_detail`` — nhu cầu thật nằm ở hồ
    sơ khách của hội thoại. Không tra sang đó thì mọi thẻ đều ghi "Chưa rõ nhu
    cầu" (IRC: 614/614 lead).
    """
    from .models import Customer

    conversation_ids = [c for c in conversation_ids if c]
    phones = [p for p in phones if p]
    if not conversation_ids and not phones:
        return {}, {}
    rows = (
        scope_queryset(Customer.objects.all(), request)
        .filter(Q(conversation_id__in=conversation_ids) | Q(phone__in=phones))
        .order_by('updated_at')
        .values_list('conversation_id', 'phone', 'needs_latest', 'need_topic', 'history_summary')
    )
    by_conversation, by_phone = {}, {}
    for conversation_id, phone, needs, topic, summary in rows:
        # Hồ sơ có tóm tắt mà chưa có câu nhu cầu vẫn đáng hiện.
        if not needs and not summary:
            continue
        # order_by tăng dần: hồ sơ cập nhật sau cùng thắng.
        entry = (needs, topic, summary or {})
        by_conversation[conversation_id] = entry
        if phone:
            by_phone[phone] = entry
    return by_conversation, by_phone


def _queue_summary(summary):
    """Tổng quan + mức sẵn sàng cho một dòng trong hàng gọi lại."""
    from .customer_summary import READINESS

    if not summary or not summary.get('overview'):
        return None
    label, css = READINESS.get(summary.get('readiness'), READINESS['chua_ro'])
    return {
        'overview': summary['overview'],
        'next_step': summary.get('next_step', ''),
        'readiness': summary.get('readiness'),
        'readiness_label': label,
        'readiness_class': css,
    }


def _topic(code, taxonomy):
    return {'code': code, 'label': taxonomy.label(code)} if code else None


def _attach_lead_needs(request, leads, taxonomy):
    leads = list(leads)
    by_conversation, by_phone = _profile_needs(
        request,
        [l.conversation_id for l in leads],
        [l.customer.phone for l in leads],
    )
    for l in leads:
        profile_need, topic, summary = (
            by_conversation.get(l.conversation_id) or by_phone.get(l.customer.phone) or ('', '', {})
        )
        l.summary = _queue_summary(summary)
        l.need_text = l.product_interest_text or l.customer_need_detail or profile_need
        # Chủ đề chỉ đúng cho câu đã được phân loại; câu sales tự gõ vào lead thì
        # không gắn nhãn của một câu khác.
        l.need_topic = _topic(topic, taxonomy) if l.need_text == profile_need else None
    return leads


def _attach_customer_needs(request, customers, taxonomy):
    customers = list(customers)
    _, by_phone = _profile_needs(request, phones=[c.phone for c in customers])
    for c in customers:
        profile_need, topic, _summary = by_phone.get(c.phone) or ('', '', {})
        c.need_text = c.intent_detail_latest or c.product_interest_latest or profile_need
        c.need_topic = _topic(topic, taxonomy) if c.need_text == profile_need else None
    return customers


def _conversation_profile(request, conversation_ids=(), phones=()):
    """
    Hồ sơ hội thoại (Customer) của một khách Sales — nơi có tóm tắt lịch sử.
    Ưu tiên hồ sơ đã có tóm tắt mới nhất; tra theo hội thoại rồi theo SĐT.
    """
    from .models import Customer

    conversation_ids = [c for c in conversation_ids if c]
    phones = [p for p in phones if p]
    if not conversation_ids and not phones:
        return None
    return (
        scope_queryset(Customer.objects.select_related('conversation', 'company'), request)
        .filter(Q(conversation_id__in=conversation_ids) | Q(phone__in=phones))
        .order_by(F('history_summary_at').desc(nulls_last=True), '-updated_at')
        .first()
    )


def _summary_context(profile, industry):
    from .customer_summary import display

    return {
        'summary_customer': profile,
        'summary': display(profile.history_summary, industry) if profile else None,
    }


def _call_queue(active_leads, now, today_end):
    """
    Một danh sách gọi duy nhất, theo thứ tự cần xử lý: quá hẹn → hẹn hôm nay →
    chưa gọi lần nào (mới nhất trước, vì người vừa nhắn là người dễ nghe máy
    nhất). Thay cho bốn lane cũ — với IRC ba lane luôn trống và lane còn lại
    lặp đúng nội dung của bảng Cơ hội.
    """
    overdue = list(active_leads.filter(next_follow_up__lt=now).order_by('next_follow_up')[:CALL_QUEUE_LIMIT])
    for l in overdue:
        l.queue_reason = 'overdue'
    queue = overdue
    if len(queue) < CALL_QUEUE_LIMIT:
        today = list(
            active_leads.filter(next_follow_up__gte=now, next_follow_up__lt=today_end)
            .order_by('next_follow_up')[:CALL_QUEUE_LIMIT - len(queue)]
        )
        for l in today:
            l.queue_reason = 'today'
        queue += today
    if len(queue) < CALL_QUEUE_LIMIT:
        fresh = list(
            active_leads.filter(status='new')
            .filter(Q(next_follow_up__isnull=True) | Q(next_follow_up__gte=today_end))
            .order_by('-created_at')[:CALL_QUEUE_LIMIT - len(queue)]
        )
        for l in fresh:
            l.queue_reason = 'new'
        queue += fresh
    return queue


@login_required
@company_required
@require_http_methods(["GET"])
def sales_dashboard(request):
    """
    Trang tổng quan Sales: thống kê, pipeline, danh sách khách hàng
    URL: /sales/
    """
    # === FILTERS ===
    search_query = request.GET.get('q', '').strip()
    status_filter = request.GET.get('status', '')
    need_filter = request.GET.get('need', '')
    source_filter = request.GET.get('source', '')
    # Tab đang mở phải nằm trong URL. Khi nó chỉ sống trong JavaScript, mọi link
    # phân trang và mọi lần bấm "Lọc" đều ném người dùng về tab Khách hàng -
    # trang 2 của danh sách cơ hội gần như không mở được.
    active_tab = request.GET.get('tab', '')
    if active_tab not in ('customers', 'leads'):
        # Lọc theo trạng thái/nhu cầu là lọc của cơ hội: mở thẳng tab đó.
        active_tab = 'leads' if (status_filter or need_filter) else 'customers'
    date_from = request.GET.get('date_from', '').strip()
    date_to = request.GET.get('date_to', '').strip()

    filter_date_start = None
    filter_date_end = None
    from datetime import datetime
    
    if date_from:
        try:
            date_from_obj = datetime.strptime(date_from, '%Y-%m-%d').date()
            local_tz = timezone.get_current_timezone()
            naive_dt = datetime.combine(date_from_obj, datetime.min.time())
            filter_date_start = timezone.make_aware(naive_dt, local_tz)
        except Exception:
            pass
            
    if date_to:
        try:
            date_to_obj = datetime.strptime(date_to, '%Y-%m-%d').date()
            local_tz = timezone.get_current_timezone()
            naive_dt = datetime.combine(date_to_obj, datetime.max.time())
            filter_date_end = timezone.make_aware(naive_dt, local_tz)
        except Exception:
            pass

    # === STATS ===
    # Tenant scoping: mọi truy vấn đi qua scope_queryset (fail-closed) thay vì
    # Model.objects.all(), giống customer_views và các view vận hành khác.
    customers_all = scope_queryset(SalesCustomer.objects.all(), request)
    leads_all = scope_queryset(SalesLead.objects.all(), request)

    customers_base = customers_all
    leads_base = leads_all

    if filter_date_start or filter_date_end:
        customers_base = customers_base.filter(
            _customer_activity_range_filter(filter_date_start, filter_date_end)
        )
    if filter_date_start:
        leads_base = leads_base.filter(created_at__gte=filter_date_start)
    if filter_date_end:
        leads_base = leads_base.filter(created_at__lte=filter_date_end)

    # Trang này từng chạy hơn 20 lệnh COUNT riêng lẻ (mỗi KPI một round-trip).
    # Gộp về một aggregate cho mỗi gốc queryset: cùng con số, ít truy vấn hơn.
    week_ago = timezone.now() - timedelta(days=7)

    lead_stats = leads_base.aggregate(
        total=Count('id'),
        won=Count('id', filter=Q(status='won')),
        open=Count('id', filter=~Q(status__in=SalesLead.CLOSED_STATUS_VALUES)),
        revenue=Sum('deal_value', filter=Q(status='won', deal_value__isnull=False)),
        **{
            f'status_{code}': Count('id', filter=Q(status=code))
            for code, _ in SalesLead.STATUS_CHOICES
        },
    )

    total_leads = lead_stats['total'] or 0
    won_leads = lead_stats['won'] or 0
    open_leads = lead_stats['open'] or 0
    total_revenue = lead_stats['revenue'] or 0

    pipeline = [
        {
            'code': status_code,
            'label': status_label,
            'count': lead_stats.get(f'status_{status_code}') or 0,
        }
        for status_code, status_label in SalesLead.STATUS_CHOICES
    ]

    # new_leads_7d cố ý bỏ qua filter ngày của bộ lọc trang, nên tính trên gốc
    # chưa filter (đã scope theo company).
    new_leads_7d = leads_all.filter(created_at__gte=week_ago).count()
    total_customers = customers_base.count()
    new_customers_7d = customers_all.filter(created_at__gte=week_ago).count()

    # === CUSTOMERS LIST ===
    latest_lead = SalesLead.objects.filter(customer=OuterRef('pk')).order_by('-updated_at')
    customers_qs = customers_base.annotate(
        latest_lead_status=Subquery(latest_lead.values('status')[:1]),
        leads_count=Count('leads'),
        open_leads_total=Count('leads', filter=Q(
            leads__status__in=('new', 'contacted', 'qualified', 'proposal', 'negotiation', 'deposit')
        )),
    ).order_by(
        F('last_contact_at').desc(nulls_last=True),
        F('updated_at').desc(nulls_last=True),
    )

    if search_query:
        customers_qs = customers_qs.filter(
            Q(name__icontains=search_query) |
            Q(phone__icontains=search_query) |
            Q(product_interest_latest__icontains=search_query) |
            Q(need_type_latest__icontains=search_query)
        )

    if source_filter:
        customers_qs = customers_qs.filter(source=source_filter)

    # Trạng thái và nhu cầu trước đây chỉ chạm tới tab Cơ hội, nhưng thanh lọc
    # nằm chung phía trên cả hai tab: chọn "Đang thương lượng" rồi nhìn sang tab
    # Khách hàng thấy y nguyên danh sách cũ, trông như bộ lọc hỏng. Ở đây chúng
    # lọc ra những khách *có* một cơ hội khớp, đúng nghĩa câu hỏi người dùng hỏi.
    #
    # Lọc bằng subquery chứ không phải filter(leads__status=...): queryset này
    # đã annotate Count('leads'), và thêm một filter join lên cùng quan hệ sẽ
    # nhân đôi dòng, khiến cột "Cơ hội" đếm sai. distinct() dedupe được dòng
    # nhưng không dedupe được số đếm.
    if status_filter:
        customers_qs = customers_qs.filter(
            id__in=leads_base.filter(status=status_filter).values('customer_id')
        )
    if need_filter:
        customers_qs = customers_qs.filter(
            id__in=leads_base.filter(need_type=need_filter).values('customer_id')
        )

    paginator = Paginator(customers_qs, 20)
    page_number = request.GET.get('page', 1)
    page_obj = paginator.get_page(page_number)
    from .need_topics import taxonomy_for
    taxonomy = taxonomy_for(request.company)
    page_obj.object_list = _attach_customer_needs(request, page_obj.object_list, taxonomy)

    # === LEADS LIST (filtered) ===
    leads_qs = leads_base.select_related('customer', 'product').order_by('-updated_at')

    if status_filter:
        leads_qs = leads_qs.filter(status=status_filter)
    if need_filter:
        leads_qs = leads_qs.filter(need_type=need_filter)
    if source_filter:
        leads_qs = leads_qs.filter(customer__source=source_filter)
    if search_query:
        leads_qs = leads_qs.filter(
            Q(customer__name__icontains=search_query) |
            Q(customer__phone__icontains=search_query) |
            Q(product_interest_text__icontains=search_query)
        )

    leads_paginator = Paginator(leads_qs, 20)
    leads_page = leads_paginator.get_page(request.GET.get('leads_page', 1))
    leads_page.object_list = _attach_lead_needs(request, leads_page.object_list, taxonomy)

    # === WORKSPACE TASKS ===
    now = timezone.now()
    local_now = timezone.localtime(now)
    today_start = local_now.replace(hour=0, minute=0, second=0, microsecond=0)
    today_end = today_start + timedelta(days=1)
    open_statuses = ('new', 'contacted', 'qualified', 'proposal', 'negotiation', 'deposit')

    active_leads = leads_all.filter(
        status__in=open_statuses
    ).select_related('customer', 'assigned_to')

    overdue_leads_qs = active_leads.filter(
        next_follow_up__lt=now
    ).order_by('next_follow_up', '-updated_at')
    overdue_leads = overdue_leads_qs[:8]

    today_followups_qs = active_leads.filter(
        next_follow_up__lt=today_end,
        next_follow_up__gte=now,
    ).order_by('next_follow_up', '-updated_at')
    today_followups = today_followups_qs[:8]

    uncontacted_leads_qs = active_leads.filter(
        status='new'
    ).order_by('-created_at')
    uncontacted_leads = uncontacted_leads_qs[:8]

    # Lead nóng phải chấm điểm trong Python vì lead_score là property (nó đọc cả
    # tên/SĐT của khách lẫn tuổi lead). Không quét được toàn bộ, nên quét một
    # cửa sổ có giới hạn rõ ràng và nói thẳng ra trong giao diện - trước đây thẻ
    # "Lead nóng" hiện len() của danh sách đã cắt còn 8, tức là nó vĩnh viễn
    # không bao giờ vượt quá 8 dù thực tế có bao nhiêu.
    hot_scan = list(active_leads.order_by('-updated_at')[:HOT_LEAD_SCAN_LIMIT])
    hot_scored = sorted(
        [l for l in hot_scan if l.lead_score >= HOT_LEAD_SCORE_THRESHOLD],
        key=lambda l: -l.lead_score,
    )
    hot_leads_list = hot_scored[:8]
    hot_scan_truncated = len(hot_scan) >= HOT_LEAD_SCAN_LIMIT

    # Ba lệnh COUNT trên cùng một gốc -> một aggregate.
    task_counts = active_leads.aggregate(
        overdue=Count('id', filter=Q(next_follow_up__lt=now)),
        today_followups=Count(
            'id',
            filter=Q(next_follow_up__lt=today_end, next_follow_up__gte=now),
        ),
        uncontacted=Count('id', filter=Q(status='new')),
        no_followup=Count('id', filter=Q(next_follow_up__isnull=True)),
    )
    workspace_counts = {
        'today_followups': task_counts['today_followups'] or 0,
        'overdue': task_counts['overdue'] or 0,
        'uncontacted': task_counts['uncontacted'] or 0,
        'hot': len(hot_scored),
        'hot_truncated': hot_scan_truncated,
        # Lead mở mà không ai hẹn ngày gọi lại: không quá hạn, không mới, nên
        # không rơi vào lane nào - đúng nhóm âm thầm chết trong pipeline.
        'no_followup': task_counts['no_followup'] or 0,
    }

    call_queue = _attach_lead_needs(request, _call_queue(active_leads, now, today_end), taxonomy)

    # Khách chưa có số là khách sales không gọi được. Đây là con số quyết định
    # chất lượng cả bảng, nhưng trang cũ không hiện ở đâu cả.
    customers_without_phone = customers_base.filter(phone='').count()

    # === KPI ===
    month_start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    month_stats = leads_all.aggregate(
        total_month=Count('id', filter=Q(created_at__gte=month_start)),
        won_month=Count('id', filter=Q(created_at__gte=month_start, status='won')),
        revenue_month=Sum(
            'deal_value',
            filter=Q(status='won', closed_at__gte=month_start, deal_value__isnull=False),
        ),
    )
    won_this_month = month_stats['won_month'] or 0
    total_leads_month = month_stats['total_month'] or 0
    conversion_rate = round((won_this_month / total_leads_month * 100), 1) if total_leads_month > 0 else 0
    revenue_month = month_stats['revenue_month'] or 0

    # Chưa lead nào rời trạng thái "Mới" nghĩa là nhân viên chưa dùng pipeline
    # trên hệ thống (IRC: 614/614 lead "Mới"). Khi đó "Tỷ lệ chốt 0%" và
    # "Doanh thu 0đ" không đo gì cả nhưng đọc như kết quả kinh doanh tệ — ẩn
    # đi và nói rõ lý do thay vì in số 0.
    pipeline_started = leads_all.exclude(status='new').exists()

    # Từ vựng theo ngành: tiêu đề cột "SP quan tâm" vô nghĩa với một phòng khám.
    from .profile_extraction import resolve_backend
    from .sales_profile_fields import vocabulary_for

    context = {
        'vocab': vocabulary_for(request.company),
        # Stats
        'total_customers': total_customers,
        'customers_without_phone': customers_without_phone,
        'hot_lead_scan_limit': HOT_LEAD_SCAN_LIMIT,
        'total_leads': total_leads,
        'open_leads': open_leads,
        'won_leads': won_leads,
        'total_revenue': total_revenue,
        'new_leads_7d': new_leads_7d,
        'new_customers_7d': new_customers_7d,
        'pipeline': pipeline,
        # Urgent tasks
        'today_followups': today_followups,
        'overdue_leads': overdue_leads,
        'uncontacted_leads': uncontacted_leads,
        'hot_leads_list': hot_leads_list,
        'workspace_counts': workspace_counts,
        # KPI
        'pipeline_started': pipeline_started,
        'conversion_rate': conversion_rate,
        'revenue_month': revenue_month,
        'won_this_month': won_this_month,
        'total_leads_month': total_leads_month,
        # Trang trống mà không nói vì sao là trang không sửa được. Ở chế độ
        # 'rules' thì cột sản phẩm/dịch vụ quan tâm luôn trống - bảng từ khoá
        # không đọc ra được tên sản phẩm - nên trạng thái rỗng phải nói ra.
        'extraction_backend': resolve_backend(),
        'active_tab': active_tab,
        # Nhãn tiếng Việt cho dải "Đang lọc". Hiện thẳng mã ('negotiation',
        # 'buy_new') là đúng cái lỗi vừa sửa ở cột Ý định, chỉ đổi chỗ.
        'status_filter_label': dict(SalesLead.STATUS_CHOICES).get(status_filter, status_filter),
        'need_filter_label': dict(
            vocabulary_for(request.company).get('lead_need_types') or SalesLead.NEED_TYPE_CHOICES
        ).get(need_filter, dict(SalesLead.NEED_TYPE_CHOICES).get(need_filter, need_filter)),
        'source_filter_label': dict(SalesCustomer.SOURCE_CHOICES).get(source_filter, source_filter),
        'has_active_filters': bool(
            search_query or status_filter or need_filter or source_filter
            or date_from or date_to
        ),
        'search_query': search_query,
        'status_filter': status_filter,
        'need_filter': need_filter,
        'source_filter': source_filter,
        'date_from': date_from,
        'date_to': date_to,
        'status_choices': SalesLead.STATUS_CHOICES,
        'need_choices': vocabulary_for(request.company).get('lead_need_types') or SalesLead.NEED_TYPE_CHOICES,
        'status_labels': dict(SalesLead.STATUS_CHOICES),
        'call_queue': call_queue,
        'can_write': can_write_sales(request.user, request_scope(request)[0]),
        'source_choices': SalesCustomer.SOURCE_CHOICES,
        # Không có URL mặc định cứng ở đây. Trước đây chỗ này rơi về một
        # spreadsheet cụ thể của bản triển khai gốc, nên trên tenant khác nút
        # "Google Sheet Master" mở đúng bảng tính của công ty khác.
        'gsheet_master_url': getattr(settings, 'GSHEET_SPREADSHEET_URL', '').strip(),
        'gsheet_daily_url': getattr(settings, 'GSHEET_DAILY_SPREADSHEET_URL', '').strip(),
        # Đồng bộ cần Apps Script endpoint; chưa cấu hình thì nút chỉ dẫn tới lỗi.
        'gsheet_sync_enabled': bool(getattr(settings, 'GSHEET_WEBAPP_URL', '').strip()),
        'gsheet_sync_poll_timeout_ms': max(
            int(getattr(settings, 'GSHEET_SYNC_STATUS_POLL_TIMEOUT_SECONDS', 780)),
            60,
        ) * 1000,
        # Data
        'page_obj': page_obj,
        'leads_page': leads_page,
    }

    return render(request, 'core/sales_dashboard.html', context)


@login_required
@company_required
@require_http_methods(["GET"])
def sales_customer_detail(request, customer_id):
    """
    Chi tiết 1 KH Sales: info, leads, activities, quotes
    URL: /sales/customer/<uuid>/
    """
    # Lấy trong phạm vi công ty: một id thuộc tenant khác trả 404, không 200.
    customer = get_object_or_404(
        scope_queryset(SalesCustomer.objects.all(), request),
        id=customer_id,
    )

    # Từ vựng hồ sơ theo ngành của công ty: một trung tâm phục hồi chấn thương
    # không có "cấu hình mong muốn" hay "dung lượng", và gọi chi nhánh là cơ sở.
    from .sales_profile_fields import profile_fields, vocabulary_for

    vocab = vocabulary_for(customer.company)

    leads = SalesLead.objects.filter(
        customer=customer
    ).select_related('product', 'assigned_to').order_by('-updated_at')

    # All activities across all leads
    activities = SalesActivity.objects.filter(
        lead__customer=customer
    ).select_related('lead', 'performed_by').order_by('-created_at')[:50]

    # All quotes across all leads
    quotes = PriceQuote.objects.filter(
        lead__customer=customer
    ).select_related('lead', 'product', 'product_config').order_by('-created_at')[:20]

    # === SP QUAN TÂM (linked to Product/ProductConfig) ===
    product_interests = SalesProductInterest.objects.filter(
        customer=customer
    ).select_related('product', 'config').order_by('-last_asked_at')

    # === UNMATCHED INTERESTS ===
    # Items in product_interest_list that don't have a SalesProductInterest record
    existing_texts = set()
    for pi in product_interests:
        if pi.original_text:
            existing_texts.add(pi.original_text.strip().lower())
        existing_texts.add(pi.product.base_name.strip().lower())

    unmatched_interests = []
    for text in (customer.product_interest_list or []):
        if isinstance(text, str) and text.strip():
            text_lower = text.strip().lower()
            if text_lower not in existing_texts:
                unmatched_interests.append(text.strip())

    # === LINKED CONVERSATIONS ===
    # Find conversations linked via social_ids or phone
    from .models import Conversation
    conversations = []
    social_ids = customer.social_ids or {}

    user_id_filters = Q()
    if social_ids.get('zalo_user_id'):
        user_id_filters |= Q(channel='zalo', user_id=social_ids['zalo_user_id'])
    if social_ids.get('facebook_psid'):
        user_id_filters |= Q(channel='facebook', user_id=social_ids['facebook_psid'])

    if user_id_filters:
        conversations = Conversation.objects.filter(
            user_id_filters
        ).order_by('-last_message_at')[:20]

    # === REFERENCE PRICES STATS ===
    from .product_models import ReferencePrice
    ref_price_count = ReferencePrice.objects.count()
    ref_brand_count = ReferencePrice.objects.values('brand').distinct().count()

    # === AUTO-SYNC: Fill empty customer fields from linked interests ===
    _sync_fields = []
    if product_interests.exists():
        # Find first interest with a linked config
        linked_pi = product_interests.filter(config__isnull=False).first()

        if linked_pi and linked_pi.config:
            cfg = linked_pi.config
            if not customer.preferred_config:
                # Build detailed config text: "iPhone 11 128GB" + cấu hình nếu có
                config_text = (cfg.ten_san_pham or '').strip()
                extra_config = (cfg.cau_hinh or '').strip()
                if extra_config and extra_config not in config_text:
                    config_text = f'{config_text} ({extra_config})' if config_text else extra_config
                config_text = _truncate_text(config_text, 255)
                if config_text:
                    customer.preferred_config = config_text
                    _sync_fields.append('preferred_config')
            if not customer.product_interest_latest and linked_pi.product:
                customer.product_interest_latest = linked_pi.product.base_name
                _sync_fields.append('product_interest_latest')
            if not customer.preferred_storage and linked_pi.preferred_storage:
                customer.preferred_storage = linked_pi.preferred_storage
                _sync_fields.append('preferred_storage')

        # Also sync product_interest_latest from any product
        if not customer.product_interest_latest:
            first_pi = product_interests.first()
            if first_pi and first_pi.product:
                customer.product_interest_latest = first_pi.product.base_name
                if 'product_interest_latest' not in _sync_fields:
                    _sync_fields.append('product_interest_latest')

        if _sync_fields:
            _sync_fields.append('updated_at')
            customer.save(update_fields=_sync_fields)

    # === REFERENCE PRICE for this customer's interest ===
    # Bảng giá theo ROM và thông số máy chỉ có nghĩa với ngành bán thiết bị.
    # Ngành khác bỏ qua luôn cả truy vấn, không chỉ ẩn ô hiển thị.
    ref_prices_for_customer = []
    interest_name = customer.product_interest_latest or ''
    if interest_name and vocab['show_device_specs']:
        normalized = _normalize_interest_text(interest_name)
        if normalized:
            # Try exact model match first (e.g. "iPhone 11" not "iPhone 11 Pro")
            ref_prices_for_customer = list(
                ReferencePrice.objects.filter(
                    model_name__iexact=normalized
                ).order_by('price')[:10]
            )
            # If no exact match, try contains but only with word boundary
            if not ref_prices_for_customer:
                # Add space after to avoid "iPhone 11" matching "iPhone 11 Pro"
                candidates = ReferencePrice.objects.filter(
                    model_name__icontains=normalized
                ).order_by('price')
                # Filter: only keep entries where model_name matches exactly
                # (normalized is a complete word prefix)
                exact_matches = [
                    r for r in candidates
                    if r.model_name.lower().strip() == normalized.lower()
                ]
                if exact_matches:
                    ref_prices_for_customer = exact_matches[:10]
                else:
                    ref_prices_for_customer = list(candidates[:10])

    # === PRODUCT SPEC for customer's interest ===
    from .product_models import ProductSpec
    product_spec = None
    if interest_name and vocab['show_device_specs']:
        # Try from linked product interest first
        if product_interests.exists():
            first_pi = product_interests.first()
            if first_pi and first_pi.product:
                product_spec = ProductSpec.objects.filter(product=first_pi.product).first()

        # If no spec from linked interest, try by name
        if not product_spec:
            product_match = _find_product_for_interest_name(interest_name)
            if product_match:
                product_spec = ProductSpec.objects.filter(product=product_match).first()
    # ProductSpec on the detail page is display-only; do not persist it into preferred_config.

    fields = profile_fields(customer, vocab)
    empty_count = sum(1 for field in fields if field['empty'])

    profile = _conversation_profile(
        request,
        list(customer.leads.exclude(conversation__isnull=True).values_list('conversation_id', flat=True)),
        [customer.phone],
    )

    context = {
        **_summary_context(profile, vocab.get('industry', '')),
        'customer': customer,
        'vocab': vocab,
        'profile_fields': fields,
        'filled_count': len(fields) - empty_count,
        'empty_count': empty_count,
        'lead_need_types': vocab['lead_need_types'] or SalesLead.NEED_TYPE_CHOICES,
        'leads': leads,
        'activities': activities,
        'quotes': quotes,
        'product_interests': product_interests,
        'unmatched_interests': unmatched_interests,
        # History lists
        'product_interest_list': customer.product_interest_list or [],
        'need_type_list': customer.need_type_list or [],
        'intent_list': customer.intent_list or [],
        'intent_detail_list': customer.intent_detail_list or [],
        'conversations': conversations,
        # Reference prices & specs
        'ref_price_count': ref_price_count,
        'ref_brand_count': ref_brand_count,
        'ref_prices_for_customer': ref_prices_for_customer,
        'product_spec': product_spec,
    }

    return render(request, 'core/sales_customer_detail.html', context)


@login_required
@company_required
@require_http_methods(["GET"])
def sales_lead_detail(request, lead_id):
    """
    Chi tiết 1 Lead: info, activities timeline, quotes
    URL: /sales/lead/<uuid>/
    """
    lead = get_object_or_404(
        scope_queryset(
            SalesLead.objects.select_related('customer', 'product', 'assigned_to'),
            request,
        ),
        id=lead_id
    )

    activities = SalesActivity.objects.filter(
        lead=lead
    ).select_related('performed_by').order_by('-created_at')

    quotes = PriceQuote.objects.filter(
        lead=lead
    ).select_related('product', 'product_config').order_by('-created_at')

    from .sales_profile_fields import vocabulary_for
    profile = _conversation_profile(request, [lead.conversation_id], [lead.customer.phone])

    context = {
        **_summary_context(profile, vocabulary_for(request.company).get('industry', '')),
        'lead': lead,
        'customer': lead.customer,
        'activities': activities,
        'quotes': quotes,
        'status_choices': SalesLead.STATUS_CHOICES,
    }

    return render(request, 'core/sales_lead_detail.html', context)


# ==================================================================
# CSV Export / Import — FileDBchuan format
# ==================================================================

@login_required
@company_required
def sales_export_csv(request):
    """
    GET /sales/export-csv/
    Export all SalesCustomer to beautifully formatted XLSX.
    """
    from django.http import HttpResponse
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
    from openpyxl.utils import get_column_letter

    wb = Workbook()
    ws = wb.active
    ws.title = 'Khách hàng'

    # ── Styles ──
    header_fill = PatternFill(start_color='1E3A5F', end_color='1E3A5F', fill_type='solid')
    header_font = Font(name='Arial', size=11, bold=True, color='FFFFFF')
    header_align = Alignment(horizontal='center', vertical='center', wrap_text=True)

    data_font = Font(name='Arial', size=10)
    data_align = Alignment(vertical='top', wrap_text=True)
    center_align = Alignment(horizontal='center', vertical='top', wrap_text=True)

    thin_border = Border(
        left=Side(style='thin', color='D0D5DD'),
        right=Side(style='thin', color='D0D5DD'),
        top=Side(style='thin', color='D0D5DD'),
        bottom=Side(style='thin', color='D0D5DD'),
    )

    row_even_fill = PatternFill(start_color='F0F4F8', end_color='F0F4F8', fill_type='solid')
    row_odd_fill = PatternFill(fill_type=None)

    # Need type colors
    need_colors = {
        'Mua hàng mới': PatternFill(start_color='DCFCE7', end_color='DCFCE7', fill_type='solid'),
        'Hỏi giá': PatternFill(start_color='FEF3C7', end_color='FEF3C7', fill_type='solid'),
        'Sửa chữa': PatternFill(start_color='FEE2E2', end_color='FEE2E2', fill_type='solid'),
        'Bảo hành': PatternFill(start_color='FED7AA', end_color='FED7AA', fill_type='solid'),
        'Tìm cửa hàng': PatternFill(start_color='E0E7FF', end_color='E0E7FF', fill_type='solid'),
        'Không rõ nhu cầu': PatternFill(start_color='F3F4F6', end_color='F3F4F6', fill_type='solid'),
    }

    phone_font = Font(name='Arial', size=10, color='1D4ED8')

    # ── Headers ──
    headers = [
        'Họ tên', 'SĐT', 'Địa chỉ', 'Nguồn', 'Cửa hàng',
        'SP quan tâm', 'Cấu hình', 'Dung lượng',
        'Budget min', 'Budget max', 'Nhu cầu', 'Tổng chi tiêu',
        'Liên hệ gần nhất', 'Ngày tạo', 'Ghi chú',
        'Dung lượng SP', 'Giá tham khảo',
        'Màn hình', 'Chip', 'RAM', 'ROM', 'Cam sau', 'Cam trước',
    ]

    # Column widths
    col_widths = [18, 16, 20, 12, 28, 22, 25, 12, 14, 14, 15, 14, 16, 16, 20, 12, 28, 30, 30, 10, 18, 30, 30]

    for col_idx, (header, width) in enumerate(zip(headers, col_widths), 1):
        cell = ws.cell(row=1, column=col_idx, value=header)
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = header_align
        cell.border = thin_border
        ws.column_dimensions[get_column_letter(col_idx)].width = width

    # ── Data ──
    customers = scope_queryset(SalesCustomer.objects.all(), request).order_by(
        F('last_contact_at').desc(nulls_last=True),
        F('updated_at').desc(nulls_last=True),
    )

    for row_idx, c in enumerate(customers, 2):
        spec = _get_spec_for_customer(c)
        ref_price_text = _get_ref_price_text(c)

        # Normalize phone
        phone_raw = c.phone or ''
        if phone_raw:
            phone_clean = phone_raw.replace('.0', '').strip()
            if phone_clean.isdigit() and len(phone_clean) == 9:
                phone_clean = '0' + phone_clean
            phone_raw = phone_clean

        need_display = c.get_need_type_latest_display() if c.need_type_latest else ''

        row_data = [
            c.name or '',
            phone_raw,
            c.address or '',
            c.get_source_display() if c.source else '',
            c.get_preferred_store_display() if c.preferred_store else '',
            c.product_interest_latest or '',
            c.preferred_config or '',
            c.preferred_storage or '',
            int(c.budget_min) if c.budget_min else None,
            int(c.budget_max) if c.budget_max else None,
            need_display,
            int(c.total_spent) if c.total_spent else 0,
            format_local_datetime(c.last_contact_at),
            format_local_datetime(c.created_at),
            c.notes or '',
            c.preferred_storage or '',
            ref_price_text,
            (spec.man_hinh or '') if spec else '',
            (spec.chip or '') if spec else '',
            (spec.ram or '') if spec else '',
            (spec.rom_specs or '') if spec else '',
            (spec.camera_sau or '') if spec else '',
            (spec.camera_truoc or '') if spec else '',
        ]

        bg_fill = row_even_fill if row_idx % 2 == 0 else row_odd_fill

        for col_idx, value in enumerate(row_data, 1):
            cell = ws.cell(row=row_idx, column=col_idx, value=value)
            cell.font = data_font
            cell.alignment = data_align
            cell.border = thin_border
            if bg_fill.fill_type:
                cell.fill = bg_fill

        # Phone column: text format + blue color
        phone_cell = ws.cell(row=row_idx, column=2)
        phone_cell.font = phone_font
        phone_cell.number_format = '@'  # Text format
        phone_cell.alignment = center_align

        # Budget columns: VNĐ number format
        for budget_col in [9, 10, 12]:
            budget_cell = ws.cell(row=row_idx, column=budget_col)
            if budget_cell.value is not None and budget_cell.value != 0:
                budget_cell.number_format = '#,##0'
            budget_cell.alignment = center_align

        # Need type: colored background
        need_cell = ws.cell(row=row_idx, column=11)
        need_cell.alignment = center_align
        if need_display in need_colors:
            need_cell.fill = need_colors[need_display]
            need_cell.font = Font(name='Arial', size=10, bold=True)

        # Center-align some columns
        for center_col in [4, 5, 8, 13, 14, 16, 20]:
            ws.cell(row=row_idx, column=center_col).alignment = center_align

    # ── Freeze top row ──
    ws.freeze_panes = 'A2'

    # ── Auto-filter ──
    ws.auto_filter.ref = f'A1:{get_column_letter(len(headers))}{ws.max_row}'

    # ── Row height ──
    ws.row_dimensions[1].height = 32
    for r in range(2, ws.max_row + 1):
        ws.row_dimensions[r].height = 22

    # ── Response ──
    response = HttpResponse(
        content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
    )
    filename = 'KhachHang_DB_{}.xlsx'.format(
        format_local_datetime(timezone.now(), fmt='%Y%m%d_%H%M')
    )
    response['Content-Disposition'] = f'attachment; filename="{filename}"'
    wb.save(response)
    return response


@login_required
@company_required
@require_http_methods(["POST"])
def sales_sync_gsheet(request):
    """POST /sales/sync-gsheet/ — Start async sync for master + daily workbook"""
    denied = require_sales_write(request)
    if denied is not None:
        return denied

    from .gsheet_sync import start_sheet_targets_background
    try:
        result = start_sheet_targets_background()
        return JsonResponse(result)
    except Exception as exc:
        return JsonResponse({
            'ok': False,
            'error': str(exc),
            'message': 'Sync Google Sheet thất bại',
        }, status=500)


@login_required
@company_required
@require_http_methods(["POST"])
def sales_sync_gsheet_master(request):
    """POST /sales/sync-gsheet/master/ — Start async sync for the master workbook"""
    denied = require_sales_write(request)
    if denied is not None:
        return denied

    from .gsheet_sync import start_master_sync_background
    try:
        result = start_master_sync_background()
        return JsonResponse(result)
    except Exception as exc:
        return JsonResponse({
            'ok': False,
            'error': str(exc),
            'message': 'Sync Google Sheet master thất bại',
        }, status=500)


@login_required
@company_required
@require_http_methods(["POST"])
def sales_sync_gsheet_daily(request):
    """POST /sales/sync-gsheet/daily/ — Start async sync for the daily workbook"""
    denied = require_sales_write(request)
    if denied is not None:
        return denied

    from .gsheet_sync import start_daily_sync_background
    try:
        result = start_daily_sync_background()
        return JsonResponse(result)
    except Exception as exc:
        return JsonResponse({
            'ok': False,
            'error': str(exc),
            'message': 'Sync Google Sheet daily thất bại',
        }, status=500)


@login_required
@company_required
@require_http_methods(["GET"])
def sales_sync_gsheet_daily_status(request):
    """GET /sales/sync-gsheet/daily/status/ — Read async status for the daily workbook"""
    from .gsheet_sync import get_daily_sync_status
    try:
        return JsonResponse(get_daily_sync_status())
    except Exception as exc:
        return JsonResponse({
            'ok': False,
            'state': 'failed',
            'error': str(exc),
            'message': 'Không đọc được trạng thái sync daily',
        }, status=500)


@login_required
@company_required
@require_http_methods(["GET"])
def sales_sync_gsheet_status(request):
    """GET /sales/sync-gsheet/status/ — Read async status for the combined Google Sheet sync"""
    from .gsheet_sync import get_sheet_targets_sync_status
    try:
        return JsonResponse(get_sheet_targets_sync_status())
    except Exception as exc:
        return JsonResponse({
            'ok': False,
            'state': 'failed',
            'error': str(exc),
            'message': 'Không đọc được trạng thái sync Google Sheet',
        }, status=500)


@login_required
@company_required
@require_http_methods(["POST"])
def sales_import_csv(request):
    """
    POST /sales/import-csv/
    Import SalesCustomer from CSV. Match by SĐT (phone).
    """
    import csv
    import io
    from django.http import JsonResponse

    denied = require_sales_write(request)
    if denied is not None:
        return denied

    company, _sees_all = request_scope(request)
    # Import là thao tác ghi, nên phải biết ghi vào workspace nào. Quản trị
    # viên đang xem toàn hệ thống chưa chọn workspace thì không có câu trả lời,
    # và đoán bừa sẽ sinh ra hồ sơ không thuộc về ai — vô hình với mọi nhân sự.
    if company is None:
        return JsonResponse({
            'ok': False,
            'error': 'Hãy chọn một workspace cụ thể ở thanh bên trước khi import.',
        }, status=409)

    csv_file = request.FILES.get('csv_file')
    if not csv_file:
        return JsonResponse({'ok': False, 'error': 'Chưa chọn file CSV'})

    try:
        content = csv_file.read().decode('utf-8-sig')
    except UnicodeDecodeError:
        content = csv_file.read().decode('latin-1')

    reader = csv.DictReader(io.StringIO(content))

    created = 0
    updated = 0
    skipped = 0
    errors = []

    for i, row in enumerate(reader, start=2):
        phone = (row.get('SĐT') or row.get('SDT') or '').strip()
        name = (row.get('Họ tên') or row.get('Ho ten') or '').strip()

        if not phone and not name:
            skipped += 1
            continue

        # Prepare data
        data = {}
        if name:
            data['name'] = name
        if row.get('Địa chỉ', '').strip():
            data['address'] = row['Địa chỉ'].strip()
        if row.get('Cửa hàng', '').strip() or row.get('Cửa hàng ', '').strip():
            store_text = (row.get('Cửa hàng') or row.get('Cửa hàng ')).strip()
            norm = SalesCustomer.normalize_store(store_text)
            if norm:
                data['preferred_store'] = norm
        if row.get('SP quan tâm mới nhất', '').strip():
            data['product_interest_latest'] = row['SP quan tâm mới nhất'].strip()
        if row.get('Cấu hình mong muốn', '').strip():
            data['preferred_config'] = row['Cấu hình mong muốn'].strip()
        if row.get('Dung lượng mong muốn', '').strip():
            data['preferred_storage'] = row['Dung lượng mong muốn'].strip()
        if row.get('Nhu cầu mới nhất', '').strip():
            data['need_type_latest'] = row['Nhu cầu mới nhất'].strip()
        if row.get('Ghi chú', '').strip():
            data['notes'] = row['Ghi chú'].strip()

        # Parse budget
        for field, key in [('budget_min', 'Budget min'), ('budget_max', 'Budget max')]:
            val = (row.get(key) or '').strip().replace('.', '').replace(',', '')
            if val:
                try:
                    data[field] = int(val)
                except ValueError:
                    pass

        # Parse total_spent
        spent_val = (row.get('Tổng chi tiêu') or '').strip().replace('.', '').replace(',', '')
        if spent_val:
            try:
                data['total_spent'] = int(spent_val)
            except ValueError:
                pass

        # Source mapping
        source_text = (row.get('Nguồn') or '').strip().lower()
        source_map = {
            'facebook': 'facebook', 'fb': 'facebook', 'facebook messenger': 'facebook',
            'zalo': 'zalo',
            'website': 'web', 'web': 'web',
            'cửa hàng': 'walk_in', 'walk_in': 'walk_in',
            'giới thiệu': 'referral', 'referral': 'referral',
            'quảng cáo': 'ads', 'ads': 'ads',
            'hotline': 'hotline',
        }
        if source_text in source_map:
            data['source'] = source_map[source_text]

        if not data:
            skipped += 1
            continue

        try:
            if phone:
                # Tra theo cả công ty lẫn SĐT. ``update_or_create(phone=...)``
                # trần sẽ trúng hồ sơ cùng số của workspace khác rồi ghi đè lên
                # đó — SĐT chỉ duy nhất trong phạm vi một công ty.
                obj, is_created = SalesCustomer.objects.update_or_create(
                    company=company,
                    phone=phone,
                    defaults=dict(data),
                )
            else:
                # Không có SĐT thì để trống, định danh bổ sung sau khi khách
                # cho số. Chỗ này từng sinh SĐT giả dạng "unknown_5_142233":
                # rác vĩnh viễn trong dữ liệu và trong cả Google Sheet.
                obj = SalesCustomer.objects.create(
                    company=company,
                    phone='',
                    **dict(data),
                )
                is_created = True

            if is_created:
                created += 1
            else:
                updated += 1
        except Exception as e:
            errors.append(f"Row {i}: {str(e)[:80]}")
            skipped += 1

    return JsonResponse({
        'ok': True,
        'created': created,
        'updated': updated,
        'skipped': skipped,
        'errors': errors[:20],
        'message': f'Import xong! Tạo mới: {created}, Cập nhật: {updated}, Bỏ qua: {skipped}',
    })


def _get_spec_for_customer(customer):
    """Helper: get ProductSpec for customer's product interest"""
    from .product_models import ProductSpec

    product = _find_product_for_interest_name(customer.product_interest_latest)
    if product:
        return ProductSpec.objects.filter(product=product).first()
    return None


def _get_ref_price_text(customer):
    """Helper: get reference price range text"""
    from .product_models import ReferencePrice

    interest = customer.product_interest_latest
    if not interest:
        return ''

    normalized = _normalize_interest_text(interest)

    prices = ReferencePrice.objects.filter(
        model_name__iexact=normalized
    ).order_by('price')

    if not prices.exists():
        return ''

    items = [f"{p.rom}: {p.get_price_display()}" for p in prices[:5]]
    return '\n'.join(items)


@login_required
@company_required
@require_http_methods(["GET"])
def sales_report(request):
    """
    Báo cáo khách hàng theo kỳ, viết để đưa cho chủ doanh nghiệp đọc.
    URL: /sales/report/  (?format=csv tải danh sách khách để lại SĐT trong kỳ)
    """
    from .customer_report import PERIOD_CHOICES, build_report, resolve_period
    from .sales_profile_fields import vocabulary_for

    period = resolve_period(request.GET)

    if request.GET.get('format') == 'csv':
        return _sales_report_csv(request, period)

    context = build_report(request, period, request.company)
    context.update({
        'vocab': vocabulary_for(request.company),
        'period_choices': PERIOD_CHOICES,
        'generated_at': timezone.localtime(),
    })
    return render(request, 'core/sales_report.html', context)


def _sales_report_csv(request, period):
    """Toàn bộ khách để lại SĐT trong kỳ — không cắt như bảng trên trang."""
    import csv
    from django.http import HttpResponse
    from .models import Customer, Conversation

    start, end = period.bounds()
    conversations = scope_queryset(Conversation.objects.all(), request).filter(
        created_at__gte=start, created_at__lt=end,
    )
    customers = (
        scope_queryset(Customer.objects.all(), request)
        .filter(conversation__in=conversations)
        .exclude(phone='')
        .select_related('conversation')
        .order_by('-conversation__created_at')
    )
    status_labels = dict(SalesLead.STATUS_CHOICES)
    status_by_phone = dict(
        scope_queryset(SalesLead.objects.all(), request)
        .filter(customer__phone__in=customers.values('phone'))
        .order_by('updated_at')
        .values_list('customer__phone', 'status')
    )

    response = HttpResponse(content_type='text/csv; charset=utf-8')
    filename = f'khach-de-lai-sdt_{period.start:%Y%m%d}-{period.end:%Y%m%d}.csv'
    response['Content-Disposition'] = f'attachment; filename="{filename}"'
    # BOM để Excel trên Windows mở đúng tiếng Việt thay vì ra ký tự rác.
    response.write('﻿')
    writer = csv.writer(response)
    writer.writerow(['Ngày nhắn đầu', 'Tên', 'SĐT', 'Nhu cầu', 'Địa chỉ', 'Trạng thái'])
    for c in customers.iterator():
        status = status_by_phone.get(c.phone)
        writer.writerow([_csv_cell(v) for v in (
            format_local_datetime(c.conversation.created_at, '%d/%m/%Y %H:%M'),
            c.name,
            c.phone,
            c.needs_latest,
            c.address,
            status_labels.get(status, status) if status else 'Chưa có cơ hội',
        )])
    return response


def _csv_cell(value):
    """
    Tên và nhu cầu là chữ khách tự gõ. Ô bắt đầu bằng = + - @ bị Excel chạy
    như công thức, nên chèn dấu nháy để nó chỉ là chữ.
    """
    value = '' if value is None else str(value)
    if value[:1] in ('=', '+', '-', '@', '\t', '\r'):
        return "'" + value
    return value
