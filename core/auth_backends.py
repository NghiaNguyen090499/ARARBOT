"""
Authentication backends.

GoogleOAuthBackend chỉ được gọi tường minh từ luồng Google OAuth
(`authenticate(request, google_email=...)`) sau khi ID token đã được xác thực.
Backend này không bao giờ nhận username/password nên không thay đổi hành vi của
ModelBackend.

Provisioning (nếu bật) được thực hiện tường minh trong callback sau khi ID token
đã được xác thực; backend này chỉ chịu trách nhiệm resolve user để tạo session.
"""
import logging

from django.contrib.auth.backends import BaseBackend, ModelBackend
from django.contrib.auth.models import User

logger = logging.getLogger(__name__)


class EmailModelBackend(ModelBackend):
    """
    Đăng nhập bằng mật khẩu, dùng **email** làm định danh (không phân biệt hoa
    thường).

    Vẫn chấp nhận username thuần cho các tài khoản cũ chưa có email — nhờ vậy
    quản trị viên không bị khoá ngoài khi nâng cấp.
    """

    def authenticate(self, request, username=None, password=None, **kwargs):
        identifier = str(username or kwargs.get('email') or '').strip()
        if not identifier or password is None:
            return None

        from core.accounts import get_user_by_email

        user = get_user_by_email(identifier, active_only=False)
        if user is None:
            user = User.objects.filter(username__iexact=identifier).first()
        if user is None:
            # Chạy hasher một lần để thời gian phản hồi không tiết lộ email có tồn tại hay không.
            User().set_password(password)
            return None

        if user.check_password(password) and self.user_can_authenticate(user):
            return user
        return None


class GoogleOAuthBackend(BaseBackend):
    def authenticate(self, request, google_email=None, **kwargs):
        from core.accounts import get_user_by_email, normalize_email

        email = normalize_email(google_email)
        if not email:
            return None

        user = get_user_by_email(email)
        if user is None:
            logger.warning('Google login rejected: no active user with email=%s', email)
        return user

    def get_user(self, user_id):
        try:
            user = User.objects.get(pk=user_id)
        except User.DoesNotExist:
            return None
        return user if self.user_can_authenticate(user) else None

    def user_can_authenticate(self, user):
        return bool(getattr(user, 'is_active', False))
