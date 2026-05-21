"""
Admin Console Views
Quản lý công ty, kết nối kênh, phân quyền nhân viên
"""
from datetime import timedelta
import secrets

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.contrib.auth.models import User
from django.core.paginator import Paginator
from django.http import JsonResponse
from django.db.models import Q
from django.shortcuts import get_object_or_404, redirect, render
from django.template.loader import render_to_string
from django.utils import timezone
from django.views.decorators.http import require_http_methods

from core.admin_models import (
    Company,
    UserRole,
    ChannelPermission,
    AuditLog,
    log_action,
    get_user_company,
)
from core.facebook_models import FacebookPage
from core.zalo_models import ZaloOfficialAccount
from core.models import Conversation, Message, Label, ApiToken


COMPANY_DASHBOARD_PAGE_SIZE = 100


def check_permission(user, company, action, channel=None):
    """
    Kiểm tra quyền của user
    
    Args:
        user: User cần kiểm tra
        company: Company
        action: 'view', 'send', 'manage', 'delete'
        channel: 'zalo', 'facebook', 'web', hoặc None
        
    Returns:
        bool: True nếu có quyền
    """
    if not user.is_authenticated:
        return False
    
    # Superuser có toàn quyền
    if user.is_superuser:
        return True
    
    try:
        user_role = UserRole.objects.get(user=user, company=company, is_active=True)
        return user_role.has_permission(action, channel)
    except UserRole.DoesNotExist:
        return False


def _get_company_dashboard_conversations_queryset(zalo_oas, facebook_pages):
    conversations = Conversation.objects.none()

    if zalo_oas.exists():
        conversations = Conversation.objects.filter(channel='zalo')

    if facebook_pages.exists():
        conversations = conversations | Conversation.objects.filter(channel='facebook')

    conversations = conversations | Conversation.objects.filter(channel='web')
    return conversations.order_by('-last_message_at')


def _filter_company_dashboard_conversations(conversations, query='', channel_filter=''):
    filtered_conversations = conversations

    if query:
        filtered_conversations = filtered_conversations.filter(
            Q(session_id__icontains=query) |
            Q(user_id__icontains=query) |
            Q(assignee__icontains=query)
        )

    if channel_filter:
        filtered_conversations = filtered_conversations.filter(channel=channel_filter)

    return filtered_conversations


def _decorate_company_dashboard_conversations(page_obj):
    for conv in page_obj:
        metadata = conv.metadata or {}
        display_name = (
            metadata.get('user_name')
            or metadata.get('customer_name')
            or metadata.get('display_name')
            or metadata.get('name')
            or (f"User {conv.user_id[:8]}" if conv.user_id else conv.session_id[:15])
        )
        conv.display_name = display_name

        conv.avatar_url = (
            metadata.get('user_avatar')
            or metadata.get('customer_avatar')
            or metadata.get('avatar')
            or metadata.get('profile_pic')
        ) or None

        if display_name:
            parts = display_name.split()
            if len(parts) >= 2:
                conv.initials = (parts[0][0] + parts[-1][0]).upper()
            else:
                conv.initials = display_name[0].upper()
        else:
            conv.initials = 'U'

    return page_obj


def _get_company_dashboard_page_data(company, page_num=1, query='', channel_filter=''):
    zalo_oas = ZaloOfficialAccount.objects.filter(company=company, is_active=True)
    facebook_pages = FacebookPage.objects.filter(company=company, is_active=True)

    all_conversations = _get_company_dashboard_conversations_queryset(zalo_oas, facebook_pages)
    filtered_conversations = _filter_company_dashboard_conversations(
        all_conversations,
        query=query,
        channel_filter=channel_filter,
    )

    paginator = Paginator(filtered_conversations, COMPANY_DASHBOARD_PAGE_SIZE)
    page_obj = paginator.get_page(page_num)
    _decorate_company_dashboard_conversations(page_obj)

    has_more_conversations = page_obj.has_next()

    return {
        'zalo_oas': zalo_oas,
        'facebook_pages': facebook_pages,
        'all_conversations': all_conversations,
        'filtered_conversations': filtered_conversations,
        'page_obj': page_obj,
        'total_count': paginator.count,
        'loaded_conversations_count': len(page_obj.object_list),
        'has_more_conversations': has_more_conversations,
        'next_conversations_page': page_obj.next_page_number() if has_more_conversations else None,
    }


@login_required
def admin_dashboard(request):
    """
    Dashboard tổng quan Admin Console
    CHỈ SUPERUSER mới có quyền truy cập
    Hiển thị danh sách tất cả các công ty
    """
    user = request.user
    
    # CHỈ SUPERUSER mới có quyền truy cập
    if not user.is_superuser:
        messages.error(request, 'Chỉ superuser mới có quyền truy cập trang này')
        return redirect('/')
    
    # Lấy tất cả công ty
    companies = Company.objects.filter(is_active=True).order_by('-created_at')
    
    # Tính toán thống kê cho mỗi công ty
    companies_list = []
    for company in companies:
        # Số lượng nhân viên
        employee_count = UserRole.objects.filter(company=company, is_active=True).count()
        
        # Trạng thái kết nối
        connection_stats = company.get_connection_stats()
        connection_status = {
            'zalo': 'Connected' if connection_stats['zalo']['active'] > 0 else 'Disconnected',
            'facebook': 'Connected' if connection_stats['facebook']['active'] > 0 else 'Disconnected',
            'web': 'Connected',  # TODO: Thêm logic kiểm tra web connection
        }
        
        companies_list.append({
            'company': company,
            'employee_count': employee_count,
            'connection_status': connection_status,
            'connection_stats': connection_stats,
        })
    
    total_companies = Company.objects.count()
    total_users = UserRole.objects.filter(is_active=True).count()
    
    # Thống kê tổng hợp
    total_connection_stats = {
        'zalo': {'total': 0, 'active': 0},
        'facebook': {'total': 0, 'active': 0},
    }
    for comp in companies:
        stats = comp.get_connection_stats()
        total_connection_stats['zalo']['total'] += stats['zalo']['total']
        total_connection_stats['zalo']['active'] += stats['zalo']['active']
        total_connection_stats['facebook']['total'] += stats['facebook']['total']
        total_connection_stats['facebook']['active'] += stats['facebook']['active']
    
    # Recent audit logs
    recent_logs = AuditLog.objects.all().order_by('-created_at')[:10]
    
    context = {
        'companies_list': companies_list,
        'total_companies': total_companies,
        'total_users': total_users,
        'total_connection_stats': total_connection_stats,
        'recent_logs': recent_logs,
    }
    
    return render(request, 'core/admin/dashboard.html', context)


@login_required
@require_http_methods(["GET", "POST"])
def admin_companies(request):
    """
    Quản lý danh sách công ty
    """
    user = request.user
    
    # Chỉ superuser mới có thể quản lý tất cả công ty
    if not user.is_superuser:
        messages.error(request, 'Bạn không có quyền truy cập trang này')
        return redirect('admin_dashboard')
    
    if request.method == 'POST':
        # Tạo công ty mới
        name = request.POST.get('name')
        code = request.POST.get('code')
        description = request.POST.get('description', '')
        contact_email = request.POST.get('contact_email', '')
        contact_phone = request.POST.get('contact_phone', '')
        
        if not name or not code:
            messages.error(request, 'Vui lòng nhập đầy đủ thông tin')
        else:
            try:
                company = Company.objects.create(
                    name=name,
                    code=code,
                    description=description,
                    contact_email=contact_email,
                    contact_phone=contact_phone,
                    created_by=user
                )
                log_action(
                    user=user,
                    action='company_create',
                    description=f'Tạo công ty: {company.name} ({company.code})',
                    company=company,
                    target_type='Company',
                    target_id=company.id
                )
                messages.success(request, f'Đã tạo công ty {company.name} thành công')
            except Exception as e:
                messages.error(request, f'Lỗi khi tạo công ty: {str(e)}')
        
        return redirect('admin_companies')
    
    # GET: Hiển thị danh sách
    companies = Company.objects.all().order_by('-created_at')
    
    # Pagination
    paginator = Paginator(companies, 20)
    page_num = request.GET.get('page', 1)
    page_obj = paginator.get_page(page_num)
    
    context = {
        'page_obj': page_obj,
    }
    
    return render(request, 'core/admin/companies.html', context)


@login_required
@require_http_methods(["GET", "POST"])
def admin_company_detail(request, company_id):
    """
    Chi tiết và chỉnh sửa công ty
    Superuser có thể quản lý tất cả công ty
    Company Admin/Manager có thể quản lý công ty của mình
    """
    user = request.user
    company = get_object_or_404(Company, id=company_id)
    
    # Kiểm tra quyền
    # Superuser có toàn quyền
    if not user.is_superuser:
        # User thường phải có quyền manage trong công ty này
        if not check_permission(user, company, 'manage'):
            messages.error(request, 'Bạn không có quyền truy cập công ty này')
            return redirect('admin_dashboard')
    
    if request.method == 'POST':
        action = request.POST.get('action', 'update_company')

        if action == 'update_company':
            company.name = request.POST.get('name', company.name)
            company.description = request.POST.get('description', company.description)
            company.contact_email = request.POST.get('contact_email', company.contact_email)
            company.contact_phone = request.POST.get('contact_phone', company.contact_phone)
            company.address = request.POST.get('address', company.address)
            company.is_active = request.POST.get('is_active') == 'on'

            try:
                company.save()
                log_action(
                    user=user,
                    action='company_update',
                    description=f'Cập nhật công ty: {company.name}',
                    company=company,
                    target_type='Company',
                    target_id=company.id,
                )
                messages.success(request, 'Đã cập nhật thông tin công ty')
            except Exception as e:
                messages.error(request, f'Lỗi khi cập nhật: {str(e)}')

        elif action == 'add_role':
            username = request.POST.get('username', '').strip()
            role_code = request.POST.get('role')
            valid_roles = dict(UserRole.ROLE_CHOICES)

            if not username or role_code not in valid_roles:
                messages.error(request, 'Thông tin phân quyền không hợp lệ')
            else:
                try:
                    target_user = User.objects.get(username=username)
                    user_created = False
                except User.DoesNotExist:
                    # Tự động tạo user mới nếu chưa tồn tại
                    generated_password = secrets.token_urlsafe(12)
                    target_user = User.objects.create_user(
                        username=username,
                        password=generated_password,
                        is_staff=False,
                        is_superuser=False,
                    )
                    user_created = True
                    messages.info(
                        request,
                        f'Đã tạo tài khoản "{username}" với mật khẩu tạm thời ngẫu nhiên. '
                        'Vui lòng yêu cầu người dùng đặt lại mật khẩu ngay.'
                    )
                
                # Gán role cho user
                user_role, role_created = UserRole.objects.get_or_create(
                    user=target_user,
                    company=company,
                    defaults={
                        'role': role_code,
                        'created_by': user,
                    },
                )

                if not role_created:
                    user_role.role = role_code
                    user_role.is_active = True
                    user_role.save(update_fields=['role', 'is_active', 'updated_at'])
                    messages.success(request, f'Đã cập nhật vai trò cho {target_user.username}')
                    log_action(
                        user=user,
                        action='role_update',
                        description=f'Cập nhật vai trò {role_code} cho {target_user.username}',
                        company=company,
                        target_type='UserRole',
                        target_id=str(user_role.id),
                    )
                else:
                    if user_created:
                        messages.success(request, f'Đã tạo tài khoản và gán vai trò {role_code} cho {target_user.username}')
                    else:
                        messages.success(request, f'Đã gán vai trò {role_code} cho {target_user.username}')
                    log_action(
                        user=user,
                        action='role_assign',
                        description=f'Gán vai trò {role_code} cho {target_user.username}' + (f' (tạo tài khoản mới)' if user_created else ''),
                        company=company,
                        target_type='UserRole',
                        target_id=str(user_role.id),
                    )

                    if user_role.role == 'agent':
                        for channel in ['zalo', 'facebook', 'web']:
                            ChannelPermission.objects.get_or_create(user_role=user_role, channel=channel)

        elif action == 'update_role':
            role_id = request.POST.get('role_id')
            role_code = request.POST.get('role')
            valid_roles = dict(UserRole.ROLE_CHOICES)

            if role_code not in valid_roles:
                messages.error(request, 'Vai trò không hợp lệ')
            else:
                try:
                    user_role = UserRole.objects.get(id=role_id, company=company)
                except UserRole.DoesNotExist:
                    messages.error(request, 'Không tìm thấy phân quyền tương ứng')
                else:
                    user_role.role = role_code
                    user_role.is_active = True
                    user_role.save(update_fields=['role', 'is_active', 'updated_at'])
                    messages.success(request, f'Đã cập nhật vai trò cho {user_role.user.username}')
                    log_action(
                        user=user,
                        action='role_update',
                        description=f'Cập nhật vai trò {role_code} cho {user_role.user.username}',
                        company=company,
                        target_type='UserRole',
                        target_id=user_role.id,
                    )

                    if role_code != 'agent':
                        ChannelPermission.objects.filter(user_role=user_role).update(
                            can_send=False,
                            can_manage=False,
                        )

        elif action == 'deactivate_role':
            role_id = request.POST.get('role_id')
            try:
                user_role = UserRole.objects.get(id=role_id, company=company)
            except UserRole.DoesNotExist:
                messages.error(request, 'Không tìm thấy phân quyền tương ứng')
            else:
                user_role.is_active = False
                user_role.save(update_fields=['is_active', 'updated_at'])
                messages.success(request, f'Đã hủy kích hoạt quyền của {user_role.user.username}')
                log_action(
                    user=user,
                    action='role_revoke',
                    description=f'Hủy kích hoạt quyền của {user_role.user.username}',
                    company=company,
                    target_type='UserRole',
                    target_id=user_role.id,
                )

        elif action == 'update_permissions':
            role_id = request.POST.get('role_id')
            try:
                user_role = UserRole.objects.get(id=role_id, company=company)
            except UserRole.DoesNotExist:
                messages.error(request, 'Không tìm thấy phân quyền tương ứng')
            else:
                if user_role.role != 'agent':
                    messages.error(request, 'Chỉ Agent mới có quyền phân quyền theo kênh')
                else:
                    for channel in ['zalo', 'facebook', 'web']:
                        perm, _ = ChannelPermission.objects.get_or_create(user_role=user_role, channel=channel)
                        perm.can_view = True
                        perm.can_send = bool(request.POST.get(f'permissions_{channel}_send'))
                        perm.can_manage = bool(request.POST.get(f'permissions_{channel}_manage'))
                        perm.save()

                    messages.success(request, f'Đã cập nhật quyền chi tiết cho {user_role.user.username}')
                    log_action(
                        user=user,
                        action='permission_update',
                        description=f'Cập nhật quyền chi tiết cho {user_role.user.username}',
                        company=company,
                        target_type='ChannelPermission',
                        target_id=user_role.id,
                    )

        else:
            messages.error(request, 'Hành động không hợp lệ')

        return redirect('admin_company_detail', company_id=company_id)

    # GET và sau khi xử lý POST: tạo dữ liệu hiển thị
    connection_stats = company.get_connection_stats()

    zalo_connections = ZaloOfficialAccount.objects.filter(company=company).order_by('-created_at')
    facebook_connections = FacebookPage.objects.filter(company=company).order_by('-created_at')

    user_roles = (
        UserRole.objects.filter(company=company)
        .select_related('user')
        .prefetch_related('channel_permissions')
        .order_by('-is_active', '-created_at')
    )

    for role in user_roles:
        permissions_map = {perm.channel: perm for perm in role.channel_permissions.all()}
        role.permissions_list = []
        for channel in ['zalo', 'facebook', 'web']:
            perm = permissions_map.get(channel)
            if not perm:
                perm = ChannelPermission(user_role=role, channel=channel)
            role.permissions_list.append((channel, perm))

    context = {
        'company': company,
        'connection_stats': connection_stats,
        'zalo_connections': zalo_connections,
        'facebook_connections': facebook_connections,
        'user_roles': user_roles,
    }

    return render(request, 'core/admin/company_detail.html', context)


@login_required
def admin_all_connections(request):
    """
    Xem tất cả kết nối của tất cả công ty (chỉ dành cho superuser)
    """
    user = request.user
    
    if not user.is_superuser:
        messages.error(request, 'Chỉ superuser mới có thể xem trang này')
        return redirect('admin_dashboard')
    
    # Lấy tất cả kết nối
    zalo_connections = ZaloOfficialAccount.objects.all().select_related('company', 'user').order_by('-created_at')
    facebook_connections = FacebookPage.objects.all().select_related('company', 'user').order_by('-created_at')
    
    # Filter theo company nếu có
    company_filter = request.GET.get('company')
    if company_filter:
        try:
            company = Company.objects.get(id=company_filter)
            zalo_connections = zalo_connections.filter(company=company)
            facebook_connections = facebook_connections.filter(company=company)
        except Company.DoesNotExist:
            pass
    
    # Pagination
    zalo_paginator = Paginator(zalo_connections, 20)
    facebook_paginator = Paginator(facebook_connections, 20)
    zalo_page = zalo_paginator.get_page(request.GET.get('zalo_page', 1))
    facebook_page = facebook_paginator.get_page(request.GET.get('facebook_page', 1))
    
    # Lấy danh sách công ty để filter
    companies = Company.objects.all().order_by('name')
    
    context = {
        'zalo_page': zalo_page,
        'facebook_page': facebook_page,
        'companies': companies,
        'selected_company': company_filter,
    }
    
    return render(request, 'core/admin/all_connections.html', context)


@login_required
def company_dashboard(request, slug):
    """
    Dashboard công ty tại URL /<slug>
    Sử dụng template dashboard.html
    Superuser và admin công ty có thể truy cập
    """
    user = request.user
    
    # Lấy công ty theo slug
    try:
        company = Company.objects.get(slug=slug, is_active=True)
    except Company.DoesNotExist:
        messages.error(request, 'Không tìm thấy công ty')
        return redirect('/')
    
    # Kiểm tra quyền
    # Superuser có toàn quyền
    if not user.is_superuser:
        # User thường phải có quyền view trong công ty này
        if not check_permission(user, company, 'view'):
            messages.error(request, 'Bạn không có quyền truy cập công ty này')
            return redirect('/')
    
    # Lấy thông tin kết nối
    connection_stats = company.get_connection_stats()
    
    # Lấy danh sách nhân viên
    employees = UserRole.objects.filter(company=company, is_active=True).select_related('user')
    
    # Lấy conversations của công ty (qua kết nối)
    # Lấy danh sách user trong company (đã lấy ở trên)
    company_users = UserRole.objects.filter(company=company, is_active=True).values_list('user', flat=True)
    
    query = request.GET.get('q', '').strip()
    channel_filter = request.GET.get('channel', '').strip()
    page_num = request.GET.get('page', 1)
    page_data = _get_company_dashboard_page_data(
        company,
        page_num=page_num,
        query=query,
        channel_filter=channel_filter,
    )
    zalo_oas = page_data['zalo_oas']
    facebook_pages = page_data['facebook_pages']
    all_conversations = page_data['all_conversations']
    page_obj = page_data['page_obj']

    channel_latest = {
        'all': all_conversations.first(),
        'zalo': all_conversations.filter(channel='zalo').first(),
        'facebook': all_conversations.filter(channel='facebook').first(),
        'web': all_conversations.filter(channel='web').first(),
    }
    
    # Channel stats
    channel_stats = {
        'facebook': Conversation.objects.filter(channel='facebook').count(),
        'zalo': Conversation.objects.filter(channel='zalo').count(),
        'web': Conversation.objects.filter(channel='web').count(),
    }
    
    # Connection status
    connection_status = {
        'zalo': 'Connected' if connection_stats['zalo']['active'] > 0 else 'Disconnected',
        'facebook': 'Connected' if connection_stats['facebook']['active'] > 0 else 'Disconnected',
        'web': 'Connected',  # TODO: Thêm logic kiểm tra web connection
    }
    
    context = {
        'company': company,
        'connection_stats': connection_stats,
        'connection_status': connection_status,
        'employees': employees,
        'page_obj': page_obj,
        'query': query,
        'channel_filter': channel_filter,
        'total_count': page_data['total_count'],
        'loaded_conversations_count': page_data['loaded_conversations_count'],
        'has_more_conversations': page_data['has_more_conversations'],
        'next_conversations_page': page_data['next_conversations_page'],
        'channel_stats': channel_stats,
        'is_company_dashboard': True,  # Flag để template biết đây là company dashboard
        'channel_latest': channel_latest,
        'facebook_pages': facebook_pages,  # Thêm Facebook Pages vào context
        'zalo_oas': zalo_oas,  # Thêm Zalo OAs vào context
        'api_bearer_token': ApiToken.get_active_token_value(),
    }
    
    return render(request, 'core/dashboard.html', context)


@login_required
@require_http_methods(["GET"])
def company_dashboard_conversations(request, slug):
    try:
        company = Company.objects.get(slug=slug, is_active=True)
    except Company.DoesNotExist:
        return JsonResponse({
            'ok': False,
            'error': 'Không tìm thấy công ty',
        }, status=404)

    user = request.user
    if not user.is_superuser and not check_permission(user, company, 'view'):
        return JsonResponse({
            'ok': False,
            'error': 'Bạn không có quyền truy cập công ty này',
        }, status=403)

    query = request.GET.get('q', '').strip()
    channel_filter = request.GET.get('channel', '').strip()
    page_num = request.GET.get('page', 1)
    page_data = _get_company_dashboard_page_data(
        company,
        page_num=page_num,
        query=query,
        channel_filter=channel_filter,
    )
    page_obj = page_data['page_obj']

    html = render_to_string(
        'core/includes/dashboard_conversation_items.html',
        {'conversations': page_obj},
        request=request,
    )

    return JsonResponse({
        'ok': True,
        'html': html,
        'page': page_obj.number,
        'has_next': page_data['has_more_conversations'],
        'next_page': page_data['next_conversations_page'],
        'loaded_count': page_data['loaded_conversations_count'],
        'total_count': page_data['total_count'],
    })


@login_required
@require_http_methods(["GET", "POST"])
def company_permissions(request, slug):
    """
    Trang quản lý phân quyền tại URL /company/<slug>/permissions/
    """
    user = request.user
    
    # Lấy công ty theo slug
    try:
        company = Company.objects.get(slug=slug, is_active=True)
    except Company.DoesNotExist:
        messages.error(request, 'Không tìm thấy công ty')
        return redirect('/')
    
    # Kiểm tra quyền - chỉ superuser hoặc admin/manager của công ty
    if not user.is_superuser:
        if not check_permission(user, company, 'manage'):
            messages.error(request, 'Bạn không có quyền quản lý phân quyền')
            return redirect(f'/{company.slug}/')
    
    if request.method == 'POST':
        action = request.POST.get('action')
        
        if action == 'add_role':
            username = request.POST.get('username', '').strip()
            role_code = request.POST.get('role')
            valid_roles = dict(UserRole.ROLE_CHOICES)
            
            if not username or role_code not in valid_roles:
                messages.error(request, 'Thông tin phân quyền không hợp lệ')
            else:
                try:
                    target_user = User.objects.get(username=username)
                    user_created = False
                except User.DoesNotExist:
                    # Tự động tạo user mới nếu chưa tồn tại
                    generated_password = secrets.token_urlsafe(12)
                    target_user = User.objects.create_user(
                        username=username,
                        password=generated_password,
                        is_staff=False,
                        is_superuser=False,
                    )
                    user_created = True
                    messages.info(
                        request,
                        f'Đã tạo tài khoản "{username}" với mật khẩu tạm thời ngẫu nhiên. '
                        'Vui lòng yêu cầu người dùng đặt lại mật khẩu ngay.'
                    )
                
                # Gán role cho user
                user_role, role_created = UserRole.objects.get_or_create(
                    user=target_user,
                    company=company,
                    defaults={
                        'role': role_code,
                        'created_by': user,
                    },
                )
                
                if not role_created:
                    user_role.role = role_code
                    user_role.is_active = True
                    user_role.save()
                    messages.success(request, f'Đã cập nhật vai trò cho {target_user.username}')
                else:
                    if user_created:
                        messages.success(request, f'Đã tạo tài khoản và gán vai trò {role_code} cho {target_user.username}')
                    else:
                        messages.success(request, f'Đã gán vai trò {role_code} cho {target_user.username}')
                
                log_action(
                    user=user,
                    action='role_assign' if role_created else 'role_update',
                    description=f'Gán vai trò {role_code} cho {target_user.username}' + (f' (tạo tài khoản mới)' if user_created else ''),
                    company=company,
                    target_type='UserRole',
                    target_id=str(user_role.id),
                )
        
        elif action == 'update_role':
            role_id = request.POST.get('role_id')
            role_code = request.POST.get('role')
            
            try:
                user_role = UserRole.objects.get(id=role_id, company=company)
                user_role.role = role_code
                user_role.save()
                messages.success(request, 'Đã cập nhật vai trò')
                log_action(
                    user=user,
                    action='role_update',
                    description=f'Cập nhật vai trò {role_code} cho {user_role.user.username}',
                    company=company,
                    target_type='UserRole',
                    target_id=str(user_role.id),
                )
            except UserRole.DoesNotExist:
                messages.error(request, 'Không tìm thấy vai trò')
        
        elif action == 'deactivate_role':
            role_id = request.POST.get('role_id')
            try:
                user_role = UserRole.objects.get(id=role_id, company=company)
                user_role.is_active = False
                user_role.save()
                messages.success(request, 'Đã vô hiệu hóa vai trò')
                log_action(
                    user=user,
                    action='role_revoke',
                    description=f'Vô hiệu hóa vai trò của {user_role.user.username}',
                    company=company,
                    target_type='UserRole',
                    target_id=str(user_role.id),
                )
            except UserRole.DoesNotExist:
                messages.error(request, 'Không tìm thấy vai trò')
        
        elif action == 'activate_role':
            role_id = request.POST.get('role_id')
            try:
                user_role = UserRole.objects.get(id=role_id, company=company)
                user_role.is_active = True
                user_role.save()
                messages.success(request, 'Đã kích hoạt lại vai trò')
                log_action(
                    user=user,
                    action='role_activate',
                    description=f'Kích hoạt lại vai trò của {user_role.user.username}',
                    company=company,
                    target_type='UserRole',
                    target_id=str(user_role.id),
                )
            except UserRole.DoesNotExist:
                messages.error(request, 'Không tìm thấy vai trò')
        
        elif action == 'update_permissions':
            role_id = request.POST.get('role_id')
            channel = request.POST.get('channel')
            # Lấy giá trị từ checkbox - tên field là can_view_{channel}, can_send_{channel}, can_manage_{channel}
            can_view = request.POST.get(f'can_view_{channel}') == 'on'
            can_send = request.POST.get(f'can_send_{channel}') == 'on'
            can_manage = request.POST.get(f'can_manage_{channel}') == 'on'
            
            try:
                user_role = UserRole.objects.get(id=role_id, company=company)
                permission, created = ChannelPermission.objects.get_or_create(
                    user_role=user_role,
                    channel=channel,
                    defaults={
                        'can_view': can_view,
                        'can_send': can_send,
                        'can_manage': can_manage,
                    }
                )
                if not created:
                    permission.can_view = can_view
                    permission.can_send = can_send
                    permission.can_manage = can_manage
                    permission.save()
                
                messages.success(request, f'Đã cập nhật quyền {channel} cho {user_role.user.username}')
                log_action(
                    user=user,
                    action='permission_update',
                    description=f'Cập nhật quyền {channel} cho {user_role.user.username}',
                    company=company,
                    target_type='ChannelPermission',
                    target_id=str(permission.id),
                    metadata={'channel': channel, 'can_view': can_view, 'can_send': can_send, 'can_manage': can_manage}
                )
            except UserRole.DoesNotExist:
                messages.error(request, 'Không tìm thấy vai trò')
        
        # Label management actions
        elif action == 'add_label':
            name = request.POST.get('label_name', '').strip()
            description = request.POST.get('label_description', '').strip()
            keywords_str = request.POST.get('label_keywords', '').strip()
            priority = int(request.POST.get('label_priority', 0) or 0)
            
            if not name:
                messages.error(request, 'Tên nhãn không được để trống')
            else:
                try:
                    keywords = [kw.strip() for kw in keywords_str.split(',') if kw.strip()] if keywords_str else []
                    label = Label.objects.create(
                        name=name,
                        description=description,
                        keywords=keywords,
                        priority=priority,
                        is_active=True
                    )
                    messages.success(request, f'Đã thêm nhãn "{name}"')
                    log_action(
                        user=user,
                        action='label_create',
                        description=f'Tạo nhãn "{name}"',
                        company=company,
                        target_type='Label',
                        target_id=str(label.id),
                    )
                except Exception as e:
                    messages.error(request, f'Lỗi khi tạo nhãn: {str(e)}')
        
        elif action == 'update_label':
            label_id = request.POST.get('label_id')
            name = request.POST.get('label_name', '').strip()
            description = request.POST.get('label_description', '').strip()
            keywords_str = request.POST.get('label_keywords', '').strip()
            priority = int(request.POST.get('label_priority', 0) or 0)
            is_active = request.POST.get('label_is_active') == 'on'
            
            try:
                label = Label.objects.get(id=label_id)
                old_name = label.name
                label.name = name
                label.description = description
                keywords = [kw.strip() for kw in keywords_str.split(',') if kw.strip()] if keywords_str else []
                label.keywords = keywords
                label.priority = priority
                label.is_active = is_active
                label.save()
                messages.success(request, f'Đã cập nhật nhãn "{name}"')
                log_action(
                    user=user,
                    action='label_update',
                    description=f'Cập nhật nhãn "{old_name}" thành "{name}"',
                    company=company,
                    target_type='Label',
                    target_id=str(label.id),
                )
            except Label.DoesNotExist:
                messages.error(request, 'Không tìm thấy nhãn')
            except Exception as e:
                messages.error(request, f'Lỗi khi cập nhật nhãn: {str(e)}')
        
        elif action == 'delete_label':
            label_id = request.POST.get('label_id')
            try:
                label = Label.objects.get(id=label_id)
                label_name = label.name
                label.delete()
                messages.success(request, f'Đã xóa nhãn "{label_name}"')
                log_action(
                    user=user,
                    action='label_delete',
                    description=f'Xóa nhãn "{label_name}"',
                    company=company,
                    target_type='Label',
                    target_id=label_id,
                )
            except Label.DoesNotExist:
                messages.error(request, 'Không tìm thấy nhãn')
            except Exception as e:
                messages.error(request, f'Lỗi khi xóa nhãn: {str(e)}')
        
        return redirect('company_permissions', slug=slug)
    
    # GET: Hiển thị trang quản lý phân quyền
    # Lấy tất cả user_roles của công ty (bao gồm cả inactive để có thể quản lý)
    user_roles = UserRole.objects.filter(company=company).select_related('user').prefetch_related('channel_permissions').order_by('-is_active', '-created_at')
    
    # Tạo list permissions cho mỗi user_role và channel để dễ xử lý trong template
    user_roles_with_perms = []
    for user_role in user_roles:
        perms_list = []
        existing_channels = set()
        for perm in user_role.channel_permissions.all():
            perms_list.append({
                'channel': perm.channel,
                'can_view': perm.can_view,
                'can_send': perm.can_send,
                'can_manage': perm.can_manage,
            })
            existing_channels.add(perm.channel)
        # Thêm các channel chưa có permission
        for channel_value, _ in ChannelPermission.CHANNEL_CHOICES:
            if channel_value not in existing_channels:
                perms_list.append({
                    'channel': channel_value,
                    'can_view': False,
                    'can_send': False,
                    'can_manage': False,
                })
        user_roles_with_perms.append({
            'user_role': user_role,
            'permissions': perms_list,
        })
    
    # Get all labels
    labels = Label.objects.all().order_by('-priority', 'name')
    
    context = {
        'company': company,
        'user_roles_with_perms': user_roles_with_perms,
        'role_choices': UserRole.ROLE_CHOICES,
        'channel_choices': ChannelPermission.CHANNEL_CHOICES,
        'labels': labels,
    }
    
    return render(request, 'core/admin/company_permissions.html', context)
