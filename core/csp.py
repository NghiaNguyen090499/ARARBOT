"""
Dựng Content-Security-Policy cho production.

Tách khỏi ``chatdash/settings.py`` để test được: CSP là loại cấu hình mà sai thì
trang vẫn trả 200, HTML vẫn chứa đúng thẻ, nhưng trình duyệt chặn im lặng — chỉ
thấy trong console của khách. Hai lần đã xảy ra thật:

* ``form-action 'self'`` chặn đăng nhập Google. Form POST tới
  ``/auth/google/start/`` là cùng origin, nhưng view redirect sang
  ``accounts.google.com`` và Chrome áp ``form-action`` cho cả chuỗi redirect.
  Thông báo lỗi lại in ra URL form gốc nên rất dễ kết luận sai.
* ``script-src 'self'`` chặn ``gtag.js``, khiến GA4 mãi báo "chưa nhận được dữ
  liệu" dù thẻ đã nằm đúng trong ``<head>``.

Nguyên tắc: chỉ nới đúng host đang thực sự dùng, và nới theo cấu hình chứ không
nới sẵn.

Module này KHÔNG được import gì từ Django: nó được gọi trong lúc settings đang
nạp.
"""

# Host cần cho từng nhà cung cấp đo lường.
ANALYTICS_HOSTS = {
    'ga4': {
        'script': ('https://www.googletagmanager.com',),
        # GA4 gửi hit tới endpoint theo vùng (region1.google-analytics.com...)
        'connect': (
            'https://www.google-analytics.com',
            'https://*.google-analytics.com',
            'https://*.analytics.google.com',
            'https://www.googletagmanager.com',
        ),
    },
    'plausible': {
        'script': ('https://plausible.io',),
        'connect': ('https://plausible.io',),
    },
}

# Meta Pixel: fbevents.js tải từ connect.facebook.net, hit gửi tới facebook.com/tr
# (ảnh thì img-src https: đã cho, còn sendBeacon/fetch cần connect-src).
META_PIXEL_HOSTS = {
    'script': ('https://connect.facebook.net',),
    'connect': ('https://www.facebook.com', 'https://connect.facebook.net'),
}

# Đăng nhập Google cần được phép ở form-action vì redirect nằm trong chuỗi submit.
GOOGLE_AUTH_ORIGIN = 'https://accounts.google.com'


def build_csp(analytics_provider='', meta_pixel=False):
    """Trả về chuỗi CSP cho production.

    Args:
        analytics_provider: '' (tắt), 'ga4' hoặc 'plausible'.
        meta_pixel: True khi đã cấu hình META_PIXEL_ID. Pixel chạy song song với
            GA4/Plausible nên là cờ riêng, không phải một giá trị provider.
    """
    provider = str(analytics_provider or '').strip().lower()
    hosts = ANALYTICS_HOSTS.get(provider, {})

    script_src = ["'self'", "'unsafe-inline'"]
    script_src.extend(hosts.get('script', ()))

    connect_src = ["'self'"]
    connect_src.extend(hosts.get('connect', ()))

    if meta_pixel:
        script_src.extend(META_PIXEL_HOSTS['script'])
        connect_src.extend(META_PIXEL_HOSTS['connect'])

    directives = [
        "default-src 'self'",
        'script-src ' + ' '.join(script_src),
        "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com",
        "font-src 'self' data: https://fonts.gstatic.com",
        "img-src 'self' data: blob: https:",
        'connect-src ' + ' '.join(connect_src),
        "media-src 'self' data: blob:",
        "object-src 'none'",
        "base-uri 'self'",
        f"form-action 'self' {GOOGLE_AUTH_ORIGIN}",
        "frame-ancestors 'none'",
        'upgrade-insecure-requests',
    ]
    return '; '.join(directives)


def directive(csp, name):
    """Lấy phần giá trị của một directive trong chuỗi CSP ('' nếu không có)."""
    for part in str(csp or '').split(';'):
        part = part.strip()
        if part == name or part.startswith(name + ' '):
            return part[len(name):].strip()
    return ''
