"""Custom middleware for request tracking."""

import re
import uuid
from django.conf import settings
from .logging_filters import set_request_id


_REQUEST_ID_RE = re.compile(r"^[A-Za-z0-9_.:-]{1,128}$")


def _clean_request_id(value):
    request_id = str(value or "").strip()
    if request_id and _REQUEST_ID_RE.fullmatch(request_id):
        return request_id
    return str(uuid.uuid4())


class RequestIdMiddleware:
    """Inject/propagate X-Request-ID for correlation across logs."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        request_id = _clean_request_id(request.headers.get("X-Request-ID"))
        set_request_id(request_id)
        request.request_id = request_id
        try:
            response = self.get_response(request)
        finally:
            # Avoid leaking correlation id into logs emitted outside request scope.
            set_request_id("-")
        response["X-Request-ID"] = request_id
        return response


class SecurityHeadersMiddleware:
    """Set additional security headers in a centralized, env-driven way."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)

        permissions_policy = getattr(
            settings,
            "PERMISSIONS_POLICY",
            "geolocation=(), microphone=(), camera=(), payment=()",
        )
        cross_origin_resource_policy = getattr(
            settings,
            "CROSS_ORIGIN_RESOURCE_POLICY",
            "same-origin",
        )
        cross_origin_embedder_policy = getattr(
            settings,
            "SECURE_CROSS_ORIGIN_EMBEDDER_POLICY",
            "unsafe-none",
        )
        csp_policy = getattr(settings, "CONTENT_SECURITY_POLICY", "")
        csp_report_only = getattr(settings, "CONTENT_SECURITY_POLICY_REPORT_ONLY", "")

        response.setdefault("Permissions-Policy", permissions_policy)
        response.setdefault("Cross-Origin-Resource-Policy", cross_origin_resource_policy)
        response.setdefault("Cross-Origin-Embedder-Policy", cross_origin_embedder_policy)
        response.setdefault("X-Permitted-Cross-Domain-Policies", "none")
        if csp_policy:
            response.setdefault("Content-Security-Policy", csp_policy)
        # Report-only runs alongside the enforced policy: it is how a stricter
        # candidate policy gets validated against real traffic before it is
        # promoted to CONTENT_SECURITY_POLICY.
        if csp_report_only:
            response.setdefault(
                "Content-Security-Policy-Report-Only", csp_report_only
            )

        return response


class NoIndexMiddleware:
    """Send ``X-Robots-Tag: noindex, nofollow`` on internal (non-public) routes.

    robots.txt is a request, not a control: a dashboard URL that leaks through a
    referrer or a pasted link can still be indexed. This header is the actual
    enforcement, and it applies to every response - including redirects to the
    login page, which is how most internal URLs get discovered.

    Public marketing/legal pages are left untouched so they stay indexable.
    """

    DEFAULT_NOINDEX_PREFIXES = (
        "/sales/",
        "/customer/",
        "/customers/",
        "/kpi-dashboard/",
        "/statistics/",
        "/overview/",
        "/queue/",
        "/team/",
        "/audit-log/",
        "/bot-ai/",
        "/knowledge/",
        "/automations/",
        "/settings/",
        "/intent-studio/",
        "/flowise-logs/",
        "/flowise-intents/",
        "/flowise/",
        "/api_dashboard/",
        "/login/",
        "/admin/",
        "/admin-console/",
        "/bat-dau/",
        "/export/",
        "/export-session/",
        "/template-message/",
        "/c/",
        "/zalo/",
        "/facebook/",
        # Ảnh nhân viên gửi cho khách: Facebook/Zalo phải tải được nên route là
        # public, nhưng nội dung là dữ liệu hội thoại — không được index.
        "/uploads/",
        # Báo cáo chia sẻ bằng đường dẫn: public có chủ đích, nhưng là số liệu
        # nội bộ nên không được vào chỉ mục tìm kiếm.
        "/bao_cao_",
    )

    # Public routes that must stay indexable even if a broader prefix matches.
    DEFAULT_INDEXABLE_PATHS = (
        "/",
        "/solution/",
        "/giai-phap/",
        "/terms/",
        "/privacy/",
        "/privacy-policy/",
        "/data-deletion/",
        "/robots.txt",
        "/sitemap.xml",
    )

    def __init__(self, get_response):
        self.get_response = get_response
        self.noindex_prefixes = tuple(
            getattr(settings, "NOINDEX_PATH_PREFIXES", self.DEFAULT_NOINDEX_PREFIXES)
        )
        self.indexable_paths = frozenset(
            getattr(settings, "INDEXABLE_PATHS", self.DEFAULT_INDEXABLE_PATHS)
        )

    def _is_internal(self, path):
        if path in self.indexable_paths:
            return False
        return path.startswith(self.noindex_prefixes)

    def __call__(self, request):
        response = self.get_response(request)
        if self._is_internal(request.path):
            response.setdefault("X-Robots-Tag", "noindex, nofollow, noarchive")
        return response


class ApiJsonErrorMiddleware:
    """Guarantee JSON error bodies on API routes.

    ``@login_required`` answers an unauthenticated API call with a 302 to the
    login page, and Django's 403/404/500 handlers answer with HTML. A frontend
    ``fetch()`` then breaks inside ``JSON.parse`` instead of surfacing the real
    problem, so every API failure looks like a parse bug.

    This normalises the API surface: routes under ``API_PATH_PREFIXES`` always
    answer with ``{"ok": false, "error": ..., "status": ...}``.
    """

    DEFAULT_API_PREFIXES = ("/api_dashboard/",)

    STATUS_MESSAGES = {
        400: "Yêu cầu không hợp lệ",
        401: "Chưa đăng nhập hoặc thiếu token xác thực",
        403: "Không có quyền thực hiện thao tác này",
        404: "Không tìm thấy tài nguyên",
        405: "Phương thức HTTP không được hỗ trợ",
        413: "Dữ liệu gửi lên vượt quá giới hạn cho phép",
        429: "Vượt quá giới hạn số lần gọi, thử lại sau",
        500: "Lỗi hệ thống",
        502: "Lỗi kết nối dịch vụ phụ thuộc",
        503: "Dịch vụ tạm thời không khả dụng",
    }

    def __init__(self, get_response):
        self.get_response = get_response
        self.api_prefixes = tuple(
            getattr(settings, "API_PATH_PREFIXES", self.DEFAULT_API_PREFIXES)
        )
        self.login_url = getattr(settings, "LOGIN_URL", "/login/") or "/login/"

    def _is_api(self, path):
        return path.startswith(self.api_prefixes)

    def _json(self, request, status, error, extra=None):
        # Imported lazily so this module stays importable before app loading.
        from django.http import JsonResponse

        payload = {
            "ok": False,
            "error": error or self.STATUS_MESSAGES.get(status, "Lỗi không xác định"),
            "status": status,
        }
        request_id = getattr(request, "request_id", None)
        if request_id:
            payload["request_id"] = request_id
        if extra:
            payload.update(extra)
        return JsonResponse(payload, status=status)

    def __call__(self, request):
        response = self.get_response(request)

        if not self._is_api(request.path):
            return response

        status = response.status_code

        # An auth redirect on an API call means "not authenticated", not "go here".
        if status in (301, 302, 303, 307, 308):
            location = response.get("Location", "") or ""
            if self.login_url in location or location.startswith(self.login_url):
                return self._json(
                    request,
                    401,
                    self.STATUS_MESSAGES[401],
                    {"login_url": self.login_url},
                )
            return response

        if status < 400:
            return response

        # Views that already answer with JSON are left exactly as they are.
        content_type = (response.get("Content-Type") or "").split(";")[0].strip().lower()
        if content_type in ("application/json", "application/problem+json"):
            return response

        # Streaming responses (SSE) must not be buffered to inspect them.
        if getattr(response, "streaming", False):
            return response

        return self._json(request, status, self.STATUS_MESSAGES.get(status))
