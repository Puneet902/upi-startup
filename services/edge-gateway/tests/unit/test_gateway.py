"""edge-gateway spec §4: auth matrix, header stripping, body limits, rate limits, idempotency,
failures."""

import json
from typing import Any

import httpx
import pytest
from fakeredis import FakeAsyncRedis

from app.workers.revocations import handle
from directupi_common.clock import FakeClock
from directupi_common.events import new_event
from directupi_common.ids import RandomIdGenerator
from tests.helpers import (
    KEY_ID,
    MER,
    T0,
    TEST_PK,
    TEST_SK,
    BrokenRedis,
    Stubs,
    auth,
    client,
    make_app,
)

UPSTREAM_NAMES = {
    "identity-service",
    "order-service",
    "verification-service",
    "matching-service",
    "webhook-service",
}


@pytest.fixture
def stubs() -> Stubs:
    s = Stubs()
    s.add_key(TEST_SK)
    s.add_key(TEST_PK)
    return s


def _code(r: httpx.Response) -> str:
    return str(r.json()["error"]["code"])


class TestAuthMatrix:
    async def test_valid_secret_key(self, stubs: Stubs) -> None:
        async with client(make_app(stubs)) as c:
            r = await c.get("/v1/echo/ord_1", headers=auth())
        assert r.status_code == 200
        assert r.json()["path"] == "/echo/ord_1"

    @pytest.mark.parametrize(
        ("headers", "status", "code"),
        [
            ({}, 401, "missing_api_key"),
            ({"authorization": "Basic abc"}, 401, "missing_api_key"),
            ({"authorization": "Bearer nonsense"}, 401, "invalid_api_key"),
            (
                {"authorization": f"Bearer {TEST_SK[:-1]}B"},
                401,
                "invalid_api_key",
            ),  # unknown to identity
            ({"authorization": f"Bearer {TEST_PK}"}, 403, "publishable_key_not_allowed"),
            (
                {**auth(), "origin": "https://shop.example"},
                403,
                "secret_key_not_allowed_in_browser",
            ),
        ],
    )
    async def test_refusals(
        self, stubs: Stubs, headers: dict[str, str], status: int, code: str
    ) -> None:
        async with client(make_app(stubs)) as c:
            r = await c.get("/v1/echo/ord_1", headers=headers)
        assert (r.status_code, _code(r)) == (status, code)
        assert stubs.upstream_requests == []

    async def test_publishable_key_where_allowed(self, stubs: Stubs) -> None:
        async with client(make_app(stubs)) as c:
            ok = await c.get("/v1/status", headers=auth(TEST_PK, origin="https://shop.example"))
        assert ok.status_code == 200  # publishable keys are meant for browsers

    async def test_revoked_and_suspended(self, stubs: Stubs) -> None:
        revoked = TEST_SK.replace("T1_", "T3_")
        suspended = TEST_SK.replace("T1_", "T4_")
        stubs.keys[revoked] = {"active": False, "reason": "revoked"}
        stubs.keys[suspended] = {"active": False, "reason": "merchant_suspended"}
        async with client(make_app(stubs)) as c:
            assert _code(await c.get("/v1/echo/x", headers=auth(revoked))) == "api_key_revoked"
            assert _code(await c.get("/v1/echo/x", headers=auth(suspended))) == "merchant_suspended"

    async def test_missing_scope(self, stubs: Stubs) -> None:
        narrow = TEST_SK.replace("T1_", "T5_")
        stubs.add_key(narrow, scopes=["orders:read"])
        async with client(make_app(stubs)) as c:
            r = await c.post(
                "/v1/echo",
                json={"amount_paise": 1},
                headers=auth(narrow, **{"idempotency-key": "k"}),
            )
        assert (r.status_code, _code(r)) == (403, "insufficient_scope")

    async def test_ip_allowlist(self, stubs: Stubs) -> None:
        stubs.add_key(TEST_SK, ip_allowlist=["203.0.113.0/24"])
        app = make_app(stubs)
        async with (
            client(app, ip="203.0.113.9") as inside,
            client(app, ip="198.51.100.1") as outside,
        ):
            assert (await inside.get("/v1/echo/x", headers=auth())).status_code == 200
            r = await outside.get("/v1/echo/x", headers=auth())
        assert _code(r) == "ip_not_allowed"

    async def test_forwarded_for_with_trusted_proxy(self, stubs: Stubs) -> None:
        stubs.add_key(TEST_SK, ip_allowlist=["203.0.113.9/32"])
        app = make_app(stubs, trusted_proxy_hops=1)
        async with client(app, ip="10.0.0.5") as c:
            spoofed = {
                "x-forwarded-for": "203.0.113.9, 198.51.100.66"
            }  # attacker prepends; ALB appends real
            assert (
                _code(await c.get("/v1/echo/x", headers={**auth(), **spoofed})) == "ip_not_allowed"
            )
            real = {"x-forwarded-for": "198.51.100.66, 203.0.113.9"}
            assert (await c.get("/v1/echo/x", headers={**auth(), **real})).status_code == 200


class TestForwarding:
    async def test_headers_are_allowlisted_and_set_from_the_key(self, stubs: Stubs) -> None:
        hostile = {
            "x-merchant-id": "mer_01JDQ8Z3V2X4M5N6P7Q8R9S0T9",
            "x-livemode": "true",
            "x-internal-role": "admin",
            "x-service-token": "guess",
            "cookie": "session=1",
            "x-request-id": "req_01JDQ8Z3V2X4M5N6P7Q8R9S0T1",
            "directupi-version": "2026-12-01",
        }
        async with client(make_app(stubs)) as c:
            r = await c.get("/v1/echo/x", headers={**auth(), **hostile})
        sent = stubs.upstream_requests[0].headers
        assert sent["x-merchant-id"] == MER and sent["x-livemode"] == "false"
        assert sent["authorization"] == "Bearer internal-jwt-for-sk"  # never the API key
        assert sent["x-request-id"] == "req_01JDQ8Z3V2X4M5N6P7Q8R9S0T1"
        assert sent["directupi-version"] == "2026-12-01"
        for name in ("x-internal-role", "x-service-token", "cookie"):
            assert name not in sent
        assert "x-internal-debug" not in r.headers and "set-cookie" not in r.headers
        assert r.headers["x-ratelimit-limit"] == "25"

    async def test_unknown_routes_and_methods(self, stubs: Stubs) -> None:
        async with client(make_app(stubs)) as c:
            for method, path in (
                ("GET", "/v1/nope"),
                ("DELETE", "/v1/echo/x"),
                ("GET", "/v1/echo/a/b"),
                ("GET", "/internal/whoami"),
            ):
                r = await c.request(method, path, headers=auth())
                assert r.status_code == 404, (method, path)
        assert stubs.upstream_requests == []

    async def test_bad_version_header(self, stubs: Stubs) -> None:
        async with client(make_app(stubs)) as c:
            r = await c.get("/v1/echo/x", headers=auth(**{"directupi-version": "v2"}))
        assert _code(r) == "invalid_parameter"

    @pytest.mark.parametrize(
        ("mode", "status", "code"),
        [("slow", 504, "upstream_timeout"), ("down", 503, "service_unavailable")],
    )
    async def test_upstream_failures(self, stubs: Stubs, mode: str, status: int, code: str) -> None:
        stubs.upstream_mode = mode
        async with client(make_app(stubs)) as c:
            r = await c.get("/v1/echo/x", headers=auth())
        assert (r.status_code, _code(r)) == (status, code)


class TestBodies:
    @pytest.mark.parametrize(
        ("content", "ctype", "status", "code"),
        [
            (b'{"amount_paise": 1}', "text/plain", 400, "invalid_parameter"),
            (b"\xff\xfe", "application/json", 400, "invalid_parameter"),
            (b"[1, 2]", "application/json", 400, "invalid_parameter"),
            (b'{"livemode": true}', "application/json", 400, "unknown_field"),
            (
                json.dumps({"metadata": {"a": {"b": {"c": {"d": {"e": 1}}}}}}).encode(),
                "application/json",
                400,
                "invalid_parameter",
            ),
            (
                b'{"amount_paise": 1, "x": ' + b'"' + b"a" * 33000 + b'"}',
                "application/json",
                413,
                "request_too_large",
            ),
        ],
        ids=[
            "not-json-type",
            "not-utf8",
            "not-object",
            "livemode-ignored",
            "too-deep",
            "too-large",
        ],
    )
    async def test_rejected(
        self, stubs: Stubs, content: bytes, ctype: str, status: int, code: str
    ) -> None:
        async with client(make_app(stubs)) as c:
            r = await c.post(
                "/v1/echo",
                content=content,
                headers=auth(**{"content-type": ctype, "idempotency-key": "k1"}),
            )
        assert (r.status_code, _code(r)) == (status, code)
        assert stubs.upstream_requests == []

    async def test_body_on_get_rejected(self, stubs: Stubs) -> None:
        async with client(make_app(stubs)) as c:
            r = await c.request("GET", "/v1/echo/x", content=b"{}", headers=auth())
        assert _code(r) == "invalid_parameter"


class TestIdempotency:
    async def test_missing_key(self, stubs: Stubs) -> None:
        async with client(make_app(stubs)) as c:
            r = await c.post("/v1/echo", json={"amount_paise": 1}, headers=auth())
        assert (r.status_code, _code(r)) == (422, "idempotency_key_missing")

    async def test_replay_and_mismatch(self, stubs: Stubs) -> None:
        clock = FakeClock(T0)
        async with client(make_app(stubs, clock=clock)) as c:
            h = auth(**{"idempotency-key": "order-1"})
            first = await c.post("/v1/echo", json={"amount_paise": 100}, headers=h)
            clock.advance(seconds=2)
            again = await c.post("/v1/echo", json={"amount_paise": 100}, headers=h)
            clock.advance(seconds=2)
            other = await c.post("/v1/echo", json={"amount_paise": 200}, headers=h)
        assert first.status_code == 200 and again.json() == first.json()
        assert again.headers["idempotent-replayed"] == "true"
        assert len(stubs.upstream_requests) == 1
        assert (other.status_code, _code(other)) == (422, "idempotency_key_reused")

    async def test_in_flight_duplicate_and_failed_request_retryable(self, stubs: Stubs) -> None:
        redis = FakeAsyncRedis()
        clock = FakeClock(T0)
        app = make_app(stubs, redis=redis, clock=clock)
        name = f"edge:test:idem:{MER}:dup"
        from directupi_common.idempotency import request_fingerprint

        body = json.dumps({"amount_paise": 5}).encode()
        fp = request_fingerprint("POST", "/v1/echo", body)
        await redis.set(name, json.dumps({"state": "in_flight", "hash": fp}))
        async with client(app) as c:
            h = auth(**{"idempotency-key": "dup", "content-type": "application/json"})
            r = await c.post("/v1/echo", content=body, headers=h)
            assert (r.status_code, _code(r)) == (409, "idempotency_request_in_progress")
            stubs.upstream_mode = "error500"
            clock.advance(seconds=1)
            h2 = auth(**{"idempotency-key": "retry-me"})
            assert (
                await c.post("/v1/echo", json={"amount_paise": 5}, headers=h2)
            ).status_code == 500
            stubs.upstream_mode = "ok"
            clock.advance(seconds=1)
            assert (
                await c.post("/v1/echo", json={"amount_paise": 5}, headers=h2)
            ).status_code == 200


class TestRateLimits:
    async def test_test_key_limit_is_accurate(self, stubs: Stubs) -> None:
        clock = FakeClock(T0)
        async with client(make_app(stubs, clock=clock)) as c:
            statuses = [(await c.get("/v1/echo/x", headers=auth())).status_code for _ in range(26)]
            assert statuses[:25] == [200] * 25 and statuses[25] == 429
            r = await c.get("/v1/echo/x", headers=auth())
            assert r.headers["retry-after"] == "1" and r.headers["x-ratelimit-remaining"] == "0"
            clock.advance(seconds=2)  # both buckets have aged out
            assert (await c.get("/v1/echo/x", headers=auth())).status_code == 200

    async def test_route_specific_limit(self, stubs: Stubs) -> None:
        async with client(make_app(stubs)) as c:
            codes = [
                (
                    await c.post(
                        "/v1/echo",
                        json={"amount_paise": i},
                        headers=auth(**{"idempotency-key": f"k{i}"}),
                    )
                ).status_code
                for i in range(4)
            ]
        assert codes == [200, 200, 200, 429]

    async def test_unauthenticated_per_ip(self, stubs: Stubs) -> None:
        async with client(make_app(stubs)) as c:
            codes = [(await c.get("/v1/echo/x")).status_code for _ in range(11)]
        assert codes == [401] * 10 + [429]

    async def test_redis_down_falls_back_to_half_limits(self, stubs: Stubs) -> None:
        async with client(make_app(stubs, redis=BrokenRedis())) as c:
            codes = [(await c.get("/v1/echo/x", headers=auth())).status_code for _ in range(13)]
            assert codes == [200] * 12 + [429]  # 25 * 50 %
            r = await c.post(
                "/v1/echo", json={"amount_paise": 1}, headers=auth(**{"idempotency-key": "z"})
            )
        assert r.status_code in (200, 429)  # idempotency passes through to the owning service


class TestIntrospectionCache:
    async def test_cached_for_60s_and_purged_on_revocation(self, stubs: Stubs) -> None:
        clock, redis = FakeClock(T0), FakeAsyncRedis()
        app = make_app(stubs, redis=redis, clock=clock)
        async with client(app) as c:
            for _ in range(5):
                assert (await c.get("/v1/echo/x", headers=auth())).status_code == 200
            assert stubs.introspections == 1
            stubs.keys[TEST_SK] = {
                "active": False,
                "reason": "revoked",
            }  # identity revokes the key...
            assert (await c.get("/v1/echo/x", headers=auth())).status_code == 200  # ...still cached
            event = new_event(
                "apikey.revoked",
                {"key_id": KEY_ID, "reason": "revoked"},
                producer="identity-service",
                livemode=False,
                merchant_id=MER,
                ids=RandomIdGenerator(),
            )
            purged = await handle(app.state.gateway.introspector, event.to_json().encode())
            assert purged == KEY_ID
            r = await c.get("/v1/echo/x", headers=auth())
            assert _code(r) == "api_key_revoked"
        assert await redis.keys("*intro*") == []

    async def test_identity_down_serves_cache_then_fails_closed(self, stubs: Stubs) -> None:
        clock = FakeClock(T0)
        async with client(make_app(stubs, clock=clock)) as c:
            assert (await c.get("/v1/echo/x", headers=auth())).status_code == 200
            stubs.identity_down = True
            assert (await c.get("/v1/echo/x", headers=auth())).status_code == 200  # cached
            r = await c.get("/v1/status", headers=auth(TEST_PK))  # never seen: nothing cached
            assert (r.status_code, _code(r)) == (503, "service_unavailable")

    async def test_grace_period_caps_cache_ttl(self, stubs: Stubs) -> None:
        redis = FakeAsyncRedis()
        stubs.add_key(TEST_SK, valid_until="2026-12-01T10:00:05Z")
        async with client(make_app(stubs, redis=redis)) as c:
            await c.get("/v1/echo/x", headers=auth())
        ttl = await redis.ttl(f"edge:test:intro:{KEY_ID}")
        assert 0 < ttl <= 5

    async def test_revocation_worker_ignores_other_events(self, stubs: Stubs) -> None:
        app = make_app(stubs)
        other = new_event(
            "apikey.created",
            {"key_id": KEY_ID},
            producer="identity-service",
            livemode=False,
            merchant_id=MER,
            ids=RandomIdGenerator(),
        )
        assert await handle(app.state.gateway.introspector, other.to_json().encode()) is None
        assert await handle(app.state.gateway.introspector, b"not json") is None


async def test_every_route_has_a_policy(stubs: Stubs) -> None:
    from directupi_common.web import assert_routes_have_policy, route_policies

    app = make_app(stubs)
    assert_routes_have_policy(app)
    policies: dict[Any, Any] = route_policies(app)
    assert policies[("POST", "/v1/{path:path}")] == ["edge:routing-table"]


def test_routing_table_validation() -> None:
    from app.routing import load, parse

    assert load(UPSTREAM_NAMES)[0].path == "/v1/whoami"
    base = {
        "method": "GET",
        "path": "/v1/x",
        "upstream": "a",
        "upstream_path": "/x",
        "auth": "secret",
    }
    for bad in ({"path": "/x"}, {"method": "PUT"}, {"auth": "none"}, {"upstream": "b"}):
        with pytest.raises(ValueError):
            parse({"routes": [{**base, **bad}]}, {"a"})
    with pytest.raises(ValueError, match="duplicate"):
        parse({"routes": [base, base]}, {"a"})


def test_settings_require_identity_upstream() -> None:
    from pydantic import SecretStr, ValidationError

    from tests.helpers import make_settings

    with pytest.raises(ValidationError, match="identity-service"):
        make_settings(upstreams=SecretStr('{"echo-service": "http://x"}'))
    with pytest.raises(ValidationError, match="upstreams"):
        make_settings(upstreams=SecretStr("not json"))
