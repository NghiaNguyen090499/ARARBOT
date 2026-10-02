"""
Google OAuth 2.0 / OpenID Connect - đăng nhập người dùng nội bộ.

Thiết kế:
- Authorization Code flow + PKCE (S256) + state + nonce, state/nonce/verifier
  lưu trong session và chỉ dùng được một lần.
- Không lưu token của Google. Hệ thống chỉ cần danh tính (email đã xác thực),
  nên access token bị bỏ ngay sau khi đổi code.
- ID token được nhận trực tiếp từ token endpoint của Google qua kênh TLS
  (server-to-server, `requests` xác thực certificate). Theo OpenID Connect
  Core 1.0 §3.1.3.7 clause 1, trường hợp này không bắt buộc kiểm tra chữ ký
  JWT; bù lại toàn bộ claim bảo mật (iss/aud/exp/iat/nonce/email_verified)
  đều được kiểm tra chặt trong verify_id_token().
"""
import base64
import hashlib
import json
import logging
import secrets
import time
from urllib.parse import urlencode

import requests
from django.conf import settings
from django.core.exceptions import ImproperlyConfigured
from django.urls import reverse

logger = logging.getLogger(__name__)

AUTH_ENDPOINT = 'https://accounts.google.com/o/oauth2/v2/auth'
TOKEN_ENDPOINT = 'https://oauth2.googleapis.com/token'
VALID_ISSUERS = frozenset({'https://accounts.google.com', 'accounts.google.com'})
DEFAULT_SCOPES = ('openid', 'email', 'profile')

# Cho phép lệch đồng hồ giữa server và Google.
CLOCK_SKEW_SECONDS = 120
# Người dùng phải hoàn tất flow trong khoảng này, tính từ lúc bấm nút đăng nhập.
FLOW_TTL_SECONDS = 600
SESSION_FLOW_KEY = 'google_oauth_flow'


class GoogleOAuthError(Exception):
    """
    Lỗi trong luồng đăng nhập Google.

    `message` là thông điệp an toàn để hiển thị cho người dùng (không chứa chi
    tiết kỹ thuật), `log_message` là chi tiết dành cho log phía server.
    """

    def __init__(self, message, log_message=None):
        super().__init__(log_message or message)
        self.message = message
        self.log_message = log_message or message


def is_enabled():
    """Google login có được bật không (settings đã đảm bảo có đủ client id/secret)."""
    return bool(getattr(settings, 'GOOGLE_OAUTH_ENABLED', False))


def get_scopes():
    scopes = tuple(getattr(settings, 'GOOGLE_OAUTH_SCOPES', ()) or DEFAULT_SCOPES)
    # 'openid' là bắt buộc để Google trả về id_token.
    return scopes if 'openid' in scopes else ('openid',) + scopes


def get_hosted_domain():
    return str(getattr(settings, 'GOOGLE_OAUTH_HOSTED_DOMAIN', '') or '').strip()


def get_request_timeout():
    return int(getattr(settings, 'GOOGLE_OAUTH_TIMEOUT', 10) or 10)


def resolve_redirect_uri(request=None):
    """
    Redirect URI phải trùng khít với cấu hình trong Google Cloud Console.

    Ưu tiên giá trị cấu hình tường minh; nếu không có thì suy ra từ request
    (Host header đã được Django kiểm tra qua ALLOWED_HOSTS).
    """
    configured = str(getattr(settings, 'GOOGLE_OAUTH_REDIRECT_URI', '') or '').strip()
    if configured:
        return configured

    if request is None:
        raise ImproperlyConfigured('GOOGLE_OAUTH_REDIRECT_URI chưa được cấu hình')

    redirect_uri = request.build_absolute_uri(reverse('google_login_callback'))
    if getattr(settings, 'IS_PRODUCTION', False) and not redirect_uri.startswith('https://'):
        raise ImproperlyConfigured(
            'Google OAuth redirect URI phải dùng https trong production '
            '(đặt GOOGLE_OAUTH_REDIRECT_URI tường minh)'
        )
    return redirect_uri


def generate_code_verifier():
    """PKCE code verifier theo RFC 7636 (43..128 ký tự unreserved)."""
    return secrets.token_urlsafe(64)


def build_code_challenge(code_verifier):
    digest = hashlib.sha256(code_verifier.encode('ascii')).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b'=').decode('ascii')


def build_authorization_url(flow):
    params = {
        'client_id': settings.GOOGLE_OAUTH_CLIENT_ID,
        'redirect_uri': flow['redirect_uri'],
        'response_type': 'code',
        'scope': ' '.join(get_scopes()),
        'state': flow['state'],
        'nonce': flow['nonce'],
        'code_challenge': build_code_challenge(flow['code_verifier']),
        'code_challenge_method': 'S256',
        # Chỉ cần danh tính một lần, không xin refresh token.
        'access_type': 'online',
        'prompt': 'select_account',
    }

    hosted_domain = get_hosted_domain()
    if hosted_domain:
        # Gợi ý cho Google UI; giá trị thật vẫn được kiểm tra lại ở claim `hd`.
        params['hd'] = hosted_domain

    return f'{AUTH_ENDPOINT}?{urlencode(params)}'


def start_flow(request, next_url=''):
    """
    Khởi tạo flow: sinh state/nonce/PKCE, lưu vào session, trả về URL của Google.
    """
    if not is_enabled():
        raise GoogleOAuthError(
            'Đăng nhập bằng Google chưa được cấu hình.',
            'google login called while disabled',
        )

    flow = {
        'state': secrets.token_urlsafe(32),
        'nonce': secrets.token_urlsafe(32),
        'code_verifier': generate_code_verifier(),
        'redirect_uri': resolve_redirect_uri(request),
        'next': next_url or '',
        'created_at': int(time.time()),
    }
    request.session[SESSION_FLOW_KEY] = flow
    request.session.modified = True
    return build_authorization_url(flow)


def consume_flow(request, state):
    """
    Lấy flow khỏi session (một lần duy nhất) và kiểm tra state + thời hạn.
    """
    flow = request.session.pop(SESSION_FLOW_KEY, None)
    request.session.modified = True

    expired_message = 'Phiên đăng nhập Google đã hết hạn. Vui lòng thử lại.'

    if not isinstance(flow, dict) or not flow.get('state'):
        raise GoogleOAuthError(expired_message, 'no google oauth flow in session')

    age = int(time.time()) - int(flow.get('created_at') or 0)
    if age < 0 or age > FLOW_TTL_SECONDS:
        raise GoogleOAuthError(expired_message, f'google oauth flow expired (age={age}s)')

    if not state or not secrets.compare_digest(str(flow['state']), str(state)):
        raise GoogleOAuthError(
            'Yêu cầu đăng nhập không hợp lệ. Vui lòng thử lại.',
            'google oauth state mismatch',
        )

    return flow


def exchange_code_for_id_token(code, flow):
    """
    Đổi authorization code lấy ID token (server-to-server, có PKCE verifier).
    """
    payload = {
        'code': code,
        'client_id': settings.GOOGLE_OAUTH_CLIENT_ID,
        'client_secret': settings.GOOGLE_OAUTH_CLIENT_SECRET,
        'redirect_uri': flow['redirect_uri'],
        'grant_type': 'authorization_code',
        'code_verifier': flow['code_verifier'],
    }

    generic_error = 'Không hoàn tất được đăng nhập với Google. Vui lòng thử lại.'

    try:
        response = requests.post(  # nosec B113 - timeout passed below
            TOKEN_ENDPOINT,
            data=payload,
            headers={'Accept': 'application/json'},
            timeout=get_request_timeout(),
        )
    except requests.RequestException as exc:
        raise GoogleOAuthError(
            'Không kết nối được tới Google. Vui lòng thử lại sau.',
            f'google token endpoint request failed: {exc}',
        )

    if response.status_code != 200:
        raise GoogleOAuthError(
            generic_error,
            f'google token endpoint status={response.status_code} body={response.text[:500]}',
        )

    try:
        data = response.json()
    except ValueError:
        raise GoogleOAuthError(generic_error, 'google token endpoint returned non-JSON body')

    id_token = data.get('id_token')
    if not id_token:
        raise GoogleOAuthError(generic_error, 'google token response missing id_token')

    return id_token


def _decode_jwt_segment(segment):
    padding = '=' * (-len(segment) % 4)
    try:
        raw = base64.urlsafe_b64decode(segment + padding)
        return json.loads(raw.decode('utf-8'))
    except Exception as exc:
        raise GoogleOAuthError(
            'Không đọc được thông tin đăng nhập từ Google.',
            f'cannot decode id_token segment: {exc}',
        )


def verify_id_token(id_token, expected_nonce):
    """
    Kiểm tra các claim bảo mật của ID token và trả về payload đã xác thực.

    Chữ ký không được kiểm tra vì token đến trực tiếp từ token endpoint qua
    TLS (xem docstring của module). Mọi claim ảnh hưởng tới quyết định đăng
    nhập đều được kiểm tra ở đây.
    """
    parts = str(id_token).split('.')
    if len(parts) != 3:
        raise GoogleOAuthError(
            'Không đọc được thông tin đăng nhập từ Google.',
            'id_token is not a well-formed JWT',
        )

    claims = _decode_jwt_segment(parts[1])
    invalid = 'Thông tin đăng nhập từ Google không hợp lệ.'

    if claims.get('iss') not in VALID_ISSUERS:
        raise GoogleOAuthError(invalid, f"id_token bad issuer: {claims.get('iss')!r}")

    audience = str(claims.get('aud') or '')
    if not secrets.compare_digest(audience, str(settings.GOOGLE_OAUTH_CLIENT_ID)):
        raise GoogleOAuthError(invalid, 'id_token audience does not match client id')

    now = int(time.time())
    try:
        expires_at = int(claims['exp'])
        issued_at = int(claims['iat'])
    except (KeyError, TypeError, ValueError):
        raise GoogleOAuthError(invalid, 'id_token missing/invalid exp or iat')

    if expires_at + CLOCK_SKEW_SECONDS < now:
        raise GoogleOAuthError(
            'Thông tin đăng nhập từ Google đã hết hạn. Vui lòng thử lại.',
            'id_token expired',
        )
    if issued_at - CLOCK_SKEW_SECONDS > now:
        raise GoogleOAuthError(invalid, 'id_token issued in the future')

    token_nonce = str(claims.get('nonce') or '')
    if not expected_nonce or not secrets.compare_digest(token_nonce, str(expected_nonce)):
        raise GoogleOAuthError(
            'Yêu cầu đăng nhập không hợp lệ. Vui lòng thử lại.',
            'id_token nonce mismatch',
        )

    email = str(claims.get('email') or '').strip()
    if not email:
        raise GoogleOAuthError(
            'Tài khoản Google này không chia sẻ email nên không thể đăng nhập.',
            'id_token missing email claim',
        )
    if claims.get('email_verified') is not True:
        raise GoogleOAuthError(
            'Email của tài khoản Google này chưa được xác thực.',
            f'id_token email_verified is not true for {email}',
        )

    hosted_domain = get_hosted_domain()
    if hosted_domain and str(claims.get('hd') or '').lower() != hosted_domain.lower():
        raise GoogleOAuthError(
            f'Chỉ tài khoản thuộc miền {hosted_domain} được phép đăng nhập.',
            f"id_token hd={claims.get('hd')!r} does not match required {hosted_domain!r}",
        )

    return claims


def identity_from_claims(claims):
    """Rút gọn claim thành thông tin danh tính mà ứng dụng cần."""
    return {
        'email': str(claims.get('email') or '').strip(),
        'google_sub': str(claims.get('sub') or ''),
        'given_name': str(claims.get('given_name') or '').strip(),
        'family_name': str(claims.get('family_name') or '').strip(),
        'full_name': str(claims.get('name') or '').strip(),
        'picture': str(claims.get('picture') or '').strip(),
        'hosted_domain': str(claims.get('hd') or '').strip(),
    }
