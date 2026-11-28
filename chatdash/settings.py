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
# Content-Security-Policy (A-03 / SEC-01)
#
# Staged rollout. The console still has ~50 inline `onclick` handlers and
# several inline <script> blocks, so `script-src 'self'` would break it today.
# The baseline below keeps 'unsafe-inline' for scripts and styles but still
# earns its place: it pins every external origin, and shuts down clickjacking
# (frame-ancestors), <base> hijacking (base-uri) and off-site form posts
# (form-action) - none of which 'unsafe-inline' weakens.
#
# To tighten: put the strict candidate in CONTENT_SECURITY_POLICY_REPORT_ONLY,
# watch the violation reports, remove the inline handlers it flags, then promote
# the candidate to CONTENT_SECURITY_POLICY.
# Chuỗi CSP được dựng trong core/csp.py để test được — xem docstring ở đó về
# hai lần CSP chặn im lặng (đăng nhập Google và gtag.js).
from core.csp import build_csp  # noqa: E402  (settings đang nạp, import muộn có chủ đích)

CSP_BASELINE = build_csp(
    os.getenv("ANALYTICS_PROVIDER", ""),
    meta_pixel=bool(os.getenv("META_PIXEL_ID", "").strip()),
)

CONTENT_SECURITY_POLICY = os.getenv(
    "CONTENT_SECURITY_POLICY",
    CSP_BASELINE if IS_PRODUCTION else "",
)
CONTENT_SECURITY_POLICY_REPORT_ONLY = os.getenv(
    "CONTENT_SECURITY_POLICY_REPORT_ONLY", ""
)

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
    "chatdash.staticfiles.ChatDashStaticFilesConfig",
    "django.contrib.sitemaps",
    "corsheaders",
    "channels",
    "core",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "core.middleware.SecurityHeadersMiddleware",
    "core.middleware.RequestIdMiddleware",
    # Outer position on purpose: both run in the response phase and must see the
    # final response, including redirects and errors produced further inside.
    "core.middleware.NoIndexMiddleware",
    "core.middleware.ApiJsonErrorMiddleware",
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
        "DIRS": [BASE_DIR / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "builtins": ["core.templatetags.vi_time"],
            "context_processors": [
                "django.template.context_processors.debug",
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
                "core.context_processors.seo",
                "core.context_processors.workspace",
                "core.context_processors.llm_health",
                "core.context_processors.draft_review",
                "core.context_processors.followup_nav",
            ],
        },
    },
]

# Auth redirects
LOGIN_URL = "/login/"
LOGIN_REDIRECT_URL = "/"

AUTHENTICATION_BACKENDS = [
    # Email là danh tính đăng nhập; xem core/accounts.py.
    "core.auth_backends.EmailModelBackend",
    "core.auth_backends.GoogleOAuthBackend",
]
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
STATICFILES_DIRS = []

MEDIA_URL = "/media/"
MEDIA_ROOT = BASE_DIR / "media"

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# Upload limits
DATA_UPLOAD_MAX_MEMORY_SIZE = int(os.getenv("DATA_UPLOAD_MAX_MEMORY_SIZE", "10485760"))  # 10MB
FILE_UPLOAD_MAX_MEMORY_SIZE = int(os.getenv("FILE_UPLOAD_MAX_MEMORY_SIZE", "10485760"))  # 10MB

# ---------------------------------------------------------------------------
# SEO / social metadata
# ---------------------------------------------------------------------------
# The console itself is private (see core.middleware.NoIndexMiddleware); these
# values drive the public marketing/legal pages and social link previews.
SEO_SITE_NAME = os.getenv("SEO_SITE_NAME", "ARARBOT")
# Tiêu đề dự phòng cho trang không tự đặt title. Site chạy vi_VN nên mặc định
# cũng phải là tiếng Việt.
SEO_DEFAULT_TITLE = os.getenv("SEO_DEFAULT_TITLE", "Quản lý hội thoại đa kênh")
# Sản phẩm có 10 bộ mẫu ngành, nên mô tả không được tự bó vào riêng bán lẻ.
# Giữ dưới ~160 ký tự để Google không cắt giữa câu.
SEO_DEFAULT_DESCRIPTION = os.getenv(
    "SEO_DEFAULT_DESCRIPTION",
    "Chatbot AI trả lời tin nhắn Facebook, Zalo, website 24/7 và CRM theo dõi "
    "khách cho shop online, phòng khám, nhà bán sỉ. Có bộ mẫu sẵn cho từng ngành.",
)
# Ảnh xem trước khi dán link ra Facebook/Zalo. Nhận đường dẫn static tương đối
# (được ghép thành URL tuyệt đối trong core.context_processors.seo) hoặc một URL
# tuyệt đối. Để trống = không phát og:image.
SEO_DEFAULT_OG_IMAGE = os.getenv("SEO_DEFAULT_OG_IMAGE", "img/og-cover.png").strip()
# Kích thước thật của ảnh trên. Facebook dùng hai số này để dựng khung trước khi
# tải ảnh về; khai sai thì preview bị méo hoặc cắt cụt. Tỉ lệ >= 1.5 cũng là
# điều kiện để core.context_processors.seo nâng twitter:card lên khung lớn.
# Dựng lại ảnh bằng tools/make_og_image.py sau khi đổi tiêu đề hoặc mô tả.
SEO_DEFAULT_OG_IMAGE_WIDTH = int(os.getenv("SEO_DEFAULT_OG_IMAGE_WIDTH", "1200"))
SEO_DEFAULT_OG_IMAGE_HEIGHT = int(os.getenv("SEO_DEFAULT_OG_IMAGE_HEIGHT", "630"))
# Canonical host, e.g. "https://asa.arar.vn". Blank = derive from the request,
# which is fine in development but should be pinned in production so canonical
# URLs do not vary by the Host header.
SEO_CANONICAL_HOST = os.getenv("SEO_CANONICAL_HOST", "").strip()
SEO_LOCALE = os.getenv("SEO_LOCALE", "vi_VN")
SEO_TWITTER_SITE = os.getenv("SEO_TWITTER_SITE", "").strip()

# Xác minh quyền sở hữu site với công cụ tìm kiếm. Dán token vào env là thẻ meta
# tự xuất hiện trên trang public; để trống thì không render gì.
GOOGLE_SITE_VERIFICATION = os.getenv("GOOGLE_SITE_VERIFICATION", "").strip()
BING_SITE_VERIFICATION = os.getenv("BING_SITE_VERIFICATION", "").strip()
# Meta Business Settings > Thương hiệu > Miền: cần cho quảng cáo trỏ về domain này.
FACEBOOK_DOMAIN_VERIFICATION = os.getenv("FACEBOOK_DOMAIN_VERIFICATION", "").strip()

# Đo lường trang public. "ga4" hoặc "plausible"; để trống là tắt hẳn — không có
# script nào được nhúng, không cookie nào được đặt.
ANALYTICS_PROVIDER = os.getenv("ANALYTICS_PROVIDER", "").strip().lower()
GA4_MEASUREMENT_ID = os.getenv("GA4_MEASUREMENT_ID", "").strip()
PLAUSIBLE_DOMAIN = os.getenv("PLAUSIBLE_DOMAIN", "").strip()
PLAUSIBLE_SRC = os.getenv(
    "PLAUSIBLE_SRC", "https://plausible.io/js/script.tagged-events.js"
).strip()

# Meta (Facebook) Pixel + Conversions API cho quảng cáo Facebook. Để trống
# META_PIXEL_ID là tắt hẳn: không script, không cookie, CSP không nới.
# META_CAPI_ACCESS_TOKEN (System User token) bật gửi sự kiện Lead từ server, để
# vẫn đếm được khi trình chặn quảng cáo chặn Pixel. META_CAPI_TEST_EVENT_CODE chỉ
# dùng lúc kiểm tra trong Events Manager, xong thì xoá.
META_PIXEL_ID = os.getenv("META_PIXEL_ID", "").strip()
META_CAPI_ACCESS_TOKEN = os.getenv("META_CAPI_ACCESS_TOKEN", "").strip()
META_CAPI_TEST_EVENT_CODE = os.getenv("META_CAPI_TEST_EVENT_CODE", "").strip()
META_GRAPH_API_VERSION = os.getenv("META_GRAPH_API_VERSION", "v25.0").strip()

# Đăng bài Fanpage (core/fanpage.py). META_PAGE_TOKEN là token System User có
# pages_manage_posts; trống = tắt, admin vẫn soạn nháp được nhưng không gửi đi.
META_PAGE_ID = os.getenv("META_PAGE_ID", "").strip()
META_PAGE_TOKEN = os.getenv("META_PAGE_TOKEN", "").strip()
# Khung giờ đăng: thứ trong tuần (0 = thứ 2) và giờ VN.
FANPAGE_POST_WEEKDAYS = os.getenv("FANPAGE_POST_WEEKDAYS", "0,2,4").strip()
FANPAGE_POST_TIME = os.getenv("FANPAGE_POST_TIME", "20:00").strip()

# Nút liên hệ nổi trên trang public. Zalo: link OA (https://zalo.me/<oa_id>) hoặc
# số điện thoại (https://zalo.me/09xxxxxxxx) — trống thì không hiện nút Zalo.
# Messenger mặc định mở Fanpage META_PAGE_ID.
CONTACT_ZALO_URL = os.getenv("CONTACT_ZALO_URL", "").strip()
CONTACT_MESSENGER_URL = os.getenv(
    "CONTACT_MESSENGER_URL",
    f"https://m.me/{META_PAGE_ID}" if META_PAGE_ID else "",
).strip()
# Workspace nội bộ của ARAR: thành viên của nó dùng trang /fanpage/ theo vai trò
# (admin duyệt, manager soạn, agent xem). Trống = chỉ superuser.
FANPAGE_COMPANY_SLUG = os.getenv("FANPAGE_COMPANY_SLUG", "").strip()

# AI soạn nháp nội dung marketing (core/content_ai.py). Dùng chung khoá OpenRouter
# với phần đọc hội thoại nhưng model riêng (viết bài cần model viết tốt) và hạn
# mức tháng riêng để không ăn vào số dư mà bot trả lời khách đang dùng.
CONTENT_AI_MODEL = os.getenv("CONTENT_AI_MODEL", "anthropic/claude-sonnet-5.5").strip()
CONTENT_AI_MONTHLY_BUDGET_USD = os.getenv("CONTENT_AI_MONTHLY_BUDGET_USD", "10").strip()

# Nơi nhận thông báo có yêu cầu tư vấn mới từ website (cách nhau bằng dấu phẩy).
LEAD_NOTIFY_EMAILS = env_list("LEAD_NOTIFY_EMAILS", default=[])

# Application / Integrations
APP_PUBLIC_NAME = os.getenv("APP_PUBLIC_NAME", "ARARBOT")
APP_COMPANY_NAME = os.getenv("APP_COMPANY_NAME", APP_PUBLIC_NAME)
PRIVACY_CONTACT_EMAIL = os.getenv("PRIVACY_CONTACT_EMAIL", "admin@arar.vn")
# Tài khoản root được bảo vệ trong Admin Console. Bỏ trống nếu installation
# không cần cố định một root theo email.
SYSTEM_ROOT_EMAIL = os.getenv("SYSTEM_ROOT_EMAIL", "").strip().lower()

# Google OAuth (đăng nhập người dùng)
GOOGLE_OAUTH_CLIENT_ID = os.getenv("GOOGLE_OAUTH_CLIENT_ID", "").strip()
GOOGLE_OAUTH_CLIENT_SECRET = os.getenv("GOOGLE_OAUTH_CLIENT_SECRET", "").strip()
# Bỏ trống để suy ra từ request; production nên đặt tường minh cho khớp Google Console.
GOOGLE_OAUTH_REDIRECT_URI = os.getenv("GOOGLE_OAUTH_REDIRECT_URI", "").strip()
GOOGLE_OAUTH_SCOPES = tuple(env_list("GOOGLE_OAUTH_SCOPES", default=["openid", "email", "profile"]))
# Giới hạn theo Google Workspace domain (ví dụ "arar.vn"); bỏ trống = cho phép mọi domain.
GOOGLE_OAUTH_HOSTED_DOMAIN = os.getenv("GOOGLE_OAUTH_HOSTED_DOMAIN", "").strip()
GOOGLE_OAUTH_TIMEOUT = int(os.getenv("GOOGLE_OAUTH_TIMEOUT", "10"))
GOOGLE_OAUTH_ENABLED = env_bool(
    "GOOGLE_OAUTH_ENABLED",
    default=bool(GOOGLE_OAUTH_CLIENT_ID and GOOGLE_OAUTH_CLIENT_SECRET),
)
# Khi bật, email Google đã xác thực được tự tạo user + workspace cá nhân với
# quyền admin nội bộ. Mặc định tắt để installation cũ không vô tình mở signup.
GOOGLE_OAUTH_AUTO_PROVISION = env_bool("GOOGLE_OAUTH_AUTO_PROVISION", default=False)
if GOOGLE_OAUTH_ENABLED and not (GOOGLE_OAUTH_CLIENT_ID and GOOGLE_OAUTH_CLIENT_SECRET):
    raise ImproperlyConfigured(
        "GOOGLE_OAUTH_ENABLED requires GOOGLE_OAUTH_CLIENT_ID and GOOGLE_OAUTH_CLIENT_SECRET"
    )
if GOOGLE_OAUTH_ENABLED and IS_PRODUCTION and not GOOGLE_OAUTH_REDIRECT_URI.startswith("https://"):
    raise ImproperlyConfigured(
        "GOOGLE_OAUTH_REDIRECT_URI must be an explicit https URL in production"
    )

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
FACEBOOK_GRAPH_API_VERSION = os.getenv("FACEBOOK_GRAPH_API_VERSION", "v25.0")
FACEBOOK_OAUTH_SCOPES = tuple(
    env_list(
        "FACEBOOK_OAUTH_SCOPES",
        default=[
            "public_profile",
            "pages_show_list",
            "pages_manage_metadata",
            "pages_messaging",
        ],
    )
)
FACEBOOK_OAUTH_REDIRECT_URI = os.getenv(
    "FACEBOOK_OAUTH_REDIRECT_URI",
    "https://chat.mobilecity.vn/facebook/oauth/callback/"
)
FACEBOOK_WEBHOOK_VERIFY_TOKEN = os.getenv("FACEBOOK_WEBHOOK_VERIFY_TOKEN", "")
# Global kill switch for Facebook auto-replies. Webhook ingestion, conversation
# storage and manual agent replies keep working when this is disabled.
FACEBOOK_BOT_ENABLED = env_bool("FACEBOOK_BOT_ENABLED", default=True)

# Công tắc tổng của tính năng duyệt tin. Tắt (mặc định) thì không còn đường nào
# dẫn câu AI vào /duyet-tin/: bot hoặc gửi thẳng, hoặc im. Lịch giờ bot vẫn có
# hiệu lực nhưng đổi nghĩa — ngoài giờ bot im hẳn, người trực trả lời tay, thay
# vì AI soạn nháp chờ duyệt. Đã tắt từ 2026-11-13: lịch + duyệt tin chồng lên
# công tắc bot khiến bot im cả đêm mà không ai nhận ra.
DRAFT_REVIEW_ENABLED = env_bool("DRAFT_REVIEW_ENABLED", default=False)

# Chế độ duyệt tin: AI vẫn soạn câu trả lời nhưng dừng ở /duyet-tin/ chờ người
# bấm gửi. Mặc định tắt vì nó gắn tốc độ trả lời khách vào việc có người trực;
# bật theo từng Page ở /facebook/pages/, hoặc bật cả hệ thống bằng cờ này.
# Chỉ có tác dụng khi DRAFT_REVIEW_ENABLED bật.
DRAFT_REVIEW_MODE_DEFAULT = env_bool("DRAFT_REVIEW_MODE_DEFAULT", default=False)
# Nháp để quá lâu thì ngữ cảnh đã đổi; quá hạn sẽ bị chặn gửi thay vì gửi mù.
DRAFT_REVIEW_EXPIRY_MINUTES = int(os.getenv("DRAFT_REVIEW_EXPIRY_MINUTES", "30"))

# === Trích xuất hồ sơ khách từ hội thoại ===
# Hồ sơ khách từng chỉ được tạo khi agent Flowise chủ động gọi ngược về
# /flowise/webhook/ - một cấu hình nằm ngoài repo mà không ai kiểm soát được.
# Trên bản triển khai nào quên cấu hình nó, /customers/ và /sales/ trống rỗng
# dù hội thoại vẫn chảy về đều. Tác vụ nền dưới đây đọc chính transcript đang
# có, nên đường nạp thuộc về hệ thống chứ không thuộc về cấu hình từng agent.
PROFILE_EXTRACTION_ENABLED = env_bool("PROFILE_EXTRACTION_ENABLED", default=True)
# 'auto'   - mặc định: có khoá OpenAI-compatible (hoặc OPENROUTER_API_KEY) thì
#            dùng nó; không có thì thử Anthropic; không có nữa thì quy tắc.
# 'openai' - gọi một endpoint OpenAI-compatible bất kỳ: OpenRouter (mặc định),
#            OpenAI, Groq, DeepSeek, endpoint tương thích của Gemini, hoặc một
#            máy chủ tự dựng (vLLM/Ollama). Đổi nhà cung cấp = đổi URL + model.
# 'rules'  - chỉ dò SĐT/tên bằng quy tắc + bảng từ khoá, không gọi ra ngoài.
#            Bảng từ khoá không bao giờ đọc ra được *sản phẩm/dịch vụ* khách
#            hỏi, nên cột "SP quan tâm" ở /sales/ sẽ trống ở chế độ này.
# 'claude' - gọi Anthropic. Đắt hơn hẳn các lựa chọn trên cho cùng một việc
#            đọc-và-điền-ô, nên không còn là mặc định.
PROFILE_EXTRACTION_BACKEND = os.getenv("PROFILE_EXTRACTION_BACKEND", "auto").strip().lower()
# Để trống = lấy mặc định của backend đang chạy (xem core/profile_extraction.py:
# DEFAULT_OPENAI_MODEL / DEFAULT_CLAUDE_MODEL). Khai tên mô hình của backend này
# rồi đổi backend sang backend kia là lỗi cấu hình hay gặp nhất ở đây.
PROFILE_EXTRACTION_MODEL = os.getenv("PROFILE_EXTRACTION_MODEL", "").strip()
# Endpoint OpenAI-compatible. Mặc định trỏ OpenRouter vì repo đã dùng đúng chỗ
# đó cho việc đọc ảnh, nên phần lớn bản triển khai đã có sẵn khoá.
PROFILE_EXTRACTION_API_URL = os.getenv(
    "PROFILE_EXTRACTION_API_URL",
    "https://openrouter.ai/api/v1/chat/completions",
).strip()
# Để trống thì dùng lại OPENROUTER_API_KEY - khỏi phải dán cùng một khoá hai lần.
PROFILE_EXTRACTION_API_KEY = os.getenv("PROFILE_EXTRACTION_API_KEY", "").strip()
# Hàng rào SSRF cho URL trên: worker không được biến thành công cụ quét mạng
# nội bộ chỉ vì một biến môi trường bị sửa. Muốn trỏ vào máy chủ mô hình tự
# dựng trong LAN thì khai host đó ở đây.
PROFILE_EXTRACTION_ALLOWED_HOSTS = env_list(
    "PROFILE_EXTRACTION_ALLOWED_HOSTS", default=["openrouter.ai"]
)
PROFILE_EXTRACTION_TIMEOUT = int(os.getenv("PROFILE_EXTRACTION_TIMEOUT", "30"))
# Số lần thử lại cho những lỗi tự hết theo thời gian (402 in-flight budget, 429,
# 5xx). Tối đa 3; đặt 0 để tắt hẳn. Xem core/profile_extraction.RETRYABLE_STATUS.
PROFILE_EXTRACTION_RETRY_ATTEMPTS = int(os.getenv("PROFILE_EXTRACTION_RETRY_ATTEMPTS", "3"))
# Trần độ dài transcript gửi đi, tính bằng ký tự. Van chi phí: một hội thoại
# chăm sóc kéo dài vài tháng không được phép tốn gấp hai mươi lần một hội thoại
# thường, trong khi nhu cầu của khách nằm ở phần gần đây nhất.
PROFILE_EXTRACTION_MAX_CHARS = int(os.getenv("PROFILE_EXTRACTION_MAX_CHARS", "6000"))
# Số tin nhắn gần nhất đưa vào transcript. Đủ để nắm nhu cầu hiện tại mà không
# kéo cả lịch sử nhiều tháng vào mỗi lần chạy.
PROFILE_EXTRACTION_MAX_MESSAGES = int(os.getenv("PROFILE_EXTRACTION_MAX_MESSAGES", "40"))
# Gộp nhiều tin nhắn liên tiếp vào một lần chạy. Khách nhắn 5 tin trong 30 giây
# chỉ nên tốn một lượt trích xuất, không phải năm.
PROFILE_EXTRACTION_DEBOUNCE_SECONDS = int(os.getenv("PROFILE_EXTRACTION_DEBOUNCE_SECONDS", "180"))
# Có mở hồ sơ Sales cho khách chưa cho số điện thoại hay không. Mặc định tắt:
# một cái tên hiển thị Facebook chưa phải khách sales chăm được (không gọi
# được, không nhắn ngoài kênh đó được), và bảng Sales đầy dòng không thao tác
# được thì không ai dùng nó nữa. Hồ sơ hội thoại ở /customers/ vẫn được ghi.
PROFILE_EXTRACTION_CREATE_CONTACTS = env_bool(
    "PROFILE_EXTRACTION_CREATE_CONTACTS", default=False
)
ANTHROPIC_API_KEY = os.getenv("ANTHROPIC_API_KEY", "").strip()

FLOWISE_API_BASE = os.getenv("FLOWISE_API_BASE", "")
FLOWISE_FLOW_ID = os.getenv("FLOWISE_FLOW_ID", "")
FLOWISE_API_TOKEN = os.getenv("FLOWISE_API_TOKEN", "")
FLOWISE_WEBHOOK_SECRET = os.getenv("FLOWISE_WEBHOOK_SECRET", "")
FLOWISE_REPLAY_URL = os.getenv("FLOWISE_REPLAY_URL", "").strip()
FLOWISE_REQUEST_TIMEOUT = int(os.getenv("FLOWISE_REQUEST_TIMEOUT", "60"))
FLOWISE_ALLOWED_HOSTS = env_list("FLOWISE_ALLOWED_HOSTS", default=[])
FLOWISE_ALLOW_PRIVATE_HOSTS = env_bool("FLOWISE_ALLOW_PRIVATE_HOSTS", default=False)
FACEBOOK_REQUIRE_SIGNATURE = env_bool("FACEBOOK_REQUIRE_SIGNATURE", default=IS_PRODUCTION)
FLOWISE_WEBHOOK_REQUIRE_SECRET = env_bool("FLOWISE_WEBHOOK_REQUIRE_SECRET", default=IS_PRODUCTION)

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
IMAGE_EXTRACTION_ALLOWED_SCHEMES = tuple(
    env_list(
        "IMAGE_EXTRACTION_ALLOWED_SCHEMES",
        default=["https"] if IS_PRODUCTION else ["https", "http"],
    )
)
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
BOT_DOCUMENT_ASYNC = env_bool("BOT_DOCUMENT_ASYNC", default=IS_PRODUCTION)

# Webhook do người dùng cấu hình phải mặc định chỉ đi ra Internet công khai.
# Có thể allowlist domain cụ thể ở production; private host chỉ dành cho môi
# trường tự quản trị và phải bật tường minh.
AUTOMATION_WEBHOOK_ALLOWED_HOSTS = env_list("AUTOMATION_WEBHOOK_ALLOWED_HOSTS", default=[])
AUTOMATION_WEBHOOK_ALLOWED_SCHEMES = tuple(
    env_list("AUTOMATION_WEBHOOK_ALLOWED_SCHEMES", default=["https"])
)
AUTOMATION_WEBHOOK_ALLOW_PRIVATE_HOSTS = env_bool(
    "AUTOMATION_WEBHOOK_ALLOW_PRIVATE_HOSTS",
    default=False,
)
AUTOMATION_WEBHOOK_TIMEOUT = float(os.getenv("AUTOMATION_WEBHOOK_TIMEOUT", "5"))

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
READINESS_CELERY_TIMEOUT = float(os.getenv("READINESS_CELERY_TIMEOUT", "1.0"))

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
