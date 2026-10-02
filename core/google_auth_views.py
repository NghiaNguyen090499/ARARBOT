"""
Views cho luồng đăng nhập bằng Google.

- google_login_start:    POST (có CSRF) -> redirect sang Google.
- google_login_callback: GET  -> Google gọi lại, đổi code, đăng nhập user.
"""
import logging

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import authenticate, login as auth_login
from django.core.exceptions import ImproperlyConfigured
from django.shortcuts import redirect
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.http import require_http_methods

from core import google_oauth
from core.decorators import rate_limit
from core.google_oauth import GoogleOAuthError

logger = logging.getLogger(__name__)


def _is_safe_next(request, next_url):
    return bool(next_url) and url_has_allowed_host_and_scheme(
        next_url,
        allowed_hosts={request.get_host()},
        require_https=request.is_secure(),
    )


def _log_login(request, user, method):
    """Ghi audit log đăng nhập. Lỗi audit không được làm hỏng luồng đăng nhập."""
    try:
        from core.admin_models import get_user_company, log_action

        log_action(
            user,
            'login',
            f'Đăng nhập bằng {method}',
            company=get_user_company(user),
            target_type='User',
            target_id=user.pk,
            method=method,
            ip=request.META.get('REMOTE_ADDR', ''),
            user_agent=request.META.get('HTTP_USER_AGENT', '')[:300],
        )
    except Exception:
        logger.exception('Failed to write login audit log for user_id=%s', user.pk)


def _redirect_after_login(request, user, next_url):
    from core.views import _default_login_redirect_url

    if _is_safe_next(request, next_url):
        return redirect(next_url)

    fallback_url = _default_login_redirect_url(user)
    if fallback_url:
        return redirect(fallback_url)

    messages.warning(
        request,
        'Không thể khởi tạo không gian làm việc. Vui lòng kiểm tra trạng thái tài khoản.',
    )
    return redirect('login')


@never_cache
@rate_limit('google_oauth_start', limit=20, period=60)
@csrf_protect
@require_http_methods(['POST'])
def google_login_start(request):
    """Bắt đầu flow: sinh state/nonce/PKCE rồi chuyển sang trang chọn tài khoản của Google."""
    if not google_oauth.is_enabled():
        messages.error(request, 'Đăng nhập bằng Google chưa được cấu hình.')
        return redirect('login')

    next_url = (request.POST.get('next') or '').strip()
    if not _is_safe_next(request, next_url):
        next_url = ''

    try:
        authorization_url = google_oauth.start_flow(request, next_url=next_url)
    except (GoogleOAuthError, ImproperlyConfigured) as exc:
        logger.error('Cannot start Google OAuth flow: %s', exc)
        messages.error(request, 'Không khởi tạo được đăng nhập Google. Vui lòng liên hệ quản trị viên.')
        return redirect('login')

    return redirect(authorization_url)


@never_cache
@rate_limit('google_oauth_callback', limit=30, period=60)
@require_http_methods(['GET'])
def google_login_callback(request):
    """Nhận callback từ Google, xác thực ID token và đăng nhập user tương ứng."""
    if not google_oauth.is_enabled():
        messages.error(request, 'Đăng nhập bằng Google chưa được cấu hình.')
        return redirect('login')

    provider_error = (request.GET.get('error') or '').strip()
    if provider_error:
        # Trường hợp phổ biến nhất: user bấm "Cancel" ở trang của Google.
        logger.info('Google OAuth callback returned error=%s', provider_error[:100])
        request.session.pop(google_oauth.SESSION_FLOW_KEY, None)
        if provider_error == 'access_denied':
            messages.info(request, 'Bạn đã huỷ đăng nhập bằng Google.')
        else:
            messages.error(request, 'Google từ chối yêu cầu đăng nhập. Vui lòng thử lại.')
        return redirect('login')

    try:
        flow = google_oauth.consume_flow(request, request.GET.get('state'))

        code = (request.GET.get('code') or '').strip()
        if not code:
            raise GoogleOAuthError(
                'Yêu cầu đăng nhập không hợp lệ. Vui lòng thử lại.',
                'google oauth callback missing code',
            )

        id_token = google_oauth.exchange_code_for_id_token(code, flow)
        claims = google_oauth.verify_id_token(id_token, flow.get('nonce'))
    except GoogleOAuthError as exc:
        logger.warning('Google login failed: %s', exc.log_message)
        messages.error(request, exc.message)
        return redirect('login')
    except ImproperlyConfigured as exc:
        logger.error('Google OAuth misconfigured: %s', exc)
        messages.error(request, 'Đăng nhập bằng Google chưa được cấu hình đúng.')
        return redirect('login')

    identity = google_oauth.identity_from_claims(claims)

    if getattr(settings, 'GOOGLE_OAUTH_AUTO_PROVISION', False):
        try:
            from core.accounts import provision_google_identity

            provision_google_identity(identity)
        except Exception:
            logger.exception(
                'Google auto-provision failed for verified identity email=%s',
                identity['email'],
            )
            messages.error(
                request,
                'Không tạo được workspace cho tài khoản Google. Vui lòng thử lại.',
            )
            return redirect('login')

    user = authenticate(request, google_email=identity['email'])

    if user is None:
        messages.error(
            request,
            f"Email {identity['email']} chưa được cấp quyền truy cập hệ thống. "
            'Vui lòng liên hệ quản trị viên.',
        )
        return redirect('login')

    auth_login(request, user)
    _sync_profile_names(user, identity)
    _log_login(request, user, 'Google')

    messages.success(request, f'Chào mừng trở lại, {user.get_short_name() or user.username}!')
    return _redirect_after_login(request, user, flow.get('next'))


def _sync_profile_names(user, identity):
    """Điền tên từ Google nếu tài khoản còn để trống (không ghi đè dữ liệu đã có)."""
    updates = {}
    if not user.first_name and identity['given_name']:
        updates['first_name'] = identity['given_name'][:150]
    if not user.last_name and identity['family_name']:
        updates['last_name'] = identity['family_name'][:150]

    if not updates:
        return

    for field, value in updates.items():
        setattr(user, field, value)
    user.save(update_fields=list(updates))
