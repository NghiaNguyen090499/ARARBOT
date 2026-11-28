"""Template context shared by every page."""
from django.conf import settings
from django.templatetags.static import static


def _absolute(url, canonical_host, request):
    """
    Biến một đường dẫn thành URL tuyệt đối.

    ``og:image`` bắt buộc phải là URL tuyệt đối — Facebook và Zalo không giải
    được đường dẫn tương đối, và im lặng bỏ qua thẻ đó chứ không báo lỗi. Nên
    settings được phép khai đường dẫn static ngắn gọn, còn việc ghép host làm ở
    đây, một chỗ duy nhất.
    """
    if not url:
        return ""
    if url.startswith(("http://", "https://", "//")):
        return url
    if not url.startswith("/"):
        url = static(url)
    if canonical_host:
        return canonical_host.rstrip("/") + url
    return request.build_absolute_uri(url)


def seo(request):
    """Defaults for the ``{% block meta %}`` section in core/base.html.

    Per-page templates override the individual blocks; these are the fallbacks
    so no page ever ships without a description or a canonical URL.
    """
    canonical_host = (getattr(settings, "SEO_CANONICAL_HOST", "") or "").strip()
    if canonical_host and not canonical_host.startswith(("http://", "https://")):
        canonical_host = f"https://{canonical_host}"

    if canonical_host:
        canonical_url = canonical_host.rstrip("/") + request.path
    else:
        canonical_url = request.build_absolute_uri(request.path)

    image = _absolute(
        (getattr(settings, "SEO_DEFAULT_OG_IMAGE", "") or "").strip(),
        canonical_host,
        request,
    )
    width = int(getattr(settings, "SEO_DEFAULT_OG_IMAGE_WIDTH", 0) or 0)
    height = int(getattr(settings, "SEO_DEFAULT_OG_IMAGE_HEIGHT", 0) or 0)

    # Chọn kiểu thẻ Twitter theo tỉ lệ ảnh thật, không theo việc "có ảnh hay
    # không". Ảnh vuông đặt trong khung summary_large_image sẽ bị cắt hai đầu;
    # khung summary vuông mới hiển thị đúng.
    if image and width and height and width / height >= 1.5:
        twitter_card = "summary_large_image"
    elif image:
        twitter_card = "summary"
    else:
        twitter_card = "summary"

    return {
        "seo_site_name": getattr(settings, "SEO_SITE_NAME", "ARARBOT"),
        "seo_default_title": getattr(settings, "SEO_DEFAULT_TITLE", "Quản lý hội thoại đa kênh"),
        "seo_default_description": getattr(settings, "SEO_DEFAULT_DESCRIPTION", ""),
        "seo_canonical_url": canonical_url,
        "seo_default_image": image,
        "seo_default_image_width": width,
        "seo_default_image_height": height,
        "seo_twitter_card": twitter_card,
        "seo_locale": getattr(settings, "SEO_LOCALE", "vi_VN"),
        "seo_twitter_site": getattr(settings, "SEO_TWITTER_SITE", ""),
        "google_site_verification": getattr(settings, "GOOGLE_SITE_VERIFICATION", ""),
        "bing_site_verification": getattr(settings, "BING_SITE_VERIFICATION", ""),
        "facebook_domain_verification": getattr(settings, "FACEBOOK_DOMAIN_VERIFICATION", ""),
        "analytics_provider": getattr(settings, "ANALYTICS_PROVIDER", ""),
        "ga4_measurement_id": getattr(settings, "GA4_MEASUREMENT_ID", ""),
        "plausible_domain": getattr(settings, "PLAUSIBLE_DOMAIN", ""),
        "plausible_src": getattr(settings, "PLAUSIBLE_SRC", ""),
        "meta_pixel_id": getattr(settings, "META_PIXEL_ID", ""),
        "contact_zalo_url": getattr(settings, "CONTACT_ZALO_URL", ""),
        "contact_messenger_url": getattr(settings, "CONTACT_MESSENGER_URL", ""),
    }


def _new_lead_count():
    from core.models import MarketingLead

    return MarketingLead.objects.filter(status='new').count()


def workspace(request):
    """
    Workspace đang xem, cho bộ chọn trên thanh điều hướng.

    Phạm vi dữ liệu trước đây hoàn toàn vô hình: tài khoản bị gán vào một
    không gian rỗng sẽ thấy mọi trang trống mà không có manh mối nào về lý do.
    Đưa nó lên giao diện để trạng thái này tự nói ra, và để người dùng đổi
    được ngay tại chỗ.
    """
    user = getattr(request, "user", None)
    if not user or not getattr(user, "is_authenticated", False):
        return {}

    from core.company_scope import request_scope, selectable_companies
    from core.marketing_access import marketing_role

    company, sees_all = request_scope(request)
    options = selectable_companies(user)
    role = marketing_role(user)

    if company is not None:
        label = company.name
    elif sees_all:
        label = "Tất cả công ty"
    else:
        label = "Chưa có workspace"

    return {
        "workspace_company": company,
        "workspace_sees_all": bool(sees_all),
        "workspace_label": label,
        "workspace_options": options,
        "workspace_can_see_all": bool(user.is_superuser),
        # Không có gì để chọn thì không hiện bộ chọn: một dòng chữ tĩnh đủ rồi.
        "workspace_switchable": bool(user.is_superuser or len(options) > 1),
        # /fanpage/ và /bai-viet/ là của nội bộ ARAR: chỉ hiện menu cho ai có vai trò.
        "fanpage_nav": bool(role),
        # Badge "lead mới" trên menu: không có email báo lead thì đây là tín hiệu duy nhất.
        "marketing_new_leads": _new_lead_count() if role else 0,
    }


def llm_health(request):
    """
    Dải cảnh báo khi lớp AI đọc hội thoại đang lỗi (core/llm_health.py).

    Chỉ cho người đã đăng nhập: trang công khai không có gì để làm với nó, và
    một lượt đọc cache cho mỗi request ẩn danh là phí.
    """
    user = getattr(request, 'user', None)
    if not getattr(user, 'is_authenticated', False):
        return {}
    from . import llm_health as health

    state = health.status()
    # Sự cố đã qua thì tác vụ nền tự đọc lại (llm_health._schedule_backfill),
    # không còn gì để người dùng làm.
    if not state['alert']:
        return {}
    return {'llm_health': state}


def followup_nav(request):
    """Badge số tin nhắc lại đang chờ duyệt trên menu (core/followup.py)."""
    user = getattr(request, 'user', None)
    if not getattr(user, 'is_authenticated', False):
        return {}
    try:
        from .company_scope import scope_queryset
        from .models import FollowUp

        pending = scope_queryset(
            FollowUp.objects.filter(status=FollowUp.STATUS_PENDING_REVIEW), request,
        ).count()
    except Exception:
        pending = 0
    return {'followup_pending': pending}


def draft_review(request):
    """Tính năng duyệt tin còn bật không — để ẩn menu, nút và câu chữ về nháp."""
    return {'draft_review_enabled': bool(getattr(settings, 'DRAFT_REVIEW_ENABLED', False))}
