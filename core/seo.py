"""SEO surface: robots.txt, sitemap.xml and shared metadata defaults.

Rule for this project: the console is private, the marketing/legal pages are
public. Only the public set is advertised to crawlers; everything else is
disallowed here and additionally sealed with ``X-Robots-Tag`` by
``core.middleware.NoIndexMiddleware`` (robots.txt alone is only a request).
"""
import os
from datetime import datetime, timezone as dt_timezone
from pathlib import Path

from django.conf import settings
from django.contrib.sitemaps import Sitemap
from django.http import HttpResponse
from django.urls import reverse
from django.views.decorators.cache import cache_control
from django.views.decorators.http import require_GET

BASE_DIR = Path(__file__).resolve().parent


def _file_mtime(*paths):
    """Thời điểm sửa gần nhất trong các file nội dung của một trang.

    ``lastmod`` chỉ có ích khi nó nói thật. Lấy mtime của chính file sinh ra nội
    dung (template, pack JSON) là cách gần đúng nhất mà không phải nhớ cập nhật
    tay mỗi lần sửa. Không đọc được file nào thì bỏ ``lastmod`` cho URL đó.
    """
    stamps = []
    for path in paths:
        try:
            stamps.append(os.path.getmtime(path))
        except OSError:
            continue
    if not stamps:
        return None
    return datetime.fromtimestamp(max(stamps), tz=dt_timezone.utc)

# Public, indexable pages. Keep in sync with
# NoIndexMiddleware.DEFAULT_INDEXABLE_PATHS.
# (url name, priority, changefreq, các file nội dung dùng cho lastmod)
PUBLIC_ROUTE_NAMES = (
    ("home", 1.0, "weekly", ("templates/core/solution_landing.html",)),
    ("terms_of_service", 0.3, "yearly", ("templates/core/terms_of_service.html",)),
    ("privacy_policy", 0.3, "yearly", ("templates/core/privacy_policy.html",)),
    ("data_deletion_instructions", 0.2, "yearly", ("templates/core/data_deletion.html",)),
    # /solution/ cố tình KHÔNG có ở đây: nó đã thành 301 về `/`, quảng cáo một
    # URL chuyển hướng chỉ làm loãng tín hiệu.
    #
    # /login/ là cửa vào console, không phải trang tiếp thị: không quảng cáo cho
    # crawler. Nó được gắn X-Robots-Tag noindex trong NoIndexMiddleware, và cố ý
    # KHÔNG đưa vào Disallow bên dưới — chặn crawl thì crawler không đọc được
    # chính cái thẻ noindex đó, nên URL vẫn có thể nằm trong kết quả tìm kiếm.
)

# Everything a crawler must never walk into.
DISALLOWED_PREFIXES = (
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
    "/admin/",
    "/admin-console/",
    "/bao_cao_",
    "/bat-dau/",
    "/export/",
    "/export-session/",
    "/template-message/",
    "/c/",
    "/zalo/",
    "/facebook/",
    "/media/",
    "/fanpage/",
    "/bai-viet/",
)


class IndustryPagesSitemap(Sitemap):
    """
    Trang đích theo lĩnh vực, sinh từ core/industry_packs/*.json.

    Thêm một file pack là có thêm một URL trong sitemap, không phải sửa ở đây.
    """

    protocol = "https"
    changefreq = "monthly"

    def items(self):
        from core.industry_pages import landing_pages

        return [""] + [page["url_slug"] for page in landing_pages()]

    def location(self, slug):
        if not slug:
            return reverse("industry_index")
        return reverse("industry_landing", args=[slug])

    def priority(self, slug):
        # Trang tổng hợp là đầu mối liên kết nội bộ nên xếp cao hơn trang lẻ.
        return 0.8 if not slug else 0.7

    def lastmod(self, slug):
        """Nội dung trang lĩnh vực sinh từ pack JSON + template, lấy mtime của cả hai."""
        from core.industry_pages import landing_pages

        packs_dir = BASE_DIR / "industry_packs"
        template = BASE_DIR / "templates/core/industry_landing.html"

        if not slug:
            return _file_mtime(
                BASE_DIR / "templates/core/industry_index.html",
                *packs_dir.glob("*.json"),
            )

        pack_slug = ""
        for page in landing_pages():
            if page["url_slug"] == slug:
                pack_slug = page.get("pack_slug", "")
                break

        candidates = [template]
        if pack_slug:
            candidates += list(packs_dir.glob(f"{pack_slug}.json"))
        if len(candidates) == 1:
            candidates += list(packs_dir.glob("*.json"))
        return _file_mtime(*candidates)


class PublicPagesSitemap(Sitemap):
    """Only the public pages - never a console route."""

    protocol = "https"

    def items(self):
        return list(PUBLIC_ROUTE_NAMES)

    def location(self, item):
        return reverse(item[0])

    def priority(self, item):
        return item[1]

    def changefreq(self, item):
        return item[2]

    def lastmod(self, item):
        return _file_mtime(*[BASE_DIR / rel for rel in item[3]])


class ArticlesSitemap(Sitemap):
    """Bài hướng dẫn, sinh từ core/articles/*.json."""

    protocol = "https"
    changefreq = "monthly"

    def items(self):
        from core.article_pages import articles

        return [""] + [article["slug"] for article in articles()]

    def location(self, slug):
        if not slug:
            return reverse("article_index")
        return reverse("article_detail", args=[slug])

    def priority(self, slug):
        return 0.7 if not slug else 0.6

    def lastmod(self, slug):
        """Bài: lần lưu cuối trong DB. Trang danh sách: bài mới sửa gần nhất."""
        from core.article_pages import articles

        loaded = articles()
        if not slug:
            stamps = [a['updated_at'] for a in loaded if a.get('updated_at')]
            return max(stamps) if stamps else None
        for article in loaded:
            if article["slug"] == slug:
                return article.get('updated_at')
        return None


SITEMAPS = {
    "public": PublicPagesSitemap,
    "industries": IndustryPagesSitemap,
    "articles": ArticlesSitemap,
}


@require_GET
@cache_control(max_age=86400, public=True)
def robots_txt(request):
    """Serve robots.txt with a sitemap pointer derived from the live host."""
    canonical_host = (getattr(settings, "SEO_CANONICAL_HOST", "") or "").strip()
    if canonical_host:
        base = canonical_host.rstrip("/")
        if not base.startswith(("http://", "https://")):
            base = f"https://{base}"
    else:
        base = request.build_absolute_uri("/").rstrip("/")

    lines = ["User-agent: *"]
    lines += [f"Disallow: {prefix}" for prefix in DISALLOWED_PREFIXES]
    lines += [
        "Allow: /giai-phap/",
        "Allow: /huong-dan/",
        # Ảnh minh hoạ bài viết: cho Google Ảnh, dù phần còn lại của /media/ bị chặn.
        "Allow: /media/articles/",
        "Allow: /terms/",
        "Allow: /privacy-policy/",
        "Allow: /data-deletion/",
        "",
        f"Sitemap: {base}/sitemap.xml",
        "",
    ]
    return HttpResponse("\n".join(lines), content_type="text/plain; charset=utf-8")
