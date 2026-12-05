"""Public (token) routes: no credentials, per-IP limits, CORS allowlist, M2 routing table."""

from typing import Any

import httpx
import pytest
from pydantic import ValidationError

from app.routing import load, match, parse
from tests.helpers import MER, TEST_SK, Stubs, auth, client, make_app, make_settings

ORIGIN = "https://checkout.directupi.in"


@pytest.fixture
def stubs() -> Stubs:
    s = Stubs()
    s.add_key(TEST_SK)
    return s


def _code(r: httpx.Response) -> str:
    return str(r.json()["error"]["code"])


class TestPublicForwarding:
    async def test_no_credentials_forwarded(self, stubs: Stubs) -> None:
        async with client(make_app(stubs)) as c:
            r = await c.get(
                "/v1/pub/tok_abc",
                headers=auth(**{"x-merchant-id": MER, "x-livemode": "true"}),
            )
        assert r.status_code == 200
        assert r.json()["path"] == "/pub/tok_abc"
        sent = stubs.upstream_requests[0].headers
        for name in ("authorization", "x-merchant-id", "x-livemode", "idempotency-key"):
            assert name not in sent
        assert "x-request-id" in sent
        assert stubs.introspections == 0  # the key was never even looked at
        assert r.headers["x-ratelimit-limit"] == "3"

    async def test_post_without_idempotency_key(self, stubs: Stubs) -> None:
        async with client(make_app(stubs)) as c:
            r = await c.post("/v1/pub/tok_abc", json={"utr": "123456789012"})
            again = await c.post(
                "/v1/pub/tok_abc", json={"utr": "123456789012"}, headers={"idempotency-key": "k"}
            )
        assert r.status_code == again.status_code == 200
        assert "idempotent-replayed" not in again.headers
        assert len(stubs.upstream_requests) == 2
        assert "idempotency-key" not in stubs.upstream_requests[1].headers

    async def test_unknown_field(self, stubs: Stubs) -> None:
        async with client(make_app(stubs)) as c:
            r = await c.post("/v1/pub/tok_abc", json={"utr": "1", "amount_paise": 1})
        assert (r.status_code, _code(r)) == (400, "unknown_field")
        assert stubs.upstream_requests == []

    async def test_per_ip_limit(self, stubs: Stubs) -> None:
        app = make_app(stubs)
        async with client(app, "198.51.100.1") as c:
            codes = [(await c.get("/v1/pub/t")).status_code for _ in range(4)]
            last = await c.get("/v1/pub/t")
        assert codes == [200, 200, 200, 429]
        assert last.headers["retry-after"]
        async with client(app, "198.51.100.2") as other:
            assert (await other.get("/v1/pub/t")).status_code == 200

    async def test_forwarded_for_only_with_trusted_hops(self, stubs: Stubs) -> None:
        async def burst(**cfg: Any) -> list[int]:
            async with client(make_app(stubs, **cfg)) as c:
                return [
                    (
                        await c.get("/v1/pub/t", headers={"x-forwarded-for": f"203.0.113.{i}"})
                    ).status_code
                    for i in range(4)
                ]

        assert (await burst())[-1] == 429  # spoofed header ignored: same peer
        assert set(await burst(trusted_proxy_hops=1)) == {200}  # each XFF value is its own client


class TestCors:
    async def test_allowed_origin_echoed(self, stubs: Stubs) -> None:
        async with client(make_app(stubs, checkout_origins=[ORIGIN])) as c:
            ok = await c.get("/v1/pub/t", headers={"origin": ORIGIN})
            bad = await c.get("/v1/pub/t", headers={"origin": "https://evil.example"})
        assert ok.headers["access-control-allow-origin"] == ORIGIN
        assert ok.headers["vary"] == "Origin"
        assert "access-control-allow-credentials" not in ok.headers
        assert "access-control-allow-origin" not in bad.headers

    async def test_errors_carry_cors(self, stubs: Stubs) -> None:
        async with client(make_app(stubs, checkout_origins=[ORIGIN])) as c:
            r = await c.post("/v1/pub/t", json={"x": 1}, headers={"origin": ORIGIN})
        assert r.status_code == 400
        assert r.headers["access-control-allow-origin"] == ORIGIN

    async def test_preflight(self, stubs: Stubs) -> None:
        async with client(make_app(stubs, checkout_origins=[ORIGIN])) as c:
            ok = await c.options("/v1/pub/t", headers={"origin": ORIGIN})
            bad = await c.options("/v1/pub/t", headers={"origin": "https://evil.example"})
            none = await c.options("/v1/pub/t")
            secret = await c.options("/v1/echo/x", headers={"origin": ORIGIN})
        assert ok.status_code == 204
        assert ok.headers["access-control-allow-origin"] == ORIGIN
        assert ok.headers["access-control-allow-methods"] == "GET, POST"
        assert ok.headers["access-control-allow-headers"] == "content-type"
        assert ok.headers["access-control-max-age"] == "600"
        for r in (bad, none):
            assert r.status_code == 204
            assert not [h for h in r.headers if h.startswith("access-control")]
        assert secret.status_code == 404
        assert stubs.upstream_requests == []

    async def test_secret_route_never_gets_cors(self, stubs: Stubs) -> None:
        async with client(make_app(stubs, checkout_origins=[ORIGIN])) as c:
            r = await c.get("/v1/status", headers=auth(origin=ORIGIN))  # sk + Origin: refused
            r2 = await c.get("/v1/echo/x", headers={"origin": ORIGIN})
        for resp in (r, r2):
            assert resp.status_code in (401, 403)
            assert "access-control-allow-origin" not in resp.headers


def test_routing_rules() -> None:
    base = {
        "method": "GET",
        "path": "/v1/p/{token}",
        "upstream": "a",
        "upstream_path": "/p/{token}",
        "auth": "public",
    }
    assert parse({"routes": [base]}, {"a"})[0].auth == "public"
    with pytest.raises(ValueError, match="scopes"):
        parse({"routes": [{**base, "scopes": ["orders:read"]}]}, {"a"})
    with pytest.raises(ValueError, match="token"):
        parse({"routes": [{**base, "path": "/v1/p/{id}", "upstream_path": "/p/{id}"}]}, {"a"})


@pytest.mark.parametrize("origin", ["http://evil.com", "*", "https://*.x.in", "https://x.in/p"])
def test_settings_reject_bad_origins(origin: str) -> None:
    with pytest.raises(ValidationError, match="checkout_origins"):
        make_settings(checkout_origins=[origin])


def test_settings_accept_origins() -> None:
    cfg = make_settings(checkout_origins=[ORIGIN, "http://localhost:3000", "http://a.localhost:1"])
    assert len(cfg.checkout_origins) == 3
    with pytest.raises(ValidationError, match="checkout_origins"):
        make_settings(environment="prod", checkout_origins=["http://localhost:3000"])


UPSTREAMS = {
    "identity-service",
    "order-service",
    "verification-service",
    "matching-service",
    "webhook-service",
}

M3 = [
    ("POST", "/v1/webhook-endpoints", "/webhook-endpoints"),
    ("GET", "/v1/webhook-endpoints", "/webhook-endpoints"),
    ("GET", "/v1/webhook-endpoints/we_1", "/webhook-endpoints/we_1"),
    ("PATCH", "/v1/webhook-endpoints/we_1", "/webhook-endpoints/we_1"),
    ("DELETE", "/v1/webhook-endpoints/we_1", "/webhook-endpoints/we_1"),
    ("POST", "/v1/webhook-endpoints/we_1/roll-secret", "/webhook-endpoints/we_1/roll-secret"),
    ("POST", "/v1/webhook-endpoints/we_1/test", "/webhook-endpoints/we_1/test"),
    ("GET", "/v1/deliveries", "/deliveries"),
    ("POST", "/v1/deliveries/whd_1/replay", "/deliveries/whd_1/replay"),
    ("GET", "/v1/events", "/events"),
    ("GET", "/v1/events/evt_1", "/events/evt_1"),
]


@pytest.mark.parametrize(("method", "path", "upath"), M3)
def test_m3_webhook_routes_match(method: str, path: str, upath: str) -> None:
    found = match(load(UPSTREAMS), method, path)
    assert found is not None
    route, params = found
    assert route.upstream == "webhook-service"
    assert route.upstream_url_path(params) == upath
    assert route.auth == "secret"
    assert route.scopes == (
        ("events:read",)
        if "/events" in path
        else ("webhooks:read",)
        if method == "GET"
        else ("webhooks:write",)
    )


M2 = [
    ("POST", "/v1/orders", "order-service", "/orders"),
    ("GET", "/v1/orders", "order-service", "/orders"),
    ("GET", "/v1/orders/ord_1", "order-service", "/orders/ord_1"),
    ("POST", "/v1/orders/ord_1/cancel", "order-service", "/orders/ord_1/cancel"),
    ("GET", "/v1/orders/ord_1/status", "order-service", "/orders/ord_1/status"),
    ("GET", "/v1/attention-cases", "matching-service", "/attention-cases"),
    ("POST", "/v1/test/simulations", "verification-service", "/simulations"),
    ("GET", "/v1/checkout/tok_1", "order-service", "/checkout/tok_1"),
    ("POST", "/v1/checkout/tok_1/simulate", "order-service", "/checkout/tok_1/simulate"),
    ("POST", "/v1/checkout/tok_1/utr-claims", "order-service", "/checkout/tok_1/utr-claims"),
]


@pytest.mark.parametrize(("method", "path", "upstream", "upath"), M2)
def test_real_routes_match(method: str, path: str, upstream: str, upath: str) -> None:
    routes = load(UPSTREAMS)
    found = match(routes, method, path)
    assert found is not None
    route, params = found
    assert route.upstream == upstream
    assert route.upstream_url_path(params) == upath
    assert (route.auth == "public") == path.startswith("/v1/checkout/")


def test_status_not_confused_with_order() -> None:
    routes = load(UPSTREAMS)
    found = match(routes, "GET", "/v1/orders/ord_1/status")
    assert found is not None and found[0].path == "/v1/orders/{id}/status"
    assert match(routes, "GET", "/v1/orders/ord_1/other") is None


async def test_orders_list_query_forwarded(stubs: Stubs) -> None:
    import json as _json

    from app.routing import parse as _parse
    from tests.helpers import ROUTES

    echo: dict[str, Any] = dict(ROUTES["routes"][1])  # type: ignore[call-overload]
    app = make_app(stubs)
    app.state.gateway.routes = _parse(
        {"routes": [{**echo, "path": "/v1/orders", "upstream_path": "/orders"}]},
        set(app.state.gateway.upstreams),
    )
    q = "limit=5&starting_after=ord_1&status=paid&reference=r&created[gte]=1&created[lte]=2"
    async with client(app) as c:
        r = await c.get(f"/v1/orders?{q}", headers=auth())
    assert r.status_code == 200
    sent = stubs.upstream_requests[0].url.params
    assert sent["created[gte]"] == "1" and sent["created[lte]"] == "2" and sent["limit"] == "5"
    assert _json.dumps(sorted(sent.keys())).count("created[") == 2
