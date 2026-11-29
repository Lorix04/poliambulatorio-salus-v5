"""Trusted reverse-proxy set, including proxies identified by service name (`dns:<name>` in TRUSTED_PROXIES).

Docker assigns the nginx container address dynamically and changes it when the container is recreated. Names are
resolved with a short TTL (as nginx itself does for `web`), each answer is trusted as a single host (/32 or /128),
and a failed resolution trusts nothing for that name (fail closed) until the next attempt.
"""

from __future__ import annotations

import asyncio
import ipaddress
import socket
import time
from collections.abc import Awaitable, Callable, Iterable, Sequence

Network = ipaddress.IPv4Network | ipaddress.IPv6Network
Lookup = Callable[[str], Awaitable[Iterable[str]]]

DEFAULT_TTL_SECONDS = 10.0
NEGATIVE_TTL_SECONDS = 1.0  # a failed lookup is retried soon (e.g. web started before nginx)
MAX_ANSWERS_PER_NAME = 8
LOOKUP_TIMEOUT_SECONDS = 2.0


async def system_lookup(host: str) -> list[str]:
    loop = asyncio.get_running_loop()
    infos = await loop.getaddrinfo(host, None, type=socket.SOCK_STREAM)
    return [str(info[4][0]) for info in infos]


def _host_network(answer: str) -> Network | None:
    try:
        address = ipaddress.ip_address(answer)
    except ValueError:
        return None  # includes zone-scoped IPv6 answers on older interpreters
    if isinstance(address, ipaddress.IPv6Address):
        if address.scope_id is not None:
            return None
        if address.ipv4_mapped is not None:
            address = address.ipv4_mapped
    if address.is_unspecified or address.is_multicast:
        return None  # never a proxy peer
    return ipaddress.ip_network(address)


class TrustedProxyResolver:
    def __init__(
        self,
        static_networks: Sequence[Network],
        hostnames: Sequence[str],
        *,
        lookup: Lookup | None = None,
        ttl_seconds: float = DEFAULT_TTL_SECONDS,
        monotonic: Callable[[], float] = time.monotonic,
        on_failure: Callable[[], None] | None = None,
    ) -> None:
        self._static = tuple(static_networks)
        self._hostnames = tuple(hostnames)
        self._lookup = lookup or system_lookup
        self._ttl = ttl_seconds
        self._monotonic = monotonic
        self._on_failure = on_failure
        self._current: tuple[Network, ...] = self._static
        self._expires_at = float("-inf")
        self._lock = asyncio.Lock() if self._hostnames else None
        self._failure_reported = False

    async def networks(self) -> tuple[Network, ...]:
        if not self._hostnames:
            return self._static
        if self._monotonic() < self._expires_at:
            return self._current
        async with self._lock:  # one refresh at a time; concurrent requests reuse its result
            if self._monotonic() < self._expires_at:
                return self._current
            resolved: list[Network] = []
            failed = False
            for host in self._hostnames:
                try:
                    answers = await asyncio.wait_for(self._lookup(host), timeout=LOOKUP_TIMEOUT_SECONDS)
                except Exception:  # any lookup failure trusts nothing for this name (fail closed)
                    failed = True
                    continue
                accepted = 0
                for answer in answers:
                    network = _host_network(str(answer))
                    if network is not None and network not in resolved:
                        resolved.append(network)
                        accepted += 1
                        if accepted >= MAX_ANSWERS_PER_NAME:
                            break
            self._current = self._static + tuple(n for n in resolved if n not in self._static)
            self._expires_at = self._monotonic() + (min(self._ttl, NEGATIVE_TTL_SECONDS) if failed else self._ttl)
            if failed and not self._failure_reported and self._on_failure is not None:
                self._failure_reported = True
                self._on_failure()
            if not failed:
                self._failure_reported = False
            return self._current
