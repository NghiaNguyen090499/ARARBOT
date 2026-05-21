"""Custom middleware for request tracking."""

import uuid
from django.conf import settings
from .logging_filters import set_request_id


class RequestIdMiddleware:
    """Inject/propagate X-Request-ID for correlation across logs."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        request_id = request.headers.get("X-Request-ID") or str(uuid.uuid4())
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

        response.setdefault("Permissions-Policy", permissions_policy)
        response.setdefault("Cross-Origin-Resource-Policy", cross_origin_resource_policy)
        response.setdefault("Cross-Origin-Embedder-Policy", cross_origin_embedder_policy)
        response.setdefault("X-Permitted-Cross-Domain-Policies", "none")
        if csp_policy:
            response.setdefault("Content-Security-Policy", csp_policy)

        return response
