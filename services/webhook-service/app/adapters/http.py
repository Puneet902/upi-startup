"""Outbound delivery. The only code in the service that opens a connection to a merchant.

For every send: parse the URL, resolve the name, check every address (domain/ssrf), then connect
to the CHECKED IP (no second lookup) with the real Host header and TLS SNI, verifying the
certificate against the real hostname. Redirects are never followed (3xx is a failure), the
response body is read up to 64 KB and discarded, and nothing about the response or the URL ends up
in the returned error.
"""

import asyncio
import logging
from dataclasses import dataclass

import httpx

from app.domain.ssrf import Resolver, SsrfError, Target, parse_url, resolve_checked

log = logging.getLogger(__name__)
TIMEOUT_SECONDS = 10.0
MAX_BODY_READ = 64 * 1024
USER_AGENT = "DirectUPI-Webhooks/1.0"
SUCCESS = range(200, 300)
REDIRECT = range(300, 400)


@dataclass(frozen=True, slots=True)
class SendResult:
    status_code: int | None
    error: str | None  # short code only: never a URL, query, header or response body

    @property
    def ok(self) -> bool:
        return self.error is None and self.status_code in SUCCESS


def production_transport() -> httpx.AsyncBaseTransport:
    # No keep-alive: a pooled connection is keyed by IP, and two merchants sharing an IP must never
    # share a TLS session that was verified for the other one's hostname.
    return httpx.AsyncHTTPTransport(limits=httpx.Limits(max_keepalive_connections=0))


class Sender:
    def __init__(
        self,
        resolver: Resolver,
        *,
        allow_private_hosts: frozenset[str] = frozenset(),
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.resolver = resolver
        self.allow_private_hosts = allow_private_hosts
        self._client = httpx.AsyncClient(
            transport=transport or production_transport(),
            follow_redirects=False,
            trust_env=False,  # never pick up proxy settings from the environment
            timeout=httpx.Timeout(TIMEOUT_SECONDS),
        )

    async def aclose(self) -> None:
        await self._client.aclose()

    async def validate(self, url: str) -> tuple[Target, str]:
        target = parse_url(url, allow_private_hosts=self.allow_private_hosts)
        ip = await resolve_checked(
            target, self.resolver, allow_private_hosts=self.allow_private_hosts
        )
        return target, ip

    async def send(self, url: str, body: bytes, headers: dict[str, str]) -> SendResult:
        try:
            target, ip = await self.validate(url)
        except SsrfError as exc:
            return SendResult(None, f"ssrf_blocked:{exc.reason}")
        netloc = f"[{ip}]" if ":" in ip else ip
        pinned = f"{'https' if target.tls else 'http'}://{netloc}:{target.port}{target.path_query}"
        request_headers = {"Host": target.host_header, "User-Agent": USER_AGENT, **headers}
        extensions = {"sni_hostname": target.host} if target.tls else {}
        try:
            code = await self._post(pinned, body, request_headers, extensions)
        except (TimeoutError, httpx.TimeoutException):
            return SendResult(None, "timeout")
        except httpx.ConnectError:
            return SendResult(None, "connect_error")
        except httpx.HTTPError as exc:
            return SendResult(None, f"http_error:{type(exc).__name__}")
        return SendResult(code, _status_error(code))

    async def _post(
        self, url: str, body: bytes, headers: dict[str, str], extensions: dict[str, str]
    ) -> int:
        async with asyncio.timeout(TIMEOUT_SECONDS):
            async with self._client.stream(
                "POST", url, content=body, headers=headers, extensions=extensions
            ) as response:
                read = 0
                async for chunk in response.aiter_bytes():
                    read += len(chunk)
                    if read >= MAX_BODY_READ:
                        break  # the rest is discarded when the stream closes
                return response.status_code


def _status_error(code: int) -> str | None:
    if code in SUCCESS:
        return None
    return "redirect_not_followed" if code in REDIRECT else f"http_{code}"
