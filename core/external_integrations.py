"""Helpers for company-owned external API integrations."""

from __future__ import annotations

import logging
from typing import Any

import requests
from django.conf import settings
from django.utils import timezone

from core.admin_models import Company, ExternalIntegration
from core.network_security import validate_outbound_url


logger = logging.getLogger(__name__)


def get_company_flowise_config(company: Company | None) -> dict[str, Any]:
    """Return company-level Flowise config from the active integration registry."""
    if not company:
        return {}

    integration = (
        ExternalIntegration.objects.filter(
            company=company,
            provider='flowise',
            purpose='chatbot',
            is_active=True,
        )
        .order_by('-updated_at')
        .first()
    )
    if not integration:
        return {}
    return integration.flowise_config()


def _allowed_schemes_for_url(url: str):
    if getattr(settings, 'DEBUG', False):
        return ('https', 'http')
    return ('https',)


def test_external_integration_connection(integration: ExternalIntegration) -> dict[str, Any]:
    """
    Perform a small health-check request for a configured external integration.

    The result is persisted on the integration so the portal can show the latest
    state without calling the third-party service on every page load.
    """
    url = integration.health_check_url()
    config = integration.config if isinstance(integration.config, dict) else {}
    allowed_hosts = config.get('allowed_hosts')
    allow_private_hosts = bool(config.get('allow_private_hosts'))

    ok_url, reason = validate_outbound_url(
        url,
        allowed_schemes=_allowed_schemes_for_url(url),
        allowed_hosts=allowed_hosts,
        allow_private_hosts=allow_private_hosts,
    )
    if not ok_url:
        return _persist_test_result(
            integration,
            ok=False,
            status_code=None,
            error=f'Blocked URL: {reason}',
        )

    method = (integration.health_check_method or 'GET').upper()
    timeout = _parse_positive_int(config.get('request_timeout'), default=10)
    headers = integration.auth_headers()
    headers.setdefault('Accept', 'application/json')

    request_kwargs = {
        'method': method,
        'url': url,
        'headers': headers,
        'timeout': timeout,
        'allow_redirects': False,
    }
    if method == 'POST':
        request_kwargs['json'] = config.get('test_payload') if isinstance(config.get('test_payload'), dict) else {}

    try:
        response = requests.request(**request_kwargs)  # nosec B113
    except requests.exceptions.Timeout:
        return _persist_test_result(integration, ok=False, status_code=None, error='Request timeout')
    except requests.exceptions.RequestException as exc:
        logger.warning("External integration test failed for %s: %s", integration.id, exc)
        return _persist_test_result(integration, ok=False, status_code=None, error=str(exc)[:500])

    ok = response.status_code < 400
    error = '' if ok else response.text[:500]
    return _persist_test_result(
        integration,
        ok=ok,
        status_code=response.status_code,
        error=error,
    )


def _parse_positive_int(value, *, default: int) -> int:
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        return default
    return parsed if parsed > 0 else default


def _persist_test_result(
    integration: ExternalIntegration,
    *,
    ok: bool,
    status_code: int | None,
    error: str,
) -> dict[str, Any]:
    integration.last_checked_at = timezone.now()
    integration.last_status_code = status_code
    integration.last_error = error or ''
    integration.status = 'ok' if ok else 'error'
    if not integration.is_active:
        integration.status = 'disabled'
    integration.save(
        update_fields=[
            'last_checked_at',
            'last_status_code',
            'last_error',
            'status',
            'updated_at',
        ]
    )
    return {
        'ok': ok,
        'status_code': status_code,
        'error': error or '',
    }
