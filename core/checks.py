"""Deploy-time checks specific to this project.

CI already runs ``manage.py check --deploy --fail-level WARNING``, so anything
reported here blocks a release.
"""
from django.conf import settings
from django.core.checks import Warning as CheckWarning, register

W001 = "ararbot.W001"
W002 = "ararbot.W002"
W003 = "ararbot.W003"


def _is_production():
    return bool(getattr(settings, "IS_PRODUCTION", False))


@register("ararbot", deploy=True)
def check_sales_rows_have_company(app_configs, **kwargs):
    """Sales rows with no company are invisible to every non-superuser.

    ``core.company_scope.scope_queryset`` is fail-closed, so a row left with
    ``company IS NULL`` after the migration silently disappears from the UI
    instead of leaking. Loud here, rather than a support ticket later.
    """
    try:
        from core.sales_models import SalesCustomer, SalesLead

        orphan_customers = SalesCustomer.objects.filter(company__isnull=True).count()
        orphan_leads = SalesLead.objects.filter(company__isnull=True).count()
    except Exception:
        # No database yet (build step, fresh checkout). Nothing to report.
        return []

    if not orphan_customers and not orphan_leads:
        return []

    return [
        CheckWarning(
            f"{orphan_customers} SalesCustomer and {orphan_leads} SalesLead rows "
            "have no company; they are hidden from every non-superuser account.",
            hint=(
                "Run: manage.py backfill_sales_company --company-code <CODE>. "
                "Use --dry-run first to see what would change."
            ),
            id=W001,
        )
    ]


@register("ararbot", deploy=True)
def check_content_security_policy(app_configs, **kwargs):
    """A production deployment should send a CSP."""
    policy = (getattr(settings, "CONTENT_SECURITY_POLICY", "") or "").strip()
    report_only = (
        getattr(settings, "CONTENT_SECURITY_POLICY_REPORT_ONLY", "") or ""
    ).strip()
    if policy or report_only or not _is_production():
        return []
    return [
        CheckWarning(
            "CONTENT_SECURITY_POLICY is empty, so no Content-Security-Policy "
            "header is sent.",
            hint=(
                "Set CONTENT_SECURITY_POLICY in the environment. "
                "production.env.example carries a starting policy; roll it out "
                "with CONTENT_SECURITY_POLICY_REPORT_ONLY first while the "
                "console still has inline handlers."
            ),
            id=W002,
        )
    ]


@register("ararbot", deploy=True)
def check_seo_canonical_host(app_configs, **kwargs):
    """Canonical URLs should not vary with the Host header in production."""
    if not _is_production():
        return []
    if (getattr(settings, "SEO_CANONICAL_HOST", "") or "").strip():
        return []
    return [
        CheckWarning(
            "SEO_CANONICAL_HOST is not set: canonical URLs and the robots.txt "
            "sitemap pointer are derived from the incoming Host header.",
            hint='Set SEO_CANONICAL_HOST, e.g. "https://asa.arar.vn".',
            id=W003,
        )
    ]
