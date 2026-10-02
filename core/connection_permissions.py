"""Shared helpers for scoping channel connections by user/company permissions."""

from __future__ import annotations

import uuid

from django.db.models import Q, QuerySet

from core.admin_models import UserRole
from core.facebook_models import FacebookPage
from core.zalo_models import ZaloOfficialAccount


CHANNEL_FACEBOOK = "facebook"
CHANNEL_ZALO = "zalo"


def user_company_ids_for_action(user, action: str, channel: str | None = None) -> list:
    """Return company ids where user may perform action on channel."""
    if not user or not getattr(user, "is_authenticated", False):
        return []

    roles = (
        UserRole.objects.filter(user=user, is_active=True, company__is_active=True)
        .select_related("company")
        .prefetch_related("channel_permissions")
    )
    return [
        role.company_id
        for role in roles
        if role.has_permission(action, channel=channel)
    ]


def user_can_manage_connection(user, connection) -> bool:
    """Check whether user can manage a specific Page/OA connection."""
    if not user or not getattr(user, "is_authenticated", False):
        return False
    if user.is_superuser:
        return True
    if getattr(connection, "user_id", None) == user.id:
        return True

    channel = CHANNEL_FACEBOOK if isinstance(connection, FacebookPage) else CHANNEL_ZALO
    company = getattr(connection, "company", None)
    if not company:
        return False

    return company.id in user_company_ids_for_action(user, "manage", channel=channel)


def scoped_connections(queryset: QuerySet, user, *, action: str = "view", channel: str):
    """
    Restrict a Page/OA queryset to connections the user may access.

    Superusers can see everything. Direct owners can see/manage their own
    connection. Company members are filtered by their role/channel permission.
    """
    if not user or not getattr(user, "is_authenticated", False):
        return queryset.none()
    if user.is_superuser:
        return queryset

    company_ids = user_company_ids_for_action(user, action, channel=channel)
    return queryset.filter(Q(user=user) | Q(company_id__in=company_ids)).distinct()


def scoped_facebook_pages(user, *, action: str = "view", active: bool | None = None):
    queryset = FacebookPage.objects.all()
    if active is not None:
        queryset = queryset.filter(is_active=active)
    return scoped_connections(queryset, user, action=action, channel=CHANNEL_FACEBOOK)


def scoped_zalo_oas(user, *, action: str = "view", active: bool | None = None):
    queryset = ZaloOfficialAccount.objects.all()
    if active is not None:
        queryset = queryset.filter(is_active=active)
    return scoped_connections(queryset, user, action=action, channel=CHANNEL_ZALO)


def is_session_authenticated(request) -> bool:
    user = getattr(request, "user", None)
    return bool(user and user.is_authenticated)


def _resolve_connection(queryset, external_field: str, external_id: str | None, label: str):
    if external_id:
        external_id = str(external_id).strip()
        lookup = Q(**{external_field: external_id})
        try:
            lookup |= Q(id=uuid.UUID(external_id))
        except (TypeError, ValueError, AttributeError):
            pass
        connection = queryset.filter(lookup).first()
        if not connection:
            return None, f"{label} not found or not permitted"
        return connection, ""

    count = queryset.count()
    if count == 0:
        return None, f"No active {label} found"
    if count > 1:
        return None, f"{external_field} is required when multiple active {label}s are configured"
    return queryset.first(), ""


def resolve_facebook_page_for_request(request, *, page_id: str | None = None, action: str = "send"):
    """Resolve an active FacebookPage for session or bearer-token API calls."""
    if is_session_authenticated(request):
        queryset = scoped_facebook_pages(request.user, action=action, active=True)
    else:
        queryset = FacebookPage.objects.filter(is_active=True)
    return _resolve_connection(queryset, "page_id", page_id, "Facebook Page")


def resolve_zalo_oa_for_request(request, *, oa_id: str | None = None, action: str = "send"):
    """Resolve an active ZaloOfficialAccount for session or bearer-token API calls."""
    if is_session_authenticated(request):
        queryset = scoped_zalo_oas(request.user, action=action, active=True)
    else:
        queryset = ZaloOfficialAccount.objects.filter(is_active=True)
    return _resolve_connection(queryset, "oa_id", oa_id, "Zalo OA")
