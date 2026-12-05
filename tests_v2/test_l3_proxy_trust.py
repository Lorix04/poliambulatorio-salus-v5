"""Lotto 3 F-B: client address identification behind the trusted reverse proxy.

Findings reproduced at runtime on the QA stack (LOTTO_3_TRUSTED_PROXY_MATRIX.csv):
- nginx appended the client-supplied X-Forwarded-For, so a trusted range wider than nginx let clients choose their address;
- native IPv6 addresses were treated as malformed (IPv4-mapped conversion returned None), collapsing IPv6 clients onto the peer;
- with duplicate X-Forwarded-For header lines only the first one was read;
- TRUSTED_PROXIES accepted ``0.0.0.0/0`` / ``::/0`` and IPv4-mapped entries that can never match.
"""

from __future__ import annotations

import asyncio
import ipaddress
import random
import re
from pathlib import Path

import httpx
import pytest
from sqlalchemy import select

from app.v2.identity.models import AuthThrottle
from app.v2.identity.security import hash_auth_throttle
from app.v2.main import create_app
from app.v2.platform.config import ConfigurationError, Settings
from app.v2.security.http import canonical_client_address
from tests_v2.identity_support import THROTTLE_HMAC_KEY, create_user
from tests_v2.test_identity_api import ORIGIN

ROOT = Path(__file__).resolve().parents[1]
V4_PROXY = (ipaddress.ip_network("10.0.0.0/8"),)
V6_PROXY = (ipaddress.ip_network("fd00::/8"),)


# --- canonical_client_address: IPv6 -------------------------------------------------------------------------------
# Fails if _address() returns IPv6Address.ipv4_mapped (None for native IPv6) instead of the address itself.

def test_native_ipv6_forwarded_client_is_resolved_not_treated_as_malformed() -> None:
    assert canonical_client_address("10.0.0.2", "2001:db8::7", V4_PROXY) == "2001:db8::7"


def test_native_ipv6_trusted_peer_consults_forwarded_chain() -> None:
    assert canonical_client_address("fd00::2", "203.0.113.7", V6_PROXY) == "203.0.113.7"
    assert canonical_client_address("fd00::2", "2001:db8::7, fd00::3", V6_PROXY) == "2001:db8::7"


def test_ipv6_peer_is_canonicalized_so_one_client_has_one_bucket() -> None:
    assert canonical_client_address("2001:DB8:0:0::9", None, ()) == "2001:db8::9"


def test_ipv4_mapped_peer_still_matches_ipv4_trusted_network() -> None:
    assert canonical_client_address("::ffff:10.0.0.2", "203.0.113.7", V4_PROXY) == "203.0.113.7"


def test_scoped_ipv6_hops_are_malformed_so_scopes_cannot_mint_new_buckets() -> None:
    # Review L3-S3: "2001:db8::7%x" parses on Python 3.12 and str() keeps the scope -> unlimited distinct keys.
    assert canonical_client_address("10.0.0.2", "2001:db8::7%a", V4_PROXY) == "10.0.0.2"
    assert canonical_client_address("10.0.0.2", "2001:db8::7%b", V4_PROXY) == "10.0.0.2"
    assert canonical_client_address("fd00::2", "203.0.113.7, fd00::3%eth0", V6_PROXY) == "fd00::2"


# --- canonical_client_address: duplicate header lines --------------------------------------------------------------
# Fails if more than one X-Forwarded-For line is accepted (or only the first line is read).

def test_duplicate_forwarded_header_lines_fail_closed_to_peer() -> None:
    assert canonical_client_address("10.0.0.2", ["203.0.113.7", "198.51.100.9"], V4_PROXY) == "10.0.0.2"
    assert canonical_client_address("10.0.0.2", ["203.0.113.7"], V4_PROXY) == "203.0.113.7"
    assert canonical_client_address("10.0.0.2", [], V4_PROXY) == "10.0.0.2"


def test_duplicate_forwarded_headers_from_trusted_peer_key_the_throttle_on_the_peer(
    identity_database, runtime_settings: Settings
) -> None:
    create_user(identity_database)
    settings = runtime_settings.model_copy(update={"trusted_origins": "http://testserver", "trusted_proxies": "127.0.0.1/32"})

    async def attempt() -> int:
        application = create_app(settings)
        transport = httpx.ASGITransport(app=application, client=("127.0.0.1", 50000))
        try:
            async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
                response = await client.post(
                    "/api/v2/auth/login",
                    headers=[("Origin", ORIGIN["Origin"]), ("X-Forwarded-For", "203.0.113.7"),
                             ("X-Forwarded-For", "198.51.100.9")],
                    json={"email": "mario.rossi@example.com", "password": "Password errata abbastanza lunga",
                          "account_context": "PATIENT"},
                )
                return response.status_code
        finally:
            application.state.engine.dispose()

    assert asyncio.run(attempt()) == 401
    with identity_database() as db:
        buckets = set(db.scalars(select(AuthThrottle.bucket_hash)))
    expected = hash_auth_throttle("mario.rossi@example.com", "127.0.0.1", key=THROTTLE_HMAC_KEY)
    spoofed = hash_auth_throttle("mario.rossi@example.com", "203.0.113.7", key=THROTTLE_HMAC_KEY)
    assert buckets == {expected}
    assert spoofed not in buckets


# --- property: spoof resistance (seeded, stdlib random; Hypothesis is not a project dependency) --------------------

def _random_ip(rng: random.Random, *, trusted: bool) -> str:
    if trusted:
        if rng.random() < 0.5:
            return str(ipaddress.IPv4Address(int(ipaddress.IPv4Address("10.0.0.0")) + rng.randrange(1, 2**24 - 1)))
        return str(ipaddress.IPv6Address(int(ipaddress.IPv6Address("fd00::")) + rng.randrange(1, 2**64)))
    if rng.random() < 0.5:
        while True:
            candidate = ipaddress.IPv4Address(rng.randrange(1, 2**32 - 1))
            if candidate not in V4_PROXY[0]:
                return str(candidate)
    while True:
        candidate = ipaddress.IPv6Address(rng.randrange(1, 2**128 - 1))
        if candidate.ipv4_mapped is None and candidate not in V6_PROXY[0]:
            return str(candidate)


def test_property_client_supplied_hops_left_of_the_real_client_never_change_the_result() -> None:
    rng = random.Random(20261129)
    networks = V4_PROXY + V6_PROXY
    for _ in range(2000):
        client = _random_ip(rng, trusted=False)
        attacker_prefix = [_random_ip(rng, trusted=rng.random() < 0.3) for _ in range(rng.randrange(0, 4))]
        proxies = [_random_ip(rng, trusted=True) for _ in range(rng.randrange(1, 4))]
        peer, inner = proxies[-1], proxies[:-1]
        chain = ", ".join(attacker_prefix + [client] + inner)
        assert canonical_client_address(peer, chain, networks) == str(ipaddress.ip_address(client)), chain


def test_property_untrusted_peer_always_wins_over_any_forwarded_value() -> None:
    rng = random.Random(29112026)
    networks = V4_PROXY + V6_PROXY
    for _ in range(2000):
        peer = _random_ip(rng, trusted=False)
        forwarded = ", ".join(_random_ip(rng, trusted=rng.random() < 0.5) for _ in range(rng.randrange(1, 4)))
        assert canonical_client_address(peer, forwarded, networks) == str(ipaddress.ip_address(peer))


# --- TRUSTED_PROXIES validation -------------------------------------------------------------------------------------
# Fails if trusted_proxy_networks() accepts a catch-all or an IPv4-mapped entry.

@pytest.mark.parametrize("value", ["0.0.0.0/0", "::/0", "10.0.0.5/32, 0.0.0.0/0", "::ffff:10.0.0.5/128", "::ffff:0:0/96",
                                   # review L3-S2: near catch-all splits (IPv4 shorter than /8, IPv6 shorter than /32)
                                   "0.0.0.0/1,128.0.0.0/1", "10.0.0.0/7", "::/1,8000::/1", "2000::/3"])
def test_trusted_proxies_rejects_catch_all_and_ipv4_mapped_entries(runtime_settings: Settings, value: str) -> None:
    invalid = runtime_settings.model_copy(update={"trusted_proxies": value})
    with pytest.raises(ConfigurationError):
        invalid.trusted_proxy_networks()


@pytest.mark.parametrize("value", ["10.251.40.5/32", "10.251.40.0/27", "172.16.0.0/12", "10.0.0.0/8", "fd00::5/128",
                                   "fd00:1234::/32", "127.0.0.1/32"])
def test_trusted_proxies_accepts_explicit_networks(runtime_settings: Settings, value: str) -> None:
    assert runtime_settings.model_copy(update={"trusted_proxies": value}).trusted_proxy_networks()


# --- nginx edge contract --------------------------------------------------------------------------------------------
# Fails if nginx appends the client-supplied header ($proxy_add_x_forwarded_for) or passes X-Real-IP/Forwarded through.

def _api_location() -> str:
    nginx = (ROOT / "infrastructure/nginx/default.conf").read_text(encoding="utf-8")
    start = nginx.index("location /api/ {")
    return nginx[start:nginx.index("}", start)]


def test_nginx_overwrites_forwarded_for_with_the_tcp_peer() -> None:
    block = _api_location()
    assert "proxy_set_header X-Forwarded-For $remote_addr;" in block
    assert "$proxy_add_x_forwarded_for" not in (ROOT / "infrastructure/nginx/default.conf").read_text(encoding="utf-8")


# C02.1 (C02-EXT-03): the six pre-authentication credential endpoints, each in exactly one family with its own per-client
# bucket, so saturating the ordinary login no longer blocks the verified alternative path or the account endpoints
# (reproduced at runtime before the fix); one aggregate bucket over all six keeps the total per-client work bounded.
PREAUTH_FAMILIES = {
    "POST/api/v2/auth/login": "login",
    "POST/api/v2/auth/login/verified": "alternative",
    "POST/api/v2/auth/login/verified/options": "alternative",
    "POST/api/v2/auth/password-recovery": "account",
    "POST/api/v2/auth/password-reset": "account",
    "POST/api/v2/auth/invitations/activate": "account",
}
FAMILY_ZONES = {"login": "salus_login", "alternative": "salus_login_alternative", "account": "salus_account"}
AGGREGATE_ZONE = "salus_preauth"


def _nginx() -> str:
    return (ROOT / "infrastructure/nginx/default.conf").read_text(encoding="utf-8")


def _map(nginx: str, source: str, target: str) -> dict[str, str]:
    header = f"map {source} {target} {{"
    assert nginx.count(header) == 1, header
    start = nginx.index(header) + len(header)
    entries: dict[str, str] = {}
    for line in nginx[start:nginx.index("}", start)].splitlines():
        line = line.split("#", 1)[0].strip()
        if not line:
            continue
        assert line.endswith(";"), line
        key, value = line[:-1].split(None, 1)
        assert key.strip('"') not in entries, key
        entries[key.strip('"')] = value.strip().strip('"')
    return entries


def _zones(nginx: str) -> dict[str, tuple[str, str, int]]:
    """zone name -> (key variable, shared memory size, rate per minute)."""
    found = re.findall(r"^limit_req_zone (\$\w+) zone=(\w+):(\d+m) rate=(\d+)r/m;$", nginx, flags=re.MULTILINE)
    assert len(found) == nginx.count("limit_req_zone"), "unparsed limit_req_zone directive"
    return {zone: (key, size, int(rate)) for key, zone, size, rate in found}


def _limits(block: str) -> list[tuple[str, int]]:
    """(zone, burst) of every limit_req in the block, in order; all must be nodelay."""
    found = re.findall(r"^\s*limit_req zone=(\w+) burst=(\d+) nodelay;$", block, flags=re.MULTILINE)
    assert len(found) == len(re.findall(r"^\s*limit_req zone=", block, flags=re.MULTILINE)), "unparsed limit_req"
    return [(zone, int(burst)) for zone, burst in found]


def test_nginx_limits_every_preauth_endpoint_per_client_inside_the_api_location() -> None:
    # B4 + C02.1: complementary per-client limits on the six pre-authentication endpoints. They must live inside
    # `location /api/` (a separate location would not inherit the proxy_set_header overwrite) and answer the API's own
    # 429 envelope. No endpoint loses its limit ("non eliminare le protezioni del reverse proxy").
    nginx = _nginx()
    block = _api_location()
    assert _map(nginx, "$request_method$uri", "$salus_preauth_family") == {"default": "", **PREAUTH_FAMILIES}
    zones, limits = _zones(nginx), dict(_limits(block))
    for family, zone in FAMILY_ZONES.items():
        key = _map(nginx, "$salus_preauth_family", zones[zone][0])
        assert key == {"default": "", family: "$binary_remote_addr"}, (zone, key)
        # 10m (~160k IPv4 states): when the zone is full nginx rejects NEW clients too, so keep it large.
        assert zones[zone][1] == "10m" and zones[zone][2] == 30 and limits[zone] == 20, zone
    aggregate = _map(nginx, "$salus_preauth_family", zones[AGGREGATE_ZONE][0])
    assert aggregate == {"": "", "default": "$binary_remote_addr"}  # every family, and nothing outside them
    assert zones[AGGREGATE_ZONE][1] == "10m" and AGGREGATE_ZONE in limits
    assert set(limits) == {*FAMILY_ZONES.values(), AGGREGATE_ZONE}
    assert "limit_req_status 429;" in block
    # Rejections would otherwise write the raw client IP to the error log (image level: notice); access_log is off.
    assert "limit_req_log_level info;" in block
    assert "error_page 429 = @salus_rate_limited;" in block
    named = nginx[nginx.index("location @salus_rate_limited {"):]
    named = named[:named.index("\n    }")]
    assert '{"code":"RATE_LIMITED","message":"Too many attempts; try again later","details":{}}' in named
    assert "add_header" not in named  # keeps the server-level security headers (no add_header override)
    assert "location = /api/v2/auth/login" not in nginx


def test_nginx_aggregate_limit_leaves_room_for_the_other_families() -> None:
    # C02.1: rejected requests are not charged to the other zones, so a flood can drain the aggregate only up to the
    # flooded families' own rates and bursts. The aggregate must exceed every family AND every pair of families (a
    # third party behind the same NAT flooding login and password recovery must still leave room for the alternative
    # path; security review C021-SR-03), and stay below the sum of all three to remain a real ceiling. Runtime too.
    from itertools import combinations

    zones, limits = _zones(_nginx()), _limits(_api_location())
    order = [zone for zone, _ in limits]
    assert order[-1] == AGGREGATE_ZONE  # evaluated after the family that answers first
    bursts = dict(limits)
    aggregate_rate, aggregate_burst = zones[AGGREGATE_ZONE][2], bursts[AGGREGATE_ZONE]
    for size in (1, 2):
        for group in combinations(FAMILY_ZONES.values(), size):
            assert aggregate_rate > sum(zones[zone][2] for zone in group), group
            assert aggregate_burst > sum(bursts[zone] for zone in group), group
    assert aggregate_rate < sum(zones[zone][2] for zone in FAMILY_ZONES.values())
    assert aggregate_burst < sum(bursts[zone] for zone in FAMILY_ZONES.values())


def test_nginx_rate_limited_requests_are_recorded_without_client_addresses() -> None:
    # Closure decision 3: requests rejected by nginx never reach the backend; one IP-free JSON line per rejection.
    # C02.1: the line names the endpoint family (a bounded label), not the zone that rejected the request.
    nginx = (ROOT / "infrastructure/nginx/default.conf").read_text(encoding="utf-8")
    start = nginx.index("log_format salus_rate_limited escape=json")
    log_format = nginx[start:nginx.index("';", start)]
    for field in ('"blocking_layer":"nginx"', '"family":"$salus_preauth_family"', '"reason":"per_client_rate_exceeded"',
                  "$time_iso8601"):
        assert field in log_format
    assert '"zone":"salus_login"' not in log_format
    for forbidden in ("$uri", "$request", "$args"):
        assert forbidden not in log_format
    for forbidden in ("$remote_addr", "$binary_remote_addr", "$http_x_forwarded_for", "$realip", "$http_cookie", "$request_body"):
        assert forbidden not in log_format
    named = nginx[nginx.index("location @salus_rate_limited {"):]
    named = named[:named.index("\n    }")]
    assert "access_log /var/log/nginx/access.log salus_rate_limited;" in named


def test_nginx_rate_limit_body_matches_the_api_envelope() -> None:
    from app.v2.identity.errors import PUBLIC_MESSAGES
    import json
    nginx = (ROOT / "infrastructure/nginx/default.conf").read_text(encoding="utf-8")
    expected = json.dumps({"code": "RATE_LIMITED", "message": PUBLIC_MESSAGES["RATE_LIMITED"], "details": {}},
                          separators=(",", ":"))
    assert f"return 429 '{expected}';" in nginx


def test_every_proxied_nginx_location_overwrites_client_address_headers() -> None:
    # Review L3-S6: /health and /ready forwarded the client's XFF / X-Real-IP / Forwarded unchanged to the backend.
    import re
    nginx = (ROOT / "infrastructure/nginx/default.conf").read_text(encoding="utf-8")
    locations = re.findall(r"location\s+[^{]*\{[^}]*proxy_pass[^}]*\}", nginx)
    assert len(locations) == 3
    for block in locations:
        assert "proxy_set_header X-Forwarded-For $remote_addr;" in block, block
        assert 'proxy_set_header X-Real-IP "";' in block, block
        assert 'proxy_set_header Forwarded "";' in block, block


def test_nginx_strips_alternative_client_address_headers() -> None:
    block = _api_location()
    assert 'proxy_set_header X-Real-IP "";' in block
    assert 'proxy_set_header Forwarded "";' in block
