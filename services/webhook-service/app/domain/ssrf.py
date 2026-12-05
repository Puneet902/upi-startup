"""SSRF guard for merchant webhook URLs (webhook spec §3). Pure logic; the resolver is injected.

A URL is acceptable when: https only, no userinfo, a real hostname (not an IP literal, not a bare
or all-numeric name), port 443 or 8443, at most 2048 characters, and EVERY address the name resolves
to is globally routable. The same checks run again at every delivery, and the request then goes to
the checked IP (no second lookup).

Local/test exception: exact hostnames in `allow_private_hosts` may use http, any port, and private
addresses. Settings only allows a non-empty list in local/test environments.
"""

import asyncio
import ipaddress
import socket
from dataclasses import dataclass
from typing import Protocol
from urllib.parse import urlsplit

MAX_URL_LENGTH = 2048
ALLOWED_PORTS = frozenset({443, 8443})
IPAddress = ipaddress.IPv4Address | ipaddress.IPv6Address
_NAT64 = ipaddress.ip_network("64:ff9b::/96")
_SIX_TO_FOUR = ipaddress.ip_network("2002::/16")


class SsrfError(ValueError):
    """The URL or its resolution is not acceptable. `reason` is a short stable code."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


@dataclass(frozen=True, slots=True)
class Target:
    host: str  # lowercase ASCII, no trailing dot
    port: int
    tls: bool
    path_query: str  # "/path?x=y", never empty

    @property
    def host_header(self) -> str:
        default = 443 if self.tls else 80
        return self.host if self.port == default else f"{self.host}:{self.port}"


class Resolver(Protocol):
    async def resolve(self, host: str, port: int) -> list[str]:
        """Every address (IPv4 and IPv6 text) the name resolves to."""
        ...


class SystemResolver:
    async def resolve(self, host: str, port: int) -> list[str]:
        loop = asyncio.get_running_loop()
        try:
            infos = await loop.getaddrinfo(host, port, type=socket.SOCK_STREAM)
        except OSError:
            raise SsrfError("dns_failure") from None
        return list(dict.fromkeys(str(info[4][0]) for info in infos))


def _is_ip_literal(host: str) -> bool:
    try:
        ipaddress.ip_address(host.strip("[]"))
    except ValueError:
        return False
    return True


def is_global_address(ip: IPAddress) -> bool:
    """True only for addresses that are routable on the public internet."""
    if isinstance(ip, ipaddress.IPv6Address):
        if ip.ipv4_mapped is not None:
            return is_global_address(ip.ipv4_mapped)
        if ip in _NAT64:
            return is_global_address(ipaddress.IPv4Address(int(ip) & 0xFFFFFFFF))
        if ip in _SIX_TO_FOUR:
            return is_global_address(ipaddress.IPv4Address((int(ip) >> 80) & 0xFFFFFFFF))
        if int(ip) >> 32 == 0 and int(ip) > 1:  # ::a.b.c.d (IPv4-compatible, deprecated)
            return is_global_address(ipaddress.IPv4Address(int(ip) & 0xFFFFFFFF))
    return bool(
        ip.is_global
        and not (
            ip.is_private
            or ip.is_loopback
            or ip.is_link_local
            or ip.is_multicast
            or ip.is_reserved
            or ip.is_unspecified
        )
    )


def _parse_host(raw_host: str) -> str:
    host = raw_host.lower().rstrip(".")
    if not host or not host.isascii():
        try:
            host = host.encode("idna").decode("ascii")
        except UnicodeError:
            raise SsrfError("invalid_host") from None
    if not host or len(host) > 253:  # noqa: PLR2004 - DNS name limit
        raise SsrfError("invalid_host")
    return host


def parse_url(url: str, *, allow_private_hosts: frozenset[str] = frozenset()) -> Target:
    """Syntax rules only (no DNS). Raises SsrfError."""
    if len(url) > MAX_URL_LENGTH:
        raise SsrfError("url_too_long")
    if any(ch.isspace() or ord(ch) < 0x20 or ord(ch) == 0x7F for ch in url):  # noqa: PLR2004
        raise SsrfError("invalid_url")
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError:
        raise SsrfError("invalid_url") from None
    if parts.hostname is None or "@" in parts.netloc:
        raise SsrfError("userinfo_or_missing_host" if "@" in parts.netloc else "invalid_url")
    host = _parse_host(parts.hostname)
    exempt = host in allow_private_hosts
    if parts.scheme != "https" and not (exempt and parts.scheme == "http"):
        raise SsrfError("https_required")
    tls = parts.scheme == "https"
    if not exempt:
        if _is_ip_literal(host):
            raise SsrfError("ip_literal")
        labels = host.split(".")
        if len(labels) < 2 or labels[-1].isdigit():  # noqa: PLR2004 - needs a real TLD
            raise SsrfError("not_a_public_hostname")
    effective = port if port is not None else (443 if tls else 80)
    if not exempt and effective not in ALLOWED_PORTS:
        raise SsrfError("port_not_allowed")
    path = parts.path or "/"
    return Target(host, effective, tls, path + ("?" + parts.query if parts.query else ""))


async def resolve_checked(
    target: Target,
    resolver: Resolver,
    *,
    allow_private_hosts: frozenset[str] = frozenset(),
) -> str:
    """Resolve and return the one IP to connect to. Every resolved address must be global, so a
    name that also points at a private address is refused outright. Raises SsrfError."""
    raw = await resolver.resolve(target.host, target.port)
    addresses: list[IPAddress] = []
    for text in raw:
        try:
            addresses.append(ipaddress.ip_address(text))
        except ValueError:  # scoped IPv6 (fe80::1%eth0) and anything odd: refuse
            raise SsrfError("blocked_address") from None
    if not addresses:
        raise SsrfError("dns_failure")
    if target.host not in allow_private_hosts and not all(is_global_address(a) for a in addresses):
        raise SsrfError("blocked_address")
    return str(addresses[0])


async def check_url(
    url: str, resolver: Resolver, *, allow_private_hosts: frozenset[str] = frozenset()
) -> tuple[Target, str]:
    target = parse_url(url, allow_private_hosts=allow_private_hosts)
    return target, await resolve_checked(target, resolver, allow_private_hosts=allow_private_hosts)
