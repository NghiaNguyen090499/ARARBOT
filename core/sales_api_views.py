"""
Sales API Views — CRUD endpoints cho frontend AJAX
"""
import json
from django.http import JsonResponse
from django.shortcuts import get_object_or_404
from django.contrib.auth.decorators import login_required
from django.views.decorators.http import require_http_methods
from django.utils import timezone
from django.db.models import Sum

from .company_scope import company_required, scope_queryset
from .permissions import require_sales_write
from .sales_models import SalesCustomer, SalesLead, SalesActivity, PriceQuote
from .kpi import (
    HUMAN_TOUCH_ACTIVITY_TYPES,
    QUALIFIED_LEAD_STATUSES,
    mark_first_human_followup,
    mark_full_db_if_ready,
    mark_address_collected,
    mark_lead_created,
    mark_lead_qualified,
    mark_need_collected,
    mark_phone_collected,
)
from .utils import format_local_datetime


def _json_body(request):
    try:
        data = json.loads(request.body or b'{}')
    except json.JSONDecodeError:
        return None, JsonResponse({'ok': False, 'error': 'Invalid JSON'}, status=400)
    if not isinstance(data, dict):
        return None, JsonResponse({'ok': False, 'error': 'JSON body must be an object'}, status=400)
    return data, None


@login_required
@company_required
@require_http_methods(["POST"])
def api_lead_change_status(request, lead_id):
    """POST /api_dashboard/sales/lead/<uuid>/status/"""
    denied = require_sales_write(request)
    if denied is not None:
        return denied

    lead = get_object_or_404(
        scope_queryset(SalesLead.objects.all(), request), id=lead_id
    )
    data, error_response = _json_body(request)
    if error_response:
        return error_response
    new_status = data.get('status', '')

    valid_statuses = [s[0] for s in SalesLead.STATUS_CHOICES]
    if new_status not in valid_statuses:
        return JsonResponse({'error': f'Invalid status: {new_status}'}, status=400)

    old_status = lead.status
    if old_status == new_status:
        return JsonResponse({'ok': True, 'message': 'Không thay đổi'})

    lead.status = new_status
    if new_status in ('won', 'lost', 'dormant') and not lead.closed_at:
        lead.closed_at = timezone.now()
    elif new_status not in ('won', 'lost', 'dormant'):
        lead.closed_at = None

    # Lost reason
    if new_status == 'lost':
        lead.lost_reason = data.get('lost_reason', '')
        lead.lost_note = data.get('lost_note', '')

    # Won deal value
    if new_status == 'won' and data.get('deal_value'):
        try:
            lead.deal_value = int(data['deal_value'])
        except (ValueError, TypeError):
            pass

    lead.save()

    # Log activity
    activity = SalesActivity.objects.create(
        lead=lead,
        activity_type='status_change',
        description=f'Đổi trạng thái: {old_status} → {new_status}',
        performed_by=request.user,
        old_status=old_status,
        new_status=new_status,
    )
    mark_first_human_followup(
        lead,
        source='sales_status_change',
        actor_type='human',
        metadata={'activity_id': str(activity.id), 'old_status': old_status, 'new_status': new_status},
    )
    if new_status in QUALIFIED_LEAD_STATUSES:
        mark_lead_qualified(
            lead,
            source='sales_status_change',
            actor_type='human',
            metadata={'activity_id': str(activity.id), 'old_status': old_status, 'new_status': new_status},
        )

    # Update customer last_contact_at
    lead.customer.last_contact_at = timezone.now()
    lead.customer.save(update_fields=['last_contact_at', 'updated_at'])

    return JsonResponse({
        'ok': True,
        'old_status': old_status,
        'new_status': new_status,
        'lead_score': lead.lead_score,
        'temperature': lead.temperature,
    })


@login_required
@company_required
@require_http_methods(["POST"])
def api_lead_add_activity(request, lead_id):
    """POST /api_dashboard/sales/lead/<uuid>/activity/"""
    denied = require_sales_write(request)
    if denied is not None:
        return denied

    lead = get_object_or_404(
        scope_queryset(SalesLead.objects.all(), request), id=lead_id
    )
    data, error_response = _json_body(request)
    if error_response:
        return error_response

    activity_type = data.get('activity_type', 'note')
    description = data.get('description', '').strip()

    if not description:
        return JsonResponse({'error': 'Nội dung không được trống'}, status=400)

    valid_types = [t[0] for t in SalesActivity.TYPE_CHOICES]
    if activity_type not in valid_types:
        activity_type = 'note'

    activity = SalesActivity.objects.create(
        lead=lead,
        activity_type=activity_type,
        description=description,
        performed_by=request.user,
    )
    if activity_type in HUMAN_TOUCH_ACTIVITY_TYPES:
        mark_first_human_followup(
            lead,
            source='sales_activity',
            actor_type='human',
            metadata={'activity_id': str(activity.id), 'activity_type': activity_type},
        )

    # Update customer last_contact_at
    lead.customer.last_contact_at = timezone.now()
    lead.customer.save(update_fields=['last_contact_at', 'updated_at'])

    return JsonResponse({
        'ok': True,
        'activity_id': str(activity.id),
        'activity_type': activity.get_activity_type_display(),
        'created_at': activity.created_at.strftime('%d/%m %H:%M'),
    })


@login_required
@company_required
@require_http_methods(["POST"])
def api_lead_set_followup(request, lead_id):
    """POST /api_dashboard/sales/lead/<uuid>/follow-up/"""
    denied = require_sales_write(request)
    if denied is not None:
        return denied

    lead = get_object_or_404(
        scope_queryset(SalesLead.objects.all(), request), id=lead_id
    )
    data, error_response = _json_body(request)
    if error_response:
        return error_response

    followup_str = data.get('next_follow_up', '')
    note = data.get('note', '').strip()

    if not followup_str:
        # Clear follow-up
        lead.next_follow_up = None
        lead.save(update_fields=['next_follow_up', 'updated_at'])
        return JsonResponse({'ok': True, 'message': 'Đã xoá lịch follow-up'})

    try:
        from django.utils.dateparse import parse_datetime
        followup_dt = parse_datetime(followup_str)
        if not followup_dt:
            from datetime import datetime
            followup_dt = datetime.fromisoformat(followup_str)
    except (ValueError, TypeError):
        return JsonResponse({'error': 'Ngày không hợp lệ'}, status=400)

    lead.next_follow_up = followup_dt
    lead.save(update_fields=['next_follow_up', 'updated_at'])

    # Log activity
    activity = SalesActivity.objects.create(
        lead=lead,
        activity_type='follow_up',
        description=f'Đặt lịch follow-up: {followup_dt.strftime("%d/%m/%Y %H:%M")}' + (f' — {note}' if note else ''),
        performed_by=request.user,
    )
    mark_first_human_followup(
        lead,
        source='sales_follow_up',
        actor_type='human',
        metadata={'activity_id': str(activity.id), 'next_follow_up': followup_dt.isoformat()},
    )

    return JsonResponse({
        'ok': True,
        'next_follow_up': followup_dt.strftime('%d/%m/%Y %H:%M'),
    })


@login_required
@company_required
@require_http_methods(["POST"])
def api_customer_create_lead(request, customer_id):
    """POST /api_dashboard/sales/customer/<uuid>/lead/"""
    denied = require_sales_write(request)
    if denied is not None:
        return denied

    customer = get_object_or_404(
        scope_queryset(SalesCustomer.objects.all(), request), id=customer_id
    )
    data, error_response = _json_body(request)
    if error_response:
        return error_response

    need_type = data.get('need_type', 'inquiry')
    product_text = data.get('product_interest_text', '').strip()
    detail = data.get('customer_need_detail', '').strip()
    priority = data.get('priority', 'medium')

    valid_needs = [n[0] for n in SalesLead.NEED_TYPE_CHOICES]
    if need_type not in valid_needs:
        need_type = 'inquiry'

    lead = SalesLead.objects.create(
        customer=customer,
        need_type=need_type,
        product_interest_text=product_text,
        customer_need_detail=detail,
        priority=priority,
        status='new',
        source_channel=customer.source,
    )

    # Log activity
    activity = SalesActivity.objects.create(
        lead=lead,
        activity_type='note',
        description=f'Lead mới tạo thủ công: {lead.get_need_type_display()} — {product_text or "(chưa rõ SP)"}',
        performed_by=request.user,
    )
    mark_lead_created(
        lead,
        source='sales_manual_create',
        metadata={'activity_id': str(activity.id), 'need_type': need_type, 'product': product_text},
    )
    mark_full_db_if_ready(sales_customer=customer, lead=lead, source='sales_manual_create')

    return JsonResponse({
        'ok': True,
        'lead_id': str(lead.id),
        'message': f'Đã tạo lead mới cho {customer.name or customer.phone}',
    })


@login_required
@company_required
@require_http_methods(["POST"])
def api_customer_update(request, customer_id):
    """POST /api_dashboard/sales/customer/<uuid>/update/"""
    denied = require_sales_write(request)
    if denied is not None:
        return denied

    customer = get_object_or_404(
        scope_queryset(SalesCustomer.objects.all(), request), id=customer_id
    )
    data, error_response = _json_body(request)
    if error_response:
        return error_response

    updatable_fields = ['name', 'email', 'phone', 'address', 'preferred_store', 'notes']
    updated = []
    for field in updatable_fields:
        if field in data:
            setattr(customer, field, data[field])
            updated.append(field)

    if updated:
        customer.save(update_fields=updated + ['updated_at'])
        if 'phone' in updated and customer.phone:
            mark_phone_collected(sales_customer=customer, phone=customer.phone, source='sales_customer_update', actor_type='human')
        if 'address' in updated and customer.address:
            mark_address_collected(sales_customer=customer, address=customer.address, source='sales_customer_update', actor_type='human')
        if customer.need_type_latest or customer.need_type_list:
            mark_need_collected(sales_customer=customer, need=customer.need_type_latest, source='sales_customer_update', actor_type='human')
        mark_full_db_if_ready(sales_customer=customer, source='sales_customer_update')

    return JsonResponse({
        'ok': True,
        'updated_fields': updated,
    })


@login_required
@company_required
@require_http_methods(["GET"])
def api_sales_kpi(request):
    """GET /api_dashboard/sales/kpi/ — KPI tổng quan"""
    from django.db.models import F
    from datetime import timedelta

    now = timezone.now()
    month_start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)

    # This month
    leads_this_month = scope_queryset(SalesLead.objects.all(), request).filter(
        created_at__gte=month_start
    )
    won_this_month = leads_this_month.filter(status='won')
    lost_this_month = leads_this_month.filter(status='lost')

    total_month = leads_this_month.count()
    won_count = won_this_month.count()
    lost_count = lost_this_month.count()

    conversion_rate = round((won_count / total_month * 100), 1) if total_month > 0 else 0

    revenue_month = won_this_month.aggregate(
        total=Sum('deal_value')
    )['total'] or 0

    # Overdue follow-ups
    overdue_leads = scope_queryset(SalesLead.objects.all(), request).filter(
        next_follow_up__lt=now,
        status__in=('new', 'contacted', 'qualified', 'proposal', 'negotiation', 'deposit')
    ).count()

    # Uncontacted new leads
    uncontacted = (
        scope_queryset(SalesLead.objects.all(), request).filter(status='new').count()
    )

    # Hot leads (score >= 60)
    # Can't easily filter by property, do it in Python for small datasets
    open_leads = list(scope_queryset(SalesLead.objects.all(), request).filter(
        status__in=('new', 'contacted', 'qualified', 'proposal', 'negotiation', 'deposit')
    ).select_related('customer')[:100])
    hot_leads = sum(1 for l in open_leads if l.lead_score >= 60)

    # Avg days to close
    closed_leads = scope_queryset(SalesLead.objects.all(), request).filter(
        status='won', closed_at__isnull=False, created_at__isnull=False
    ).values_list('created_at', 'closed_at')
    if closed_leads:
        avg_days = sum((c[1] - c[0]).days for c in closed_leads) / len(closed_leads)
    else:
        avg_days = 0

    return JsonResponse({
        'ok': True,
        'period': 'month',
        'total_leads': total_month,
        'won': won_count,
        'lost': lost_count,
        'conversion_rate': conversion_rate,
        'revenue': float(revenue_month),
        'overdue_followups': overdue_leads,
        'uncontacted_new': uncontacted,
        'hot_leads': hot_leads,
        'avg_days_to_close': round(avg_days, 1),
    })


# ============================================================
# EXPORT — CSV cho Google Sheets / Excel
# ============================================================

@login_required
@company_required
@require_http_methods(["GET"])
def export_sales_customers_csv(request):
    """GET /sales/export/customers/ → CSV UTF-8 BOM (mở được ngay trên Google Sheets)"""
    import csv
    from django.http import HttpResponse

    response = HttpResponse(content_type='text/csv; charset=utf-8-sig')
    response['Content-Disposition'] = 'attachment; filename="sales_customers.csv"'
    # BOM for Excel/Google Sheets Vietnamese
    response.write('\ufeff')

    writer = csv.writer(response)
    writer.writerow([
        'Họ tên', 'SĐT', 'Email', 'Giới tính', 'Địa chỉ',
        'Nguồn', 'Cửa hàng ưa thích',
        'SP quan tâm mới nhất', 'Cấu hình mong muốn', 'Dung lượng mong muốn',
        'Budget min', 'Budget max',
        'Nhu cầu mới nhất', 'Intent mới nhất',
        'Tổng đơn', 'Tổng chi tiêu',
        'Liên hệ gần nhất', 'Ngày tạo', 'Ghi chú',
    ])

    customers = scope_queryset(SalesCustomer.objects.all(), request).order_by('-updated_at')
    for c in customers:
        writer.writerow([
            c.name, c.phone, c.email, c.get_gender_display(),
            c.address, c.get_source_display(), c.preferred_store,
            c.product_interest_latest, c.preferred_config, c.preferred_storage,
            c.budget_min or '', c.budget_max or '',
            c.need_type_latest, c.intent_latest,
            c.total_orders, c.total_spent,
            format_local_datetime(c.last_contact_at),
            format_local_datetime(c.created_at),
            c.notes,
        ])

    return response


@login_required
@company_required
@require_http_methods(["GET"])
def export_sales_leads_csv(request):
    """GET /sales/export/leads/ → CSV UTF-8 BOM"""
    import csv
    from django.http import HttpResponse

    response = HttpResponse(content_type='text/csv; charset=utf-8-sig')
    response['Content-Disposition'] = 'attachment; filename="sales_leads.csv"'
    response.write('\ufeff')

    writer = csv.writer(response)
    writer.writerow([
        'Khách hàng', 'SĐT', 'Nhu cầu', 'Sản phẩm',
        'Cấu hình', 'Dung lượng', 'Budget min', 'Budget max',
        'Trạng thái', 'Ưu tiên', 'Chi nhánh',
        'Người phụ trách', 'Kênh nguồn', 'Intent',
        'Giá trị đơn', 'Lý do mất',
        'Follow-up', 'Ngày tạo', 'Ngày cập nhật',
        'Lead Score', 'Temperature',
    ])

    leads = scope_queryset(SalesLead.objects.all(), request).select_related(
        'customer', 'product', 'assigned_to'
    ).order_by('-updated_at')

    for l in leads:
        writer.writerow([
            l.customer.name or l.customer.phone,
            l.customer.phone,
            l.get_need_type_display(),
            l.product_interest_text or (l.product.base_name if l.product else ''),
            l.preferred_config, l.preferred_storage,
            l.budget_min or '', l.budget_max or '',
            l.get_status_display(), l.get_priority_display(),
            l.store, l.assigned_to or '',
            l.source_channel, l.source_intent,
            l.deal_value or '',
            l.get_lost_reason_display() if l.lost_reason else '',
            format_local_datetime(l.next_follow_up),
            format_local_datetime(l.created_at),
            format_local_datetime(l.updated_at),
            l.lead_score, l.temperature,
        ])

    return response


# ============================================================
# CONFIG SEARCH & LINK — Liên kết cấu hình với ProductConfig
# ============================================================

@login_required
@company_required
@require_http_methods(["GET"])
def api_config_search(request):
    """
    GET /api_dashboard/sales/config-search/?q=iphone+256
    Tìm kiếm ProductConfig theo tên, trả về danh sách để chọn.
    """
    from .product_models import ProductConfig
    q = request.GET.get('q', '').strip()
    if len(q) < 2:
        return JsonResponse({'results': []})

    # Fuzzy search by words
    configs = ProductConfig.objects.filter(
        ten_san_pham__icontains=q,
        is_available=True,
    ).select_related('product')[:20]

    results = []
    for cfg in configs:
        results.append({
            'id': str(cfg.id),
            'ten_san_pham': cfg.ten_san_pham,
            'cau_hinh': cfg.cau_hinh[:100] if cfg.cau_hinh else '',
            'gia_ban': float(cfg.gia_ban) if cfg.gia_ban else None,
            'product_id': str(cfg.product_id) if cfg.product_id else None,
            'product_name': cfg.product.base_name if cfg.product else '',
            'is_available': cfg.is_available,
        })

    return JsonResponse({'results': results})


@login_required
@company_required
@require_http_methods(["POST"])
def api_interest_link_config(request, interest_id):
    """
    POST /api_dashboard/sales/interest/<uuid>/link-config/
    Liên kết SalesProductInterest với ProductConfig cụ thể.
    Body: { "config_id": "uuid" }
    """
    denied = require_sales_write(request)
    if denied is not None:
        return denied

    from .sales_models import SalesProductInterest
    from .product_models import ProductConfig

    interest = get_object_or_404(
        scope_queryset(
            SalesProductInterest.objects.all(), request, field='customer__company'
        ),
        id=interest_id,
    )
    data, error_response = _json_body(request)
    if error_response:
        return error_response
    config_id = data.get('config_id', '')

    if not config_id:
        # Unlink
        interest.config = None
        interest.save(update_fields=['config', 'updated_at'])
        return JsonResponse({'ok': True, 'message': 'Đã gỡ liên kết cấu hình'})

    config = get_object_or_404(ProductConfig, id=config_id)

    # Also update product if not set
    if config.product and not interest.product_id:
        interest.product = config.product

    interest.config = config
    if config.gia_ban:
        interest.price_at_inquiry = config.gia_ban
    if not interest.preferred_config_text:
        interest.preferred_config_text = (config.ten_san_pham or '')[:255]
    interest.save()

    # === Sync to SalesCustomer if fields are empty ===
    customer = interest.customer
    updated_fields = []
    if not customer.preferred_config:
        customer.preferred_config = (config.ten_san_pham or '')[:255]
        updated_fields.append('preferred_config')
    if not customer.product_interest_latest and config.product:
        customer.product_interest_latest = config.product.base_name
        updated_fields.append('product_interest_latest')
    if updated_fields:
        updated_fields.append('updated_at')
        customer.save(update_fields=updated_fields)

    return JsonResponse({
        'ok': True,
        'config_name': config.ten_san_pham,
        'gia_ban': float(config.gia_ban) if config.gia_ban else None,
        'product_name': config.product.base_name if config.product else '',
        'synced_to_customer': bool(updated_fields),
    })


@login_required
@company_required
@require_http_methods(["GET"])
def api_product_specs(request, product_id):
    """
    GET /api_dashboard/sales/product/<uuid>/specs/
    Trả về specs của sản phẩm (màn hình, chip, RAM, ROM, camera, pin...).
    """
    from .product_models import Product

    product = get_object_or_404(Product, id=product_id)

    specs = {}
    try:
        ps = product.spec
        specs = {
            'man_hinh': ps.man_hinh or '',
            'chip': ps.chip or '',
            'ram': ps.ram or '',
            'rom': ps.rom_specs or '',
            'camera_truoc': ps.camera_truoc or '',
            'camera_sau': ps.camera_sau or '',
            'pin': ps.pin or '',
        }
    except ProductSpec.DoesNotExist:
        pass

    # Also return available configs
    configs = []
    for cfg in product.configs.filter(is_available=True).order_by('ten_san_pham'):
        configs.append({
            'id': str(cfg.id),
            'ten_san_pham': cfg.ten_san_pham,
            'cau_hinh': cfg.cau_hinh[:100] if cfg.cau_hinh else '',
            'gia_ban': float(cfg.gia_ban) if cfg.gia_ban else None,
        })

    return JsonResponse({
        'ok': True,
        'product_name': product.base_name,
        'brand': product.brand,
        'specs': specs,
        'configs': configs,
    })


# ============================================================
# PRODUCT SEARCH & CREATE INTEREST FROM TEXT
# ============================================================

@login_required
@company_required
@require_http_methods(["GET"])
def api_product_search(request):
    """
    GET /api_dashboard/sales/product-search/?q=iphone
    Tìm kiếm Product theo base_name, trả về danh sách để chọn.
    """
    from .product_models import Product
    q = request.GET.get('q', '').strip()
    if len(q) < 2:
        return JsonResponse({'results': []})

    products = Product.objects.filter(
        base_name__icontains=q,
        is_active=True,
    )[:20]

    results = []
    for p in products:
        configs_count = p.configs.filter(is_available=True).count()
        results.append({
            'id': str(p.id),
            'base_name': p.base_name,
            'brand': p.brand,
            'configs_count': configs_count,
        })

    return JsonResponse({'results': results})


@login_required
@company_required
@require_http_methods(["POST"])
def api_create_interest_from_text(request, customer_id):
    """
    POST /api_dashboard/sales/customer/<uuid>/create-interest/
    Tạo SalesProductInterest từ text + product_id.
    Body: { "product_id": "uuid", "original_text": "iphone 11" }
    
    Nếu chỉ gửi original_text (không có product_id), sẽ tự động tìm Product phù hợp.
    """
    denied = require_sales_write(request)
    if denied is not None:
        return denied

    from .sales_models import SalesProductInterest
    from .product_models import Product

    customer = get_object_or_404(
        scope_queryset(SalesCustomer.objects.all(), request), id=customer_id
    )
    data, error_response = _json_body(request)
    if error_response:
        return error_response

    product_id = data.get('product_id', '')
    original_text = data.get('original_text', '').strip()

    if not product_id and not original_text:
        return JsonResponse({'error': 'Cần product_id hoặc original_text'}, status=400)

    # Resolve product
    product = None
    if product_id:
        product = get_object_or_404(Product, id=product_id)
    else:
        # Normalize: strip suffixes like 'cũ', 'mới', 'chính hãng' before matching
        text_lower = _normalize_product_text(original_text.lower())
        # Try exact containment match
        candidates = Product.objects.filter(
            base_name__icontains=text_lower,
            is_active=True,
        ).order_by('base_name')[:1]
        if candidates:
            product = candidates[0]
        else:
            # Try reverse: product name in text (also normalized)
            for p in Product.objects.filter(is_active=True):
                p_normalized = _normalize_product_text(p.base_name.lower())
                if p_normalized in text_lower or text_lower in p_normalized:
                    product = p
                    break

    if not product:
        return JsonResponse({
            'ok': False,
            'error': f'Không tìm thấy sản phẩm phù hợp cho "{original_text}"',
            'need_manual_select': True,
        }, status=404)

    # Check if already exists (by customer + product, regardless of config)
    existing = SalesProductInterest.objects.filter(
        customer=customer, product=product
    ).first()
    if existing:
        return JsonResponse({
            'ok': True,
            'interest_id': str(existing.id),
            'product_name': product.base_name,
            'message': 'Đã tồn tại, mở liên kết cấu hình',
            'already_exists': True,
        })

    # Create new SalesProductInterest
    interest = SalesProductInterest.objects.create(
        customer=customer,
        product=product,
        config=None,
        interest_level='interested',
        original_text=original_text,
        first_asked_at=customer.last_contact_at or customer.created_at,
        last_asked_at=timezone.now(),
    )

    return JsonResponse({
        'ok': True,
        'interest_id': str(interest.id),
        'product_name': product.base_name,
        'message': f'Đã tạo liên kết SP: {product.base_name}',
        'already_exists': False,
    })


@login_required
@company_required
@require_http_methods(["POST"])
def api_auto_link_configs(request, customer_id):
    """
    POST /api_dashboard/sales/customer/<uuid>/auto-link-configs/
    Tự động tìm và liên kết ProductConfig cho tất cả SalesProductInterest
    chưa có config của 1 customer.
    
    Logic matching:
    1. Nếu Product chỉ có 1 config → dùng luôn
    2. Nếu nhiều configs → fuzzy match original_text với config.ten_san_pham
    3. Ưu tiên: exact match > word overlap > shortest name
    """
    denied = require_sales_write(request)
    if denied is not None:
        return denied

    from .sales_models import SalesProductInterest
    from .product_models import ProductConfig

    customer = get_object_or_404(
        scope_queryset(SalesCustomer.objects.all(), request), id=customer_id
    )

    # === STEP 0: Deduplicate ===
    # Merge duplicates: same customer + product → keep best one (with config), delete rest
    from django.db.models import Count
    dup_products = (
        SalesProductInterest.objects.filter(customer=customer)
        .values('product_id')
        .annotate(cnt=Count('id'))
        .filter(cnt__gt=1)
    )
    deduped = 0
    for dup in dup_products:
        records = list(
            SalesProductInterest.objects.filter(
                customer=customer, product_id=dup['product_id']
            ).order_by('-config_id', '-last_asked_at')  # prefer one with config
        )
        # Keep first (best), delete rest
        keep = records[0]
        for r in records[1:]:
            # If the one we're deleting has info the kept one doesn't, merge it
            if r.config and not keep.config:
                keep.config = r.config
                keep.preferred_config_text = r.preferred_config_text
                keep.price_at_inquiry = r.price_at_inquiry
            if r.original_text and not keep.original_text:
                keep.original_text = r.original_text
            if r.ask_count > keep.ask_count:
                keep.ask_count = r.ask_count
            r.delete()
            deduped += 1
        keep.save()

    # === STEP 1: Get all unlinked interests ===
    unlinked = SalesProductInterest.objects.filter(
        customer=customer,
        config__isnull=True,
    ).select_related('product')

    if not unlinked.exists():
        msg = 'Tất cả đã được liên kết cấu hình'
        if deduped:
            msg += f' (đã gộp {deduped} bản trùng)'
        return JsonResponse({
            'ok': True,
            'message': msg,
            'linked': 0,
            'skipped': 0,
            'deduped': deduped,
            'results': [],
        })

    results = []
    linked_count = 0
    skipped_count = 0
    last_linked_config = None

    for interest in unlinked:
        product = interest.product
        if not product:
            results.append({
                'text': interest.original_text,
                'status': 'skipped',
                'reason': 'Không có Product',
            })
            skipped_count += 1
            continue

        # Get available configs for this product
        configs = list(
            ProductConfig.objects.filter(
                product=product,
                is_available=True,
            ).order_by('ten_san_pham')
        )

        if not configs:
            results.append({
                'text': interest.original_text,
                'product': product.base_name,
                'status': 'skipped',
                'reason': 'Product chưa có config nào',
            })
            skipped_count += 1
            continue

        # Find best config match
        best_config = _find_best_config(
            interest.original_text or product.base_name,
            configs
        )

        if best_config:
            interest.config = best_config
            if best_config.gia_ban:
                interest.price_at_inquiry = best_config.gia_ban
            interest.preferred_config_text = (best_config.ten_san_pham or '')[:255]
            interest.save()
            linked_count += 1
            results.append({
                'text': interest.original_text,
                'product': product.base_name,
                'config': best_config.ten_san_pham,
                'gia_ban': float(best_config.gia_ban) if best_config.gia_ban else None,
                'status': 'linked',
            })
            # Track for customer sync
            if not last_linked_config:
                last_linked_config = best_config
        else:
            skipped_count += 1
            results.append({
                'text': interest.original_text,
                'product': product.base_name,
                'status': 'skipped',
                'reason': f'Có {len(configs)} configs, không xác định được',
            })

    # === Sync best config to SalesCustomer if fields are empty ===
    if last_linked_config:
        updated_fields = []
        if not customer.preferred_config:
            customer.preferred_config = (last_linked_config.ten_san_pham or '')[:255]
            updated_fields.append('preferred_config')
        if not customer.product_interest_latest and last_linked_config.product:
            customer.product_interest_latest = last_linked_config.product.base_name
            updated_fields.append('product_interest_latest')
        if updated_fields:
            updated_fields.append('updated_at')
            customer.save(update_fields=updated_fields)

    msg = f'Đã liên kết {linked_count} cấu hình, bỏ qua {skipped_count}'
    if deduped:
        msg += f', gộp {deduped} bản trùng'

    return JsonResponse({
        'ok': True,
        'message': msg,
        'linked': linked_count,
        'skipped': skipped_count,
        'deduped': deduped,
        'results': results,
    })


import re

# Words to strip when matching product names (condition, origin, etc.)
_STRIP_SUFFIXES = re.compile(
    r'\b(cũ|cu|mới|moi|chính hãng|chinh hang|xách tay|xach tay|'
    r'like new|likenew|99%|98%|97%|fullbox|chưa kích|cht|vn/?a|quốc tế|quoc te)\b',
    re.IGNORECASE
)

def _normalize_product_text(text):
    """
    Normalize product text for matching: strip condition/origin suffixes.
    'iphone 11 cũ' → 'iphone 11'
    'Samsung Galaxy S24 chính hãng' → 'Samsung Galaxy S24'
    """
    text = _STRIP_SUFFIXES.sub('', text)
    # Clean up extra whitespace
    text = re.sub(r'\s+', ' ', text).strip()
    # Remove trailing special chars
    text = text.strip(' -–·•,')
    return text


def _find_best_config(text, configs):
    """
    Tìm ProductConfig phù hợp nhất cho text.
    
    Strategies:
    1. Nếu chỉ có 1 config → dùng luôn
    2. Exact contain: text nằm trong config name
    3. Word overlap scoring
    4. Nếu <= 3 configs → chọn config có giá thấp nhất (popular choice)
    """
    if not configs:
        return None

    # Strategy 1: Only 1 config
    if len(configs) == 1:
        return configs[0]

    text_lower = (text or '').strip().lower()
    if not text_lower:
        # No text to match, pick cheapest available
        priced = [c for c in configs if c.gia_ban]
        if priced:
            return min(priced, key=lambda c: c.gia_ban)
        return configs[0]

    # Strategy 2: Exact containment
    for cfg in configs:
        cfg_lower = cfg.ten_san_pham.lower()
        if text_lower in cfg_lower or cfg_lower in text_lower:
            return cfg

    # Strategy 3: Word overlap scoring
    text_words = set(text_lower.split())
    scored = []
    for cfg in configs:
        cfg_words = set(cfg.ten_san_pham.lower().split())
        overlap = len(text_words & cfg_words)
        # Bonus for exact number match (e.g. "256" in both)
        text_nums = set(w for w in text_words if any(c.isdigit() for c in w))
        cfg_nums = set(w for w in cfg_words if any(c.isdigit() for c in w))
        num_overlap = len(text_nums & cfg_nums)
        score = overlap + num_overlap * 2  # numbers weighted more
        scored.append((cfg, score))

    scored.sort(key=lambda x: -x[1])
    if scored and scored[0][1] >= 2:
        return scored[0][0]

    # Strategy 4: Few configs → pick cheapest (most popular)
    if len(configs) <= 3:
        priced = [c for c in configs if c.gia_ban]
        if priced:
            return min(priced, key=lambda c: c.gia_ban)
        return configs[0]

    return None


# ============================================================
# Reference Price APIs
# ============================================================

@login_required
@company_required
def api_reference_price_search(request):
    """
    GET /api_dashboard/sales/reference-prices/?q=iphone+11&brand=iPhone&min=5000000&max=10000000
    Search reference prices by name, brand, and price range.
    """
    from .product_models import ReferencePrice

    q = request.GET.get('q', '').strip()
    brand = request.GET.get('brand', '').strip()
    min_price = request.GET.get('min', '').strip()
    max_price = request.GET.get('max', '').strip()

    qs = ReferencePrice.objects.all()

    if q:
        qs = qs.filter(model_name__icontains=q)
    if brand:
        qs = qs.filter(brand__iexact=brand)
    if min_price:
        try:
            qs = qs.filter(price__gte=int(min_price))
        except ValueError:
            pass
    if max_price:
        try:
            qs = qs.filter(price__lte=int(max_price))
        except ValueError:
            pass

    results = qs.order_by('brand', 'model_name', 'price')[:100]

    return JsonResponse({
        'ok': True,
        'count': results.count() if hasattr(results, 'count') else len(results),
        'results': [
            {
                'brand': r.brand,
                'model': r.model_name,
                'rom': r.rom,
                'price': float(r.price),
                'price_display': r.get_price_display(),
            }
            for r in results
        ]
    })


@login_required
@company_required
def api_reference_price_suggest(request, customer_id):
    """
    GET /api_dashboard/sales/customer/<uuid>/price-suggest/
    Goi y san pham phu hop voi budget cua khach hang.
    """
    from .product_models import ReferencePrice
    from .sales_models import SalesProductInterest
    from decimal import Decimal

    customer = get_object_or_404(
        scope_queryset(SalesCustomer.objects.all(), request), id=customer_id
    )

    # Get customer budget
    budget_min = customer.budget_min
    budget_max = customer.budget_max

    if not budget_min and not budget_max:
        return JsonResponse({
            'ok': True,
            'message': 'Khách hàng chưa có thông tin ngân sách',
            'suggestions': [],
        })

    # Get interests for context
    interests = SalesProductInterest.objects.filter(
        customer=customer
    ).select_related('product').values_list('product__base_name', flat=True)
    interest_names = list(interests)

    # Build query
    qs = ReferencePrice.objects.all()
    if budget_min:
        qs = qs.filter(price__gte=budget_min)
    if budget_max:
        qs = qs.filter(price__lte=budget_max)

    # If customer has interests, prioritize matching brands/models
    suggestions = []
    if interest_names:
        for name in interest_names:
            if name:
                # Normalize the name for matching
                normalized = _normalize_product_text(name.lower()) if name else ''
                matching = qs.filter(model_name__icontains=normalized).order_by('price')[:10]
                for r in matching:
                    suggestions.append({
                        'brand': r.brand,
                        'model': r.model_name,
                        'rom': r.rom,
                        'price': float(r.price),
                        'price_display': r.get_price_display(),
                        'match_reason': f'Phu hop voi "{name}"',
                    })

    # Also add general suggestions within budget
    general = qs.order_by('price')[:30]
    seen = set((s['model'], s['rom']) for s in suggestions)
    for r in general:
        key = (r.model_name, r.rom)
        if key not in seen:
            suggestions.append({
                'brand': r.brand,
                'model': r.model_name,
                'rom': r.rom,
                'price': float(r.price),
                'price_display': r.get_price_display(),
                'match_reason': 'Trong ngan sach',
            })
            seen.add(key)

    return JsonResponse({
        'ok': True,
        'budget_min': float(budget_min) if budget_min else None,
        'budget_max': float(budget_max) if budget_max else None,
        'interests': interest_names,
        'suggestions': suggestions[:50],
    })
