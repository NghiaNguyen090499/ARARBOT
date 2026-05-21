"""
Django settings for chatdash project.
"""

from pathlib import Path
from urllib.parse import urlparse
import os
import time
from django.core.exceptions import ImproperlyConfigured
from dotenv import load_dotenv

# Load environment variables
load_dotenv()

PROCESS_TIME_ZONE = os.getenv("TZ", "").strip()
if PROCESS_TIME_ZONE:
    os.environ["TZ"] = PROCESS_TIME_ZONE
    if hasattr(time, "tzset"):
        time.tzset()

BASE_DIR = Path(__file__).resolve().parent.parent


def env_bool(name: str, default: bool = False) -> bool:
    value = os.getenv(name)
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def env_list(name: str, default=None):
    raw = os.getenv(name, "")
    if not raw:
        return list(default or [])
    return [item.strip() for item in raw.split(",") if item.strip()]


def env_present(name: str) -> bool:
    value = os.getenv(name)
    return value is not None and value.strip() != ""


def env_required(name: str) -> str:
    value = os.getenv(name)
    if value:
        return value
    raise ImproperlyConfigured(f"Missing required environment variable: {name}")


def build_csrf_trusted_origins_from_hosts(hosts):
    """
    Derive CSRF_TRUSTED_ORIGINS from ALLOWED_HOSTS when env is missing.
    - Default to https origins.
    - Keep localhost variants available over http for local/proxy testing.
    - Support wildcard host entries like ".example.com" -> "https://*.example.com".
    """
    origins = []
    seen = set()
    for raw_host in hosts or []:
        host = str(raw_host or "").strip()
        if not host or host == "*":
            continue

        wildcard_host = host
        if host.startswith("."):
            wildcard_host = f"*.{host.lstrip('.')}"

        https_origin = f"https://{wildcard_host}"
        if https_origin not in seen:
            origins.append(https_origin)
            seen.add(https_origin)

        if host in {"localhost", "127.0.0.1"}:
            http_origin = f"http://{host}"
            if http_origin not in seen:
                origins.append(http_origin)
                seen.add(http_origin)

    return origins


def build_cors_allowed_origins(csrf_origins, hosts):
    """
    Derive CORS_ALLOWED_ORIGINS from CSRF origins/hosts.
    CORS only accepts explicit origins (no wildcard entries).
    """
    origins = []
    seen = set()

    for raw_origin in csrf_origins or []:
        origin = str(raw_origin or "").strip()
        if not origin or "*" in origin:
            continue
        if not (origin.startswith("https://") or origin.startswith("http://")):
            continue
        if origin not in seen:
            origins.append(origin)
            seen.add(origin)

    if origins:
        return origins

    for raw_host in hosts or []:
        host = str(raw_host or "").strip()
        if not host or host == "*" or host.startswith("."):
            continue
        https_origin = f"https://{host}"
        if https_origin not in seen:
            origins.append(https_origin)
            seen.add(https_origin)
        if host in {"localhost", "127.0.0.1"}:
            http_origin = f"http://{host}"
            if http_origin not in seen:
                origins.append(http_origin)
                seen.add(http_origin)

    return origins


# Environment mode
ENVIRONMENT = os.getenv("ENVIRONMENT", "development").strip().lower()
DEBUG = env_bool("DEBUG", default=(ENVIRONMENT != "production"))
IS_PRODUCTION = ENVIRONMENT == "production" or (not DEBUG)

# SECURITY WARNING: keep the secret key used in production secret!
if IS_PRODUCTION:
    SECRET_KEY = env_required("DJANGO_SECRET_KEY")
else:
    SECRET_KEY = os.getenv("DJANGO_SECRET_KEY", "django-insecure-dev-only-key")

# Hosts / CSRF
ALLOWED_HOSTS = env_list(
    "ALLOWED_HOSTS",
    default=[] if IS_PRODUCTION else ["localhost", "127.0.0.1"],
)
if IS_PRODUCTION and not env_present("ALLOWED_HOSTS"):
    raise ImproperlyConfigured("ALLOWED_HOSTS must be explicitly set in production")

CSRF_TRUSTED_ORIGINS = env_list("CSRF_TRUSTED_ORIGINS", default=[])
if IS_PRODUCTION and not CSRF_TRUSTED_ORIGINS:
    CSRF_TRUSTED_ORIGINS = build_csrf_trusted_origins_from_hosts(ALLOWED_HOSTS)
if IS_PRODUCTION and not CSRF_TRUSTED_ORIGINS:
    raise ImproperlyConfigured(
        "CSRF_TRUSTED_ORIGINS must be set (or derivable from ALLOWED_HOSTS) in production"
    )
APPEND_SLASH = False

# Cookie/Security
CSRF_COOKIE_HTTPONLY = env_bool("CSRF_COOKIE_HTTPONLY", default=False)
CSRF_COOKIE_SAMESITE = os.getenv("CSRF_COOKIE_SAMESITE", "Lax")
SESSION_COOKIE_SAMESITE = os.getenv("SESSION_COOKIE_SAMESITE", "Lax")
SESSION_COOKIE_HTTPONLY = env_bool("SESSION_COOKIE_HTTPONLY", default=True)

CSRF_COOKIE_SECURE = env_bool("CSRF_COOKIE_SECURE", default=IS_PRODUCTION)
SESSION_COOKIE_SECURE = env_bool("SESSION_COOKIE_SECURE", default=IS_PRODUCTION)
SECURE_SSL_REDIRECT = env_bool("SECURE_SSL_REDIRECT", default=IS_PRODUCTION)
SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
USE_X_FORWARDED_HOST = env_bool("USE_X_FORWARDED_HOST", default=True)

SECURE_HSTS_SECONDS = int(os.getenv("SECURE_HSTS_SECONDS", "31536000" if IS_PRODUCTION else "0"))
SECURE_HSTS_INCLUDE_SUBDOMAINS = env_bool("SECURE_HSTS_INCLUDE_SUBDOMAINS", default=IS_PRODUCTION)
SECURE_HSTS_PRELOAD = env_bool("SECURE_HSTS_PRELOAD", default=IS_PRODUCTION)
SECURE_CONTENT_TYPE_NOSNIFF = env_bool("SECURE_CONTENT_TYPE_NOSNIFF", default=IS_PRODUCTION)
SECURE_BROWSER_XSS_FILTER = env_bool("SECURE_BROWSER_XSS_FILTER", default=IS_PRODUCTION)
X_FRAME_OPTIONS = os.getenv("X_FRAME_OPTIONS", "DENY")
SECURE_REFERRER_POLICY = os.getenv("SECURE_REFERRER_POLICY", "strict-origin-when-cross-origin")
SECURE_CROSS_ORIGIN_OPENER_POLICY = os.getenv("SECURE_CROSS_ORIGIN_OPENER_POLICY", "same-origin")
SECURE_CROSS_ORIGIN_EMBEDDER_POLICY = os.getenv("SECURE_CROSS_ORIGIN_EMBEDDER_POLICY", "unsafe-none")
PERMISSIONS_POLICY = os.getenv(
    "PERMISSIONS_POLICY",
    "geolocation=(), microphone=(), camera=(), payment=()",
)
CROSS_ORIGIN_RESOURCE_POLICY = os.getenv("CROSS_ORIGIN_RESOURCE_POLICY", "same-origin")
CONTENT_SECURITY_POLICY = os.getenv("CONTENT_SECURITY_POLICY", "")

if IS_PRODUCTION:
    if DEBUG:
        raise ImproperlyConfigured("DEBUG must be False in production")

    required_true_flags = {
        "SECURE_SSL_REDIRECT": SECURE_SSL_REDIRECT,
        "SESSION_COOKIE_SECURE": SESSION_COOKIE_SECURE,
        "CSRF_COOKIE_SECURE": CSRF_COOKIE_SECURE,
        "SECURE_CONTENT_TYPE_NOSNIFF": SECURE_CONTENT_TYPE_NOSNIFF,
    }
    insecure_flags = [name for name, enabled in required_true_flags.items() if not enabled]
    if insecure_flags:
        raise ImproperlyConfigured(
            "These settings must be True in production: " + ", ".join(insecure_flags)
        )

    if SECURE_HSTS_SECONDS <= 0:
        raise ImproperlyConfigured("SECURE_HSTS_SECONDS must be > 0 in production")


INSTALLED_APPS = [
    "daphne",  # ASGI server for WebSocket support
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "corsheaders",
    "channels",
    "core",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "core.middleware.SecurityHeadersMiddleware",
    "core.middleware.RequestIdMiddleware",
    "corsheaders.middleware.CorsMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "chatdash.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.debug",
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ],
        },
    },
]

# Auth redirects
LOGIN_URL = "/login/"
LOGIN_REDIRECT_URL = "/"
LOGOUT_REDIRECT_URL = "/login/"

WSGI_APPLICATION = "chatdash.wsgi.application"
ASGI_APPLICATION = "chatdash.asgi.application"


# Database
DATABASE_URL = os.getenv("DATABASE_URL", "").strip()
if DATABASE_URL:
    parsed = urlparse(DATABASE_URL)
    if parsed.scheme not in {"postgres", "postgresql"}:
        raise ImproperlyConfigured("Only postgres/postgresql DATABASE_URL is supported")
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.postgresql",
            "NAME": parsed.path.lstrip("/"),
            "USER": parsed.username or "",
            "PASSWORD": parsed.password or "",
            "HOST": parsed.hostname or "",
            "PORT": parsed.port or 5432,
            "CONN_MAX_AGE": int(os.getenv("DB_CONN_MAX_AGE", "60")),
            "OPTIONS": {"sslmode": os.getenv("DB_SSLMODE", "prefer")},
        }
    }
else:
    if IS_PRODUCTION:
        raise ImproperlyConfigured("DATABASE_URL is required in production")
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.sqlite3",
            "NAME": BASE_DIR / "db.sqlite3",
        }
    }


AUTH_PASSWORD_VALIDATORS = [
    {
        "NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator",
    },
    {
        "NAME": "django.contrib.auth.password_validation.MinimumLengthValidator",
    },
    {
        "NAME": "django.contrib.auth.password_validation.CommonPasswordValidator",
    },
    {
        "NAME": "django.contrib.auth.password_validation.NumericPasswordValidator",
    },
]

LANGUAGE_CODE = "vi"
TIME_ZONE = "Asia/Ho_Chi_Minh"
USE_I18N = True
USE_TZ = True

STATIC_URL = "/static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
STATICFILES_DIRS = [BASE_DIR / "core" / "static"]

MEDIA_URL = "/media/"
MEDIA_ROOT = BASE_DIR / "media"

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# Upload limits
DATA_UPLOAD_MAX_MEMORY_SIZE = int(os.getenv("DATA_UPLOAD_MAX_MEMORY_SIZE", "10485760"))  # 10MB
FILE_UPLOAD_MAX_MEMORY_SIZE = int(os.getenv("FILE_UPLOAD_MAX_MEMORY_SIZE", "10485760"))  # 10MB

# Application / Integrations
FB_PAGE_TOKEN = os.getenv("FB_PAGE_TOKEN", "")
ZALO_OA_TOKEN = os.getenv("ZALO_OA_TOKEN", "")
API_BEARER_TOKEN = os.getenv("API_BEARER_TOKEN", "")

ZALO_APP_ID = os.getenv("ZALO_APP_ID", "")
ZALO_APP_SECRET = os.getenv("ZALO_APP_SECRET", "")
ZALO_OAUTH_REDIRECT_URI = os.getenv(
    "ZALO_OAUTH_REDIRECT_URI",
    "https://chat.mobilecity.vn/zalo/oauth/callback/"
)

FACEBOOK_APP_ID = os.getenv("FACEBOOK_APP_ID", "")
FACEBOOK_APP_SECRET = os.getenv("FACEBOOK_APP_SECRET", "")
FACEBOOK_OAUTH_REDIRECT_URI = os.getenv(
    "FACEBOOK_OAUTH_REDIRECT_URI",
    "https://chat.mobilecity.vn/facebook/oauth/callback/"
)
FACEBOOK_WEBHOOK_VERIFY_TOKEN = os.getenv("FACEBOOK_WEBHOOK_VERIFY_TOKEN", "")

FLOWISE_API_BASE = os.getenv("FLOWISE_API_BASE", "")
FLOWISE_FLOW_ID = os.getenv("FLOWISE_FLOW_ID", "")
FLOWISE_API_TOKEN = os.getenv("FLOWISE_API_TOKEN", "")
FLOWISE_WEBHOOK_SECRET = os.getenv("FLOWISE_WEBHOOK_SECRET", "")
FLOWISE_REPLAY_URL = os.getenv("FLOWISE_REPLAY_URL", "").strip()
FLOWISE_REQUEST_TIMEOUT = int(os.getenv("FLOWISE_REQUEST_TIMEOUT", "60"))
FLOWISE_ALLOWED_HOSTS = env_list("FLOWISE_ALLOWED_HOSTS", default=[])
FLOWISE_ALLOW_PRIVATE_HOSTS = env_bool("FLOWISE_ALLOW_PRIVATE_HOSTS", default=False)

OPENROUTER_API_KEY = os.getenv("OPENROUTER_API_KEY", "").strip()
IMAGE_EXTRACTION_ENABLED = env_bool("IMAGE_EXTRACTION_ENABLED", default=False)
IMAGE_EXTRACTION_MODEL = os.getenv(
    "IMAGE_EXTRACTION_MODEL",
    "google/gemini-3.1-flash-lite-preview",
).strip()
IMAGE_EXTRACTION_API_URL = os.getenv(
    "IMAGE_EXTRACTION_API_URL",
    "https://openrouter.ai/api/v1/chat/completions",
).strip()
IMAGE_EXTRACTION_TIMEOUT = int(os.getenv("IMAGE_EXTRACTION_TIMEOUT", "30"))
IMAGE_EXTRACTION_MAX_IMAGES = max(int(os.getenv("IMAGE_EXTRACTION_MAX_IMAGES", "2")), 1)
IMAGE_EXTRACTION_MAX_IMAGE_BYTES = int(os.getenv("IMAGE_EXTRACTION_MAX_IMAGE_BYTES", "5242880"))
FACEBOOK_IMAGE_BATCH_DEBOUNCE_SECONDS = float(os.getenv("FACEBOOK_IMAGE_BATCH_DEBOUNCE_SECONDS", "2"))

# KPI collection ask policy. Keep these configurable because the right prompt
# cadence depends on campaign traffic and the Flowise prompt in production.
KPI_PHONE_ASK_MIN_INBOUND_MESSAGES = int(os.getenv("KPI_PHONE_ASK_MIN_INBOUND_MESSAGES", "2"))
KPI_PHONE_ASK_COOLDOWN_MINUTES = int(os.getenv("KPI_PHONE_ASK_COOLDOWN_MINUTES", "5"))
KPI_NEED_ASK_MIN_INBOUND_MESSAGES = int(
    os.getenv("KPI_NEED_ASK_MIN_INBOUND_MESSAGES", str(KPI_PHONE_ASK_MIN_INBOUND_MESSAGES))
)
KPI_NEED_ASK_COOLDOWN_MINUTES = int(os.getenv("KPI_NEED_ASK_COOLDOWN_MINUTES", "5"))

if IS_PRODUCTION and (FLOWISE_API_BASE or FLOWISE_REPLAY_URL) and not FLOWISE_ALLOWED_HOSTS:
    raise ImproperlyConfigured("FLOWISE_ALLOWED_HOSTS must be set when Flowise URL is configured")

# Outbound link validation for bot document links
BOT_DOCUMENT_ALLOWED_DOMAINS = env_list("BOT_DOCUMENT_ALLOWED_DOMAINS", default=[])
BOT_DOCUMENT_ALLOWED_SCHEMES = tuple(env_list("BOT_DOCUMENT_ALLOWED_SCHEMES", default=["https"]))

# CORS
CORS_ALLOW_CREDENTIALS = env_bool("CORS_ALLOW_CREDENTIALS", default=False)
if env_bool("CORS_ALLOW_ALL_ORIGINS", default=(not IS_PRODUCTION)):
    if IS_PRODUCTION:
        raise ImproperlyConfigured("CORS_ALLOW_ALL_ORIGINS must be disabled in production")
    CORS_ALLOW_ALL_ORIGINS = True
else:
    CORS_ALLOW_ALL_ORIGINS = False
    CORS_ALLOWED_ORIGINS = env_list("CORS_ALLOWED_ORIGINS", default=[])
    if IS_PRODUCTION and not CORS_ALLOWED_ORIGINS:
        CORS_ALLOWED_ORIGINS = build_cors_allowed_origins(CSRF_TRUSTED_ORIGINS, ALLOWED_HOSTS)
    if IS_PRODUCTION and not CORS_ALLOWED_ORIGINS:
        raise ImproperlyConfigured(
            "CORS_ALLOWED_ORIGINS must be set (or derivable from CSRF_TRUSTED_ORIGINS/ALLOWED_HOSTS) in production"
        )

CORS_ALLOW_HEADERS = [
    "accept",
    "accept-encoding",
    "authorization",
    "content-type",
    "dnt",
    "origin",
    "user-agent",
    "x-csrftoken",
    "x-requested-with",
    "x-request-id",
]

# Cache
CACHE_URL = os.getenv("CACHE_URL", "").strip()
if IS_PRODUCTION and not CACHE_URL:
    raise ImproperlyConfigured("CACHE_URL is required in production for distributed cache/rate limit")
if CACHE_URL:
    CACHES = {
        "default": {
            "BACKEND": "django.core.cache.backends.redis.RedisCache",
            "LOCATION": CACHE_URL,
            "TIMEOUT": int(os.getenv("CACHE_DEFAULT_TIMEOUT", "300")),
        }
    }
else:
    CACHES = {
        "default": {
            "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
            "LOCATION": "chatdash-local-cache",
            "TIMEOUT": int(os.getenv("CACHE_DEFAULT_TIMEOUT", "300")),
        }
    }

# Channels / Redis
REDIS_URL = os.getenv("REDIS_URL", "").strip()
if not REDIS_URL:
    REDIS_URL = "redis://127.0.0.1:6379/0"

if IS_PRODUCTION and not env_present("REDIS_URL"):
    raise ImproperlyConfigured("REDIS_URL must be explicitly set in production")

WS_MAX_MESSAGE_BYTES = int(os.getenv("WS_MAX_MESSAGE_BYTES", "16384"))
WS_IDLE_TIMEOUT_SECONDS = int(os.getenv("WS_IDLE_TIMEOUT_SECONDS", "120"))
WS_PING_INTERVAL_SECONDS = int(os.getenv("WS_PING_INTERVAL_SECONDS", "25"))
WS_MAX_CONNECTIONS_PER_PROCESS = int(os.getenv("WS_MAX_CONNECTIONS_PER_PROCESS", "4000"))
USE_REDIS_CHANNEL_LAYER = env_bool("USE_REDIS_CHANNEL_LAYER", default=IS_PRODUCTION)

if USE_REDIS_CHANNEL_LAYER:
    # Redis-backed channels are required once HTTP and WebSocket traffic can land
    # on different worker processes.
    if not REDIS_URL:
        raise ImproperlyConfigured("REDIS_URL must be configured when USE_REDIS_CHANNEL_LAYER=True")
    CHANNEL_LAYERS = {
        "default": {
            "BACKEND": "channels_redis.core.RedisChannelLayer",
            "CONFIG": {
                "hosts": [REDIS_URL],
                "capacity": 1500,
                "expiry": 60,
            },
        }
    }
else:
    CHANNEL_LAYERS = {
        "default": {
            "BACKEND": "channels.layers.InMemoryChannelLayer"
        },
    }

# Celery
CELERY_BROKER_URL = os.getenv("CELERY_BROKER_URL", REDIS_URL)
CELERY_RESULT_BACKEND = os.getenv("CELERY_RESULT_BACKEND", CELERY_BROKER_URL)
CELERY_TASK_ALWAYS_EAGER = env_bool("CELERY_TASK_ALWAYS_EAGER", default=False)
CELERY_TASK_TIME_LIMIT = int(os.getenv("CELERY_TASK_TIME_LIMIT", "120"))
CELERY_TASK_SOFT_TIME_LIMIT = int(os.getenv("CELERY_TASK_SOFT_TIME_LIMIT", "90"))
CELERY_TASK_ACKS_LATE = env_bool("CELERY_TASK_ACKS_LATE", default=True)
CELERY_WORKER_PREFETCH_MULTIPLIER = int(os.getenv("CELERY_WORKER_PREFETCH_MULTIPLIER", "1"))
CELERY_BROKER_CONNECTION_RETRY_ON_STARTUP = env_bool(
    "CELERY_BROKER_CONNECTION_RETRY_ON_STARTUP",
    default=True,
)
PRODUCT_SYNC_ASYNC = env_bool("PRODUCT_SYNC_ASYNC", default=IS_PRODUCTION)
GSHEET_SYNC_QUEUE = os.getenv("GSHEET_SYNC_QUEUE", "gsheet_sync").strip() or "gsheet_sync"
GSHEET_REALTIME_SYNC_QUEUE = (
    os.getenv("GSHEET_REALTIME_SYNC_QUEUE", "gsheet_sync_realtime").strip() or "gsheet_sync_realtime"
)
GSHEET_SYNC_TASK_SOFT_TIME_LIMIT = int(os.getenv("GSHEET_SYNC_TASK_SOFT_TIME_LIMIT", "600"))
GSHEET_SYNC_TASK_TIME_LIMIT = int(
    os.getenv("GSHEET_SYNC_TASK_TIME_LIMIT", str(GSHEET_SYNC_TASK_SOFT_TIME_LIMIT + 60))
)
if GSHEET_SYNC_TASK_TIME_LIMIT <= GSHEET_SYNC_TASK_SOFT_TIME_LIMIT:
    GSHEET_SYNC_TASK_TIME_LIMIT = GSHEET_SYNC_TASK_SOFT_TIME_LIMIT + 60
GSHEET_UPSERT_TIMEOUT_SECONDS = int(os.getenv("GSHEET_UPSERT_TIMEOUT_SECONDS", "20"))
GSHEET_UPSERT_MAX_ATTEMPTS = max(int(os.getenv("GSHEET_UPSERT_MAX_ATTEMPTS", "2")), 1)
GSHEET_UPSERT_RETRY_DELAY_SECONDS = int(os.getenv("GSHEET_UPSERT_RETRY_DELAY_SECONDS", "2"))
GSHEET_SYNC_STATUS_POLL_TIMEOUT_SECONDS = int(
    os.getenv(
        "GSHEET_SYNC_STATUS_POLL_TIMEOUT_SECONDS",
        str(GSHEET_SYNC_TASK_TIME_LIMIT + 120),
    )
)

# API/rate-limit behavior
RATE_LIMIT_TRUST_X_FORWARDED_FOR = env_bool("RATE_LIMIT_TRUST_X_FORWARDED_FOR", default=False)
API_TOKEN_LAST_USED_UPDATE_INTERVAL = int(os.getenv("API_TOKEN_LAST_USED_UPDATE_INTERVAL", "60"))

# Readiness checks
READINESS_CHECK_CACHE = env_bool("READINESS_CHECK_CACHE", default=True)
READINESS_CHECK_REDIS = env_bool("READINESS_CHECK_REDIS", default=IS_PRODUCTION)
READINESS_CHECK_CELERY = env_bool("READINESS_CHECK_CELERY", default=False)

# Email
EMAIL_BACKEND = os.getenv("EMAIL_BACKEND", "django.core.mail.backends.smtp.EmailBackend")
EMAIL_HOST = os.getenv("EMAIL_HOST", "smtp.gmail.com")
EMAIL_PORT = int(os.getenv("EMAIL_PORT", "587"))
EMAIL_USE_TLS = env_bool("EMAIL_USE_TLS", default=True)
EMAIL_HOST_USER = os.getenv("EMAIL_HOST_USER", "")
EMAIL_HOST_PASSWORD = os.getenv("EMAIL_HOST_PASSWORD", "")
DEFAULT_FROM_EMAIL = os.getenv("DEFAULT_FROM_EMAIL", EMAIL_HOST_USER)
ADMIN_EMAIL = os.getenv("ADMIN_EMAIL", "")

# Logging
LOG_LEVEL = os.getenv("LOG_LEVEL", "INFO")
LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {
        "standard": {
            "format": "%(asctime)s %(levelname)s [%(name)s] [%(request_id)s] %(message)s",
        },
    },
    "filters": {
        "request_id": {
            "()": "core.logging_filters.RequestIdFilter",
        },
    },
    "handlers": {
        "console": {
            "class": "logging.StreamHandler",
            "formatter": "standard",
            "filters": ["request_id"],
        },
    },
    "root": {
        "handlers": ["console"],
        "level": LOG_LEVEL,
    },
}
GSHEET_WEBAPP_URL = os.getenv("GSHEET_WEBAPP_URL", "").strip()
GSHEET_DAILY_WEBAPP_URL = os.getenv("GSHEET_DAILY_WEBAPP_URL", "").strip()
GSHEET_SPREADSHEET_URL = os.getenv("GSHEET_SPREADSHEET_URL", "").strip()
GSHEET_DAILY_SPREADSHEET_URL = os.getenv("GSHEET_DAILY_SPREADSHEET_URL", "").strip()
