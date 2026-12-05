"""The outbound request shape and failure mapping, with a mock transport (never real network)."""

import asyncio

import httpx
import pytest

from app.adapters.http import MAX_BODY_READ, Sender
from tests.helpers import PUBLIC_IP, FakeMerchantServers, FakeResolver

URL = "https://hooks.merchant.example/path/x?a=1"


def make(
    servers: FakeMerchantServers,
    resolver: FakeResolver | None = None,
    allow: frozenset[str] = frozenset(),
) -> tuple[Sender, FakeResolver]:
    r = resolver or FakeResolver()
    return Sender(r, allow_private_hosts=allow, transport=httpx.MockTransport(servers.handle)), r


async def test_request_goes_to_the_checked_ip_with_real_host_and_sni() -> None:
    servers = FakeMerchantServers()
    sender, resolver = make(servers)
    result = await sender.send(URL, b'{"a":1}', {"X-Test": "1"})
    assert result.ok
    assert result.status_code == 200
    (call,) = servers.calls
    assert call.connect_host == PUBLIC_IP  # pinned: the IP, not the name
    assert call.url == f"https://{PUBLIC_IP}/path/x?a=1"  # httpx drops the default port
    assert call.host == "hooks.merchant.example"  # real Host header
    assert call.sni == "hooks.merchant.example"  # real TLS SNI
    assert call.body == b'{"a":1}'
    assert call.headers["x-test"] == "1"
    assert call.headers["user-agent"].startswith("DirectUPI-Webhooks")
    assert resolver.lookups == ["hooks.merchant.example"]  # exactly one DNS lookup


async def test_non_default_port_and_ipv6_pin() -> None:
    servers = FakeMerchantServers()
    sender, resolver = make(servers)
    resolver.set("hooks.merchant.example", ["2606:4700:4700::1111"])
    await sender.send("https://hooks.merchant.example:8443/", b"{}", {})
    (call,) = servers.calls
    assert call.host == "hooks.merchant.example:8443"
    assert call.connect_host == "2606:4700:4700::1111"
    assert call.url.startswith("https://[2606:4700:4700::1111]:8443/")


async def test_private_host_exception_uses_http_without_sni() -> None:
    servers = FakeMerchantServers()
    sender, resolver = make(servers, allow=frozenset({"merchant-app"}))
    resolver.set("merchant-app", ["127.0.0.1"])
    result = await sender.send("http://merchant-app:9000/hook", b"{}", {})
    assert result.ok
    (call,) = servers.calls
    assert (call.url, call.host, call.sni) == (
        "http://127.0.0.1:9000/hook",
        "merchant-app:9000",
        None,
    )


@pytest.mark.parametrize("status", [301, 302, 307, 308])
async def test_redirects_are_failures_and_never_followed(status: int) -> None:
    servers = FakeMerchantServers()

    async def redirect(request: httpx.Request) -> httpx.Response:
        return httpx.Response(status, headers={"Location": "https://169.254.169.254/latest"})

    servers.behaviors["hooks.merchant.example"] = redirect
    sender, _ = make(servers)
    result = await sender.send(URL, b"{}", {})
    assert not result.ok
    assert (result.status_code, result.error) == (status, "redirect_not_followed")
    assert len(servers.calls) == 1  # the Location was not requested


@pytest.mark.parametrize(
    ("status", "ok"),
    [(200, True), (204, True), (299, True), (199, False), (400, False), (500, False)],
)
async def test_success_is_exactly_2xx(status: int, ok: bool) -> None:
    servers = FakeMerchantServers()
    servers.status["hooks.merchant.example"] = status
    sender, _ = make(servers)
    result = await sender.send(URL, b"{}", {})
    assert result.ok is ok
    assert result.status_code == status
    assert result.error is None if ok else result.error == f"http_{status}"


async def test_response_body_is_capped_and_never_in_the_result() -> None:
    servers = FakeMerchantServers()
    served = 0

    class Endless(httpx.AsyncByteStream):
        async def __aiter__(self):  # type: ignore[no-untyped-def]
            nonlocal served
            while True:
                served += 16 * 1024
                yield b"SECRET-RESPONSE-BODY" * 800
                await asyncio.sleep(0)

    async def big(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, stream=Endless())

    servers.behaviors["hooks.merchant.example"] = big
    sender, _ = make(servers)
    result = await sender.send(URL, b"{}", {})
    assert (result.status_code, result.error) == (500, "http_500")
    assert served <= 2 * MAX_BODY_READ  # stopped reading at ~64 KB
    assert "SECRET" not in repr(result)


@pytest.mark.parametrize(
    ("exc", "expected"),
    [
        (httpx.ConnectTimeout("x"), "timeout"),
        (httpx.ReadTimeout("x"), "timeout"),
        (httpx.ConnectError("secret detail 10.0.0.1"), "connect_error"),
        (httpx.RemoteProtocolError("boom"), "http_error:RemoteProtocolError"),
    ],
)
async def test_transport_errors_map_to_short_codes(exc: Exception, expected: str) -> None:
    servers = FakeMerchantServers()

    async def boom(request: httpx.Request) -> httpx.Response:
        raise exc

    servers.behaviors["hooks.merchant.example"] = boom
    sender, _ = make(servers)
    result = await sender.send(URL, b"{}", {})
    assert (result.status_code, result.error) == (None, expected)
    assert not result.ok


async def test_overall_timeout_is_enforced(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("app.adapters.http.TIMEOUT_SECONDS", 0.05)
    servers = FakeMerchantServers()

    async def hang(request: httpx.Request) -> httpx.Response:
        await asyncio.sleep(5)
        return httpx.Response(200)

    servers.behaviors["hooks.merchant.example"] = hang
    sender, _ = make(servers)
    result = await sender.send(URL, b"{}", {})
    assert result.error == "timeout"


@pytest.mark.parametrize(
    ("url", "addresses", "reason"),
    [
        ("http://hooks.merchant.example/x", None, "https_required"),
        ("https://127.0.0.1/x", None, "ip_literal"),
        ("https://hooks.merchant.example:8080/x", None, "port_not_allowed"),
        ("https://hooks.merchant.example/x", ["10.0.0.9"], "blocked_address"),
        (
            "https://hooks.merchant.example/x",
            ["93.184.216.34", "169.254.169.254"],
            "blocked_address",
        ),
    ],
)
async def test_blocked_targets_are_never_contacted(
    url: str, addresses: list[str] | None, reason: str
) -> None:
    servers = FakeMerchantServers()
    sender, resolver = make(servers)
    if addresses is not None:
        resolver.set("hooks.merchant.example", addresses)
    result = await sender.send(url, b"{}", {})
    assert (result.status_code, result.error) == (None, f"ssrf_blocked:{reason}")
    assert servers.calls == []


async def test_dns_rebinding_is_caught_on_the_second_check() -> None:
    servers = FakeMerchantServers()
    sender, resolver = make(servers)
    await sender.validate(URL)  # accepted when the endpoint was created
    resolver.set("hooks.merchant.example", ["169.254.169.254"])  # now rebinds to metadata
    result = await sender.send(URL, b"{}", {})
    assert result.error == "ssrf_blocked:blocked_address"
    assert servers.calls == []
