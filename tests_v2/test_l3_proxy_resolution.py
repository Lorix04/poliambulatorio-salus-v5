"""Lotto 3 closure (decision 1): the shipped configuration must identify the trusted proxy (nginx) reliably.

Docker assigns the nginx address dynamically and changes it on recreation, so an exact CIDR in TRUSTED_PROXIES is
only stable with a pinned address. `dns:<service>` entries are resolved by the backend with a short TTL (the same
pattern nginx uses for `web`), fail closed when resolution fails, and never widen the trusted set beyond the resolved
host addresses. Forwarded headers arriving from an untrusted peer are ignored and reported once (no address logged).
"""

from __future__ import annotations

import asyncio
import ipaddress
import json
import logging
from pathlib import Path

import httpx
import pytest
from sqlalchemy import select

from app.v2.identity.models import AuthThrottle
from app.v2.identity.security import hash_auth_throttle
from app.v2.main import create_app
from app.v2.platform.config import ConfigurationError, Settings
from app.v2.security.proxies import TrustedProxyResolver
from tests_v2.identity_support import THROTTLE_HMAC_KEY, create_user
from tests_v2.test_identity_api import ORIGIN

ROOT = Path(__file__).resolve().parents[1]


# --- configuration -------------------------------------------------------------------------------------------------

def test_dns_entries_are_parsed_as_hostnames_not_networks(runtime_settings: Settings) -> None:
    settings = runtime_settings.model_copy(update={"trusted_proxies": "10.251.40.5/32, dns:frontend"})
    assert settings.trusted_proxy_networks() == (ipaddress.ip_network("10.251.40.5/32"),)
    assert settings.trusted_proxy_hostnames() == ("frontend",)


@pytest.mark.parametrize("value", ["dns:", "dns:*", "dns:bad_host", "dns:a..b", "dns:-front", "dns:front end",
                                   "dns:" + "a" * 64, "not-a-cidr", "frontend"])
def test_invalid_dns_entries_and_bare_names_fail_at_startup(runtime_settings: Settings, value: str) -> None:
    settings = runtime_settings.model_copy(update={"trusted_proxies": value})
    with pytest.raises(ConfigurationError):
        settings.trusted_proxy_networks()
    with pytest.raises(ConfigurationError):
        settings.trusted_proxy_hostnames()


def test_shipped_defaults_trust_the_nginx_service_by_name() -> None:
    setup = (ROOT / "Setup_Salus_V5.ps1").read_text(encoding="utf-8")
    plan = (ROOT / "docs/v2/operations-plan.md").read_text(encoding="utf-8")
    assert "'SALUS_TRUSTED_PROXIES=dns:frontend'" in setup
    assert "SALUS_TRUSTED_PROXIES=127.0.0.1/32" not in setup  # never matches nginx in the Compose topology
    assert "   SALUS_TRUSTED_PROXIES=dns:frontend\n" in plan
    assert "SALUS_TRUSTED_PROXIES:?" in (ROOT / "compose.v2.yml").read_text(encoding="utf-8")  # still fail-closed


# --- resolver ------------------------------------------------------------------------------------------------------

class FakeLookup:
    def __init__(self, answers):
        self.answers = answers
        self.calls = 0

    async def __call__(self, host: str):
        self.calls += 1
        answer = self.answers[host]
        if isinstance(answer, Exception):
            raise answer
        return answer


class FakeMonotonic:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


def _run(coro):
    return asyncio.run(coro)


def test_resolver_returns_static_networks_plus_resolved_host_addresses() -> None:
    lookup = FakeLookup({"frontend": ["10.251.40.5"]})
    resolver = TrustedProxyResolver((ipaddress.ip_network("10.9.9.9/32"),), ("frontend",), lookup=lookup)
    networks = _run(resolver.networks())
    assert set(networks) == {ipaddress.ip_network("10.9.9.9/32"), ipaddress.ip_network("10.251.40.5/32")}


def test_resolver_caches_for_the_ttl_and_follows_a_recreated_container() -> None:
    lookup, clock = FakeLookup({"frontend": ["10.251.40.5"]}), FakeMonotonic()
    resolver = TrustedProxyResolver((), ("frontend",), lookup=lookup, ttl_seconds=10, monotonic=clock)

    async def scenario():
        first = await resolver.networks()
        again = await resolver.networks()
        lookup.answers["frontend"] = ["10.251.40.9"]  # nginx recreated with a new address
        clock.now += 10.5
        moved = await resolver.networks()
        return first, again, moved

    first, again, moved = _run(scenario())
    assert first == again == (ipaddress.ip_network("10.251.40.5/32"),)
    assert lookup.calls == 2
    assert moved == (ipaddress.ip_network("10.251.40.9/32"),)  # the old address is no longer trusted


def test_resolver_fails_closed_and_reports_once_when_resolution_fails() -> None:
    reports = []
    lookup, clock = FakeLookup({"frontend": OSError("no such host")}), FakeMonotonic()
    resolver = TrustedProxyResolver((), ("frontend",), lookup=lookup, ttl_seconds=10, monotonic=clock,
                                    on_failure=lambda: reports.append("failed"))

    async def scenario():
        out = [await resolver.networks()]
        clock.now += 11
        out.append(await resolver.networks())
        return out

    assert _run(scenario()) == [(), ()]
    assert reports == ["failed"]  # reported once, not on every request


def test_resolver_ignores_scoped_and_maps_ipv4_mapped_answers() -> None:
    lookup = FakeLookup({"frontend": ["fe80::1%eth0", "::ffff:10.251.40.5", "fd00::5"]})
    resolver = TrustedProxyResolver((), ("frontend",), lookup=lookup)
    assert set(_run(resolver.networks())) == {ipaddress.ip_network("10.251.40.5/32"), ipaddress.ip_network("fd00::5/128")}


# --- application wiring --------------------------------------------------------------------------------------------

def _login_through(settings, lookup, peer="127.0.0.1"):
    async def attempt() -> int:
        application = create_app(settings, proxy_lookup=lookup)
        transport = httpx.ASGITransport(app=application, client=(peer, 50000))
        try:
            async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
                response = await client.post(
                    "/api/v2/auth/login", headers={**ORIGIN, "X-Forwarded-For": "198.51.100.22"},
                    json={"email": "mario.rossi@example.com", "password": "Password errata abbastanza lunga",
                          "account_context": "PATIENT"})
                return response.status_code
        finally:
            application.state.engine.dispose()
    return asyncio.run(attempt())


def _bucket_for(identity_database, host: str) -> bool:
    with identity_database() as db:
        buckets = set(db.scalars(select(AuthThrottle.bucket_hash)))
    return hash_auth_throttle("mario.rossi@example.com", host, key=THROTTLE_HMAC_KEY) in buckets


def test_proxy_trusted_by_name_forwards_the_client_address(identity_database, runtime_settings: Settings) -> None:
    create_user(identity_database)
    settings = runtime_settings.model_copy(update={"trusted_origins": "http://testserver", "trusted_proxies": "dns:frontend"})
    assert _login_through(settings, FakeLookup({"frontend": ["127.0.0.1"]})) == 401
    assert _bucket_for(identity_database, "198.51.100.22")


def test_unresolvable_proxy_name_fails_closed_to_the_peer(identity_database, runtime_settings: Settings) -> None:
    create_user(identity_database)
    settings = runtime_settings.model_copy(update={"trusted_origins": "http://testserver", "trusted_proxies": "dns:frontend"})
    assert _login_through(settings, FakeLookup({"frontend": OSError("NXDOMAIN")})) == 401
    assert _bucket_for(identity_database, "127.0.0.1")
    assert not _bucket_for(identity_database, "198.51.100.22")


def test_forwarded_header_from_untrusted_peer_is_ignored_and_reported_once_without_addresses(
    identity_database, runtime_settings: Settings, caplog
) -> None:
    create_user(identity_database)
    settings = runtime_settings.model_copy(update={"trusted_origins": "http://testserver", "trusted_proxies": "dns:frontend"})
    lookup = FakeLookup({"frontend": ["10.251.40.5"]})  # the peer 127.0.0.1 is NOT the proxy

    async def attempts() -> None:
        application = create_app(settings, proxy_lookup=lookup)
        transport = httpx.ASGITransport(app=application, client=("127.0.0.1", 50000))
        try:
            async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
                for _ in range(3):
                    await client.post("/api/v2/auth/login", headers={**ORIGIN, "X-Forwarded-For": "198.51.100.22"},
                                      json={"email": "mario.rossi@example.com", "password": "Password errata abbastanza lunga",
                                            "account_context": "PATIENT"})
        finally:
            application.state.engine.dispose()

    api_logger = logging.getLogger("salus.v2.api")  # propagate=False: attach the capture handler directly
    api_logger.addHandler(caplog.handler)
    try:
        with caplog.at_level(logging.WARNING, logger="salus.v2.api"):
            asyncio.run(attempts())
    finally:
        api_logger.removeHandler(caplog.handler)
    assert _bucket_for(identity_database, "127.0.0.1")
    warnings = [json.loads(r.getMessage()) for r in caplog.records if "untrusted_forwarded_header" in r.getMessage()]
    assert len(warnings) == 1
    assert "198.51.100.22" not in caplog.text and "127.0.0.1" not in caplog.text


# --- closure review fixes (F1, F3, F5) ------------------------------------------------------------------------------

def test_requests_without_forwarded_header_never_resolve_the_proxy_name(identity_database, runtime_settings: Settings) -> None:
    # F1: healthchecks (no X-Forwarded-For) ran the lookup; at cold start nginx did not exist yet -> false warning
    settings = runtime_settings.model_copy(update={"trusted_origins": "http://testserver", "trusted_proxies": "dns:frontend"})
    lookup = FakeLookup({"frontend": OSError("NXDOMAIN")})

    async def calls() -> None:
        application = create_app(settings, proxy_lookup=lookup)
        transport = httpx.ASGITransport(app=application, client=("127.0.0.1", 50000))
        try:
            async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
                for _ in range(3):
                    await client.get("/health")
        finally:
            application.state.engine.dispose()

    asyncio.run(calls())
    assert lookup.calls == 0


def test_failed_resolution_is_retried_after_a_short_negative_ttl() -> None:
    lookup, clock = FakeLookup({"frontend": OSError("NXDOMAIN")}), FakeMonotonic()
    resolver = TrustedProxyResolver((), ("frontend",), lookup=lookup, ttl_seconds=10, monotonic=clock)

    async def scenario():
        await resolver.networks()
        lookup.answers["frontend"] = ["10.251.40.5"]
        clock.now += 1.5  # well inside the 10 s positive TTL
        return await resolver.networks()

    assert _run(scenario()) == (ipaddress.ip_network("10.251.40.5/32"),)


def test_unexpected_lookup_errors_fail_closed() -> None:
    reports = []
    lookup = FakeLookup({"frontend": RuntimeError("resolver bug")})
    resolver = TrustedProxyResolver((), ("frontend",), lookup=lookup, on_failure=lambda: reports.append(1))
    assert _run(resolver.networks()) == ()
    assert reports == [1]


def test_resolved_answers_are_capped_and_unroutable_answers_dropped() -> None:
    answers = ["0.0.0.0", "224.0.0.1", "::", "ff02::1"] + [f"10.251.40.{i}" for i in range(10, 30)]
    resolver = TrustedProxyResolver((), ("frontend",), lookup=FakeLookup({"frontend": answers}))
    networks = _run(resolver.networks())
    assert len(networks) == 8
    assert all(not n.network_address.is_unspecified and not n.network_address.is_multicast for n in networks)
