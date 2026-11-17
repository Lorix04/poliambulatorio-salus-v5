"""Trusted-proxy address resolution and environment-aware response headers."""

from __future__ import annotations

import ipaddress

from app.v2.platform.config import AppEnvironment, Settings


def _address(value: str):
    try:
        parsed = ipaddress.ip_address(value.strip())
    except ValueError:
        return None
    return parsed.ipv4_mapped if isinstance(parsed, ipaddress.IPv6Address) else parsed


def _trusted(address, networks) -> bool:
    return any(address.version == network.version and address in network for network in networks)


def canonical_client_address(
    peer: str | None,
    forwarded_for: str | None,
    trusted_networks,
) -> str | None:
    """Return the first untrusted hop from the right of a validated proxy chain."""
    if peer is None:
        return None
    peer_address = _address(peer)
    if peer_address is None:
        # The ASGI peer is server-controlled. Preserve a bounded representation,
        # but never consult a client-provided forwarding header in this case.
        return peer[:128].replace("\r", "").replace("\n", "")
    normalized_peer = str(peer_address)
    if not forwarded_for or not _trusted(peer_address, trusted_networks):
        return normalized_peer
    parts = [part.strip() for part in forwarded_for.split(",")]
    parsed = [_address(part) for part in parts]
    if not parts or any(part is None for part in parsed):
        return normalized_peer
    chain = [*parsed, peer_address]
    while len(chain) > 1 and _trusted(chain[-1], trusted_networks):
        chain.pop()
    return str(chain[-1])


def apply_security_headers(headers, settings: Settings) -> None:
    headers["X-Content-Type-Options"] = "nosniff"
    headers["Referrer-Policy"] = "no-referrer"
    headers["X-Frame-Options"] = "DENY"
    headers["Content-Security-Policy"] = (
        "default-src 'none'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'"
    )
    headers["Cache-Control"] = "no-store"
    if settings.app_env is AppEnvironment.PRODUCTION_LIKE:
        headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
