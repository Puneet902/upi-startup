import ipaddress

import pytest

from app.domain.ssrf import (
    SsrfError,
    SystemResolver,
    check_url,
    is_global_address,
    parse_url,
    resolve_checked,
)
from tests.helpers import PUBLIC_IP, FakeResolver

BLOCKED = [
    "127.0.0.1",
    "127.255.255.254",
    "10.0.0.1",
    "10.255.255.255",
    "172.16.0.1",
    "172.31.255.255",
    "192.168.1.1",
    "100.64.0.1",  # CGNAT
    "100.127.255.255",
    "169.254.169.254",  # cloud metadata
    "169.254.0.1",
    "0.0.0.0",  # noqa: S104
    "0.1.2.3",
    "224.0.0.1",  # multicast
    "239.255.255.250",
    "240.0.0.1",  # reserved
    "255.255.255.255",
    "192.0.2.1",  # TEST-NET-1
    "198.51.100.7",
    "203.0.113.9",
    "198.18.0.1",  # benchmarking
    "::1",
    "::",
    "fc00::1",  # ULA
    "fd12:3456:789a::1",
    "fe80::1",  # link-local
    "ff02::1",  # multicast
    "::ffff:127.0.0.1",  # IPv4-mapped
    "::ffff:10.1.2.3",
    "::ffff:169.254.169.254",
    "::127.0.0.1",  # IPv4-compatible
    "::10.0.0.1",
    "64:ff9b::7f00:1",  # NAT64 of 127.0.0.1
    "64:ff9b::a9fe:a9fe",  # NAT64 of 169.254.169.254
    "64:ff9b::c0a8:101",  # NAT64 of 192.168.1.1
    "2002:7f00:1::1",  # 6to4 of 127.0.0.1
    "2001:db8::1",  # documentation
]
ALLOWED = ["93.184.216.34", "8.8.8.8", "1.1.1.1", "2606:4700:4700::1111", "::ffff:8.8.8.8"]


@pytest.mark.parametrize("address", BLOCKED)
def test_blocked_addresses(address: str) -> None:
    assert not is_global_address(ipaddress.ip_address(address))


@pytest.mark.parametrize("address", ALLOWED)
def test_public_addresses_allowed(address: str) -> None:
    assert is_global_address(ipaddress.ip_address(address))


def reason(url: str, **kw: frozenset[str]) -> str:
    with pytest.raises(SsrfError) as exc:
        parse_url(url, **kw)
    return exc.value.reason


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("http://hooks.example.com/x", "https_required"),
        ("ftp://hooks.example.com/x", "https_required"),
        ("//hooks.example.com/x", "https_required"),
        ("https://user:pw@hooks.example.com/x", "userinfo_or_missing_host"),
        ("https://user@hooks.example.com/x", "userinfo_or_missing_host"),
        ("https://127.0.0.1/x", "ip_literal"),
        ("https://[::1]/x", "ip_literal"),
        ("https://[::ffff:10.0.0.1]/x", "ip_literal"),
        ("https://93.184.216.34/x", "ip_literal"),
        ("https://localhost/x", "not_a_public_hostname"),
        ("https://intranet/x", "not_a_public_hostname"),
        ("https://2130706433/x", "not_a_public_hostname"),
        ("https://foo.123/x", "not_a_public_hostname"),
        ("https://hooks.example.com:80/x", "port_not_allowed"),
        ("https://hooks.example.com:8080/x", "port_not_allowed"),
        ("https://hooks.example.com:22/x", "port_not_allowed"),
        ("https://hooks.example.com:99999/x", "invalid_url"),
        ("https://hooks.example.com:abc/x", "invalid_url"),
        ("https://hooks.example.com/a b", "invalid_url"),
        ("https://hooks.example.com/a\r\nHost: evil", "invalid_url"),
        ("https://hooks.example.com/" + "a" * 2100, "url_too_long"),
        ("https://", "invalid_url"),
        ("", "invalid_url"),
    ],
)
def test_url_syntax_rejections(url: str, expected: str) -> None:
    assert reason(url) == expected


def test_url_syntax_accepts_and_normalises() -> None:
    t = parse_url("https://Hooks.Example.COM./a/b?x=1&y=2")
    assert (t.host, t.port, t.tls, t.path_query) == ("hooks.example.com", 443, True, "/a/b?x=1&y=2")
    assert t.host_header == "hooks.example.com"
    t = parse_url("https://hooks.example.com:8443")
    assert (t.port, t.path_query, t.host_header) == (8443, "/", "hooks.example.com:8443")
    assert parse_url("https://bücher.example/x").host == "xn--bcher-kva.example"


def test_idna_failure_is_rejected() -> None:
    assert reason("https://" + "é" * 70 + ".example/x") == "invalid_host"


def test_private_host_exception_is_exact_and_local() -> None:
    allow = frozenset({"merchant-app"})
    t = parse_url("http://merchant-app:9000/hook", allow_private_hosts=allow)
    assert (t.tls, t.port, t.host_header) == (False, 9000, "merchant-app:9000")
    assert parse_url("https://merchant-app/hook", allow_private_hosts=allow).tls
    # only that exact name: neighbours stay blocked
    assert reason("http://other-app:9000/hook", allow_private_hosts=allow) == "https_required"
    assert reason("https://other-app/hook", allow_private_hosts=allow) == "not_a_public_hostname"
    assert (
        reason("http://merchant-app.example.com/x", allow_private_hosts=allow) == "https_required"
    )


async def test_resolution_must_be_entirely_public() -> None:
    r = FakeResolver()
    target = parse_url("https://hooks.example.com/x")
    assert await resolve_checked(target, r) == PUBLIC_IP
    r.set("hooks.example.com", ["93.184.216.34", "10.0.0.5"])  # mixed public + private
    with pytest.raises(SsrfError) as exc:
        await resolve_checked(target, r)
    assert exc.value.reason == "blocked_address"
    r.set("hooks.example.com", ["10.0.0.5", "93.184.216.34"])
    with pytest.raises(SsrfError):
        await resolve_checked(target, r)
    r.set("hooks.example.com", ["fe80::1%eth0"])
    with pytest.raises(SsrfError):
        await resolve_checked(target, r)
    r.table["hooks.example.com"] = []
    with pytest.raises(SsrfError) as exc2:
        await resolve_checked(target, r)
    assert exc2.value.reason == "dns_failure"


async def test_resolver_returning_nothing_is_dns_failure() -> None:
    class Empty:
        async def resolve(self, host: str, port: int) -> list[str]:
            return []

    with pytest.raises(SsrfError, match="dns_failure"):
        await resolve_checked(parse_url("https://hooks.example.com/x"), Empty())


@pytest.mark.parametrize("address", BLOCKED)
async def test_check_url_blocks_every_range(address: str) -> None:
    r = FakeResolver()
    r.set("hooks.example.com", [address])
    with pytest.raises(SsrfError) as exc:
        await check_url("https://hooks.example.com/x", r)
    assert exc.value.reason == "blocked_address"


async def test_check_url_returns_the_ip_to_pin() -> None:
    r = FakeResolver()
    r.set("hooks.example.com", ["2606:4700:4700::1111"])
    target, ip = await check_url("https://hooks.example.com/x", r)
    assert (target.host, ip) == ("hooks.example.com", "2606:4700:4700::1111")


async def test_private_host_exception_skips_the_address_check() -> None:
    r = FakeResolver()
    r.set("merchant-app", ["127.0.0.1"])
    allow = frozenset({"merchant-app"})
    _, ip = await check_url("http://merchant-app:9000/h", r, allow_private_hosts=allow)
    assert ip == "127.0.0.1"
    with pytest.raises(SsrfError):  # same name without the exception
        await check_url("https://merchant-app/h", r)


async def test_system_resolver_resolves_localhost_which_is_then_blocked() -> None:
    addresses = await SystemResolver().resolve("localhost", 443)
    assert addresses
    assert not any(is_global_address(ipaddress.ip_address(a)) for a in addresses)
