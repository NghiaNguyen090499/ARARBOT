"""Network security helpers for outbound URL validation."""

from __future__ import annotations

import ipaddress
import socket
from urllib.parse import quote, urlparse, urlunparse


_LOCAL_HOSTS = {
    "localhost",
    "localhost.localdomain",
    "127.0.0.1",
    "::1",
    "0.0.0.0",  # nosec B104
}


def _normalize_host(host: str) -> str:
    return (host or "").strip().lower().rstrip(".")


def _normalize_allowed_hosts(hosts) -> set[str]:
    normalized = set()
    for host in hosts or []:
        item = _normalize_host(str(host))
        if item:
            normalized.add(item)
    return normalized


def _matches_allowed_host(hostname: str, allowed_hosts: set[str]) -> bool:
    if not allowed_hosts:
        return True
    hostname = _normalize_host(hostname)
    for allowed in allowed_hosts:
        if hostname == allowed or hostname.endswith(f".{allowed}"):
            return True
    return False


def _is_private_or_local_host(hostname: str) -> bool:
    host = _normalize_host(hostname)
    if not host:
        return True
    if host in _LOCAL_HOSTS:
        return True
    if host.endswith(".local") or host.endswith(".internal") or host.endswith(".localhost"):
        return True

    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return False

    return (
        ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
    )


def _hostname_resolves_private_or_local(hostname: str) -> bool:
    """Return True when DNS resolution points at a private/local address."""
    host = _normalize_host(hostname)
    if not host:
        return True

    try:
        addresses = socket.getaddrinfo(host, None, type=socket.SOCK_STREAM)
    except socket.gaierror:
        return False

    for address in addresses:
        try:
            ip = ipaddress.ip_address(address[4][0])
        except (IndexError, ValueError):
            continue
        if (
            ip.is_private
            or ip.is_loopback
            or ip.is_link_local
            or ip.is_multicast
            or ip.is_reserved
            or ip.is_unspecified
        ):
            return True
    return False


def validate_outbound_url(
    url: str,
    *,
    allowed_schemes=("https",),
    allowed_hosts=None,
    allow_private_hosts: bool = False,
):
    """
    Validate outbound URL and return (ok, reason).

    - Blocks private/local hosts unless explicitly allowed via allowlist.
    - Restricts scheme and optional host allowlist.
    """
    raw_url = (url or "").strip()
    if not raw_url:
        return False, "URL is empty"

    parsed = urlparse(raw_url)
    if parsed.scheme.lower() not in {s.lower() for s in (allowed_schemes or [])}:
        return False, f"Unsupported URL scheme: {parsed.scheme or 'unknown'}"

    if not parsed.hostname:
        return False, "URL missing hostname"

    normalized_allowlist = _normalize_allowed_hosts(allowed_hosts)
    host_explicitly_allowed = bool(normalized_allowlist) and _matches_allowed_host(
        parsed.hostname,
        normalized_allowlist,
    )
    if normalized_allowlist and not host_explicitly_allowed:
        return False, "Hostname not allowed"

    if _is_private_or_local_host(parsed.hostname) and not (
        allow_private_hosts or host_explicitly_allowed
    ):
        return False, "Private/local hostname is not allowed"

    if (
        not allow_private_hosts
        and not host_explicitly_allowed
        and _hostname_resolves_private_or_local(parsed.hostname)
    ):
        return False, "Hostname resolves to private/local address"

    return True, ""


def _build_flowise_base_path(base_path: str, *, target: str) -> str:
    path = (base_path or "").rstrip("/")
    if not path:
        return f"/api/v1/{target}"
    if path.endswith(f"/{target}"):
        return path
    if path.endswith("/api/v1"):
        return f"{path}/{target}"
    if path.endswith("/api"):
        return f"{path}/v1/{target}"
    if "/api/v1/" in path:
        # Replace unknown tail after /api/v1 with desired target
        prefix = path.split("/api/v1", 1)[0]
        return f"{prefix}/api/v1/{target}"
    return f"{path}/{target}"


def build_flowise_prediction_url(base_url: str, flow_id: str) -> str:
    """Build a stable Flowise prediction endpoint URL."""
    base = (base_url or "").strip()
    flow = quote((flow_id or "").strip(), safe="")
    if not base or not flow:
        return ""

    parsed = urlparse(base)
    path = _build_flowise_base_path(parsed.path, target="prediction")
    full_path = f"{path}/{flow}"
    return urlunparse((parsed.scheme, parsed.netloc, full_path, "", "", ""))


def build_flowise_chatmessage_url(base_url: str, chatflow_id: str) -> str:
    """Build a stable Flowise chatmessage endpoint URL."""
    base = (base_url or "").strip()
    flow = quote((chatflow_id or "").strip(), safe="")
    if not base or not flow:
        return ""

    parsed = urlparse(base)
    path = _build_flowise_base_path(parsed.path, target="chatmessage")
    full_path = f"{path}/{flow}"
    return urlunparse((parsed.scheme, parsed.netloc, full_path, "", "", ""))
