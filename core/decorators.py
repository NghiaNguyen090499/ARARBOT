"""
Custom decorators for authentication and authorization
"""
from functools import wraps
import hashlib
import logging
from django.http import JsonResponse
from django.middleware.csrf import CsrfViewMiddleware
from django.views.decorators.csrf import csrf_exempt
from django.core.cache import cache
from django.conf import settings
from .models import ApiToken

logger = logging.getLogger(__name__)


def _validate_authenticated_session(request, view_func):
    """Allow same-origin dashboard calls to use the logged-in session plus CSRF."""
    user = getattr(request, 'user', None)
    if not user or not user.is_authenticated:
        return False, None

    if request.method not in ('GET', 'HEAD', 'OPTIONS', 'TRACE'):
        csrf_check = CsrfViewMiddleware(lambda req: None)
        csrf_failure = csrf_check.process_view(request, view_func, (), {})
        if csrf_failure is not None:
            return False, JsonResponse({
                'ok': False,
                'error': 'CSRF verification failed'
            }, status=403)

    return True, None


def require_bearer_token(view_func):
    """
    Decorator to require Bearer token authentication for API views
    Checks Authorization header: Bearer <token>
    """
    @wraps(view_func)
    @csrf_exempt  # API endpoints don't need CSRF
    def wrapped_view(request, *args, **kwargs):
        auth_header = request.headers.get('Authorization', '')

        def allow_session_fallback():
            is_valid_session, csrf_error = _validate_authenticated_session(request, view_func)
            if csrf_error is not None:
                return csrf_error
            if is_valid_session:
                request.api_token = None
                return view_func(request, *args, **kwargs)
            return None

        if not auth_header.startswith('Bearer '):
            session_response = allow_session_fallback()
            if session_response is not None:
                return session_response
            return JsonResponse({
                'ok': False,
                'error': 'Missing or invalid Authorization header'
            }, status=401)
        
        token = auth_header[7:].strip()  # Remove 'Bearer ' prefix
        if not token:
            session_response = allow_session_fallback()
            if session_response is not None:
                return session_response
            return JsonResponse({
                'ok': False,
                'error': 'Missing bearer token'
            }, status=401)
        
        token_digest = hashlib.sha256(token.encode("utf-8")).hexdigest()
        token_cache_key = f"api_token:active:{token_digest}"
        invalid_cache_key = f"api_token:invalid:{token_digest}"

        if cache.get(invalid_cache_key):
            return JsonResponse({
                'ok': False,
                'error': 'Invalid or inactive token'
            }, status=401)

        api_token = None
        token_id = cache.get(token_cache_key)
        if token_id:
            api_token = ApiToken(id=token_id, token=token, is_active=True)
        else:
            try:
                api_token = ApiToken.objects.only("id", "token", "is_active").get(
                    token=token,
                    is_active=True,
                )
                cache.set(token_cache_key, str(api_token.id), timeout=60)
            except ApiToken.DoesNotExist:
                cache.set(invalid_cache_key, 1, timeout=30)
                session_response = allow_session_fallback()
                if session_response is not None:
                    return session_response
                return JsonResponse({
                    'ok': False,
                    'error': 'Invalid or inactive token'
                }, status=401)

        try:
            api_token.mark_used()
        except Exception as mark_exc:
            logger.warning("Failed to mark api token usage token_id=%s err=%s", api_token.id, mark_exc)
        request.api_token = api_token
        
        return view_func(request, *args, **kwargs)
    
    return wrapped_view


def _default_identity_getter(request):
    trust_xff = bool(getattr(settings, "RATE_LIMIT_TRUST_X_FORWARDED_FOR", False))
    if trust_xff:
        forwarded_for = request.META.get('HTTP_X_FORWARDED_FOR', '')
        if forwarded_for:
            return forwarded_for.split(',')[0].strip() or 'unknown'
    return request.META.get('REMOTE_ADDR', 'unknown')


def rate_limit(key_prefix: str, limit: int = 60, period: int = 60, identity_getter=None):
    """
    Simple fixed-window rate limit using Django cache.
    """
    if limit < 1:
        limit = 1
    if period < 1:
        period = 1

    identity_getter = identity_getter or _default_identity_getter

    def decorator(view_func):
        @wraps(view_func)
        def wrapped_view(request, *args, **kwargs):
            identity = str(identity_getter(request)).strip() or 'unknown'
            cache_key = f'rate:{key_prefix}:{identity}'

            try:
                if cache.add(cache_key, 1, timeout=period):
                    current = 1
                else:
                    try:
                        current = cache.incr(cache_key)
                    except ValueError:
                        cache.set(cache_key, 1, timeout=period)
                        current = 1

                if current > limit:
                    response = JsonResponse({
                        'ok': False,
                        'error': 'Too many requests',
                        'retry_after_seconds': period,
                    }, status=429)
                    response['Retry-After'] = str(period)
                    response['X-RateLimit-Limit'] = str(limit)
                    response['X-RateLimit-Remaining'] = "0"
                    return response
            except Exception as cache_exc:
                # Fail-open to keep API availability if cache/redis is degraded.
                logger.warning(
                    "Rate limit backend error key_prefix=%s identity=%s err=%s",
                    key_prefix,
                    identity,
                    cache_exc,
                )
                return view_func(request, *args, **kwargs)

            response = view_func(request, *args, **kwargs)
            try:
                remaining = max(0, limit - int(current))
                response['X-RateLimit-Limit'] = str(limit)
                response['X-RateLimit-Remaining'] = str(remaining)
            except Exception as header_exc:
                logger.debug("Could not attach rate limit headers: %s", header_exc)
            return response

        return wrapped_view

    return decorator

