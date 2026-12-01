import asyncio
import logging
from datetime import UTC, datetime

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from fastapi import APIRouter, Depends, FastAPI
from fastapi.testclient import TestClient
from prometheus_client import CollectorRegistry
from pydantic import BaseModel, ConfigDict

from directupi_common.auth import InternalClaims, InternalJwtSigner, InternalJwtVerifier
from directupi_common.clock import FakeClock
from directupi_common.errors import ApiError
from directupi_common.web import (
    assert_routes_have_policy,
    create_app,
    nats_ready_check,
    public,
    require_recent_2fa,
    require_role,
    require_scopes,
    route_policies,
)

T0 = datetime(2026, 11, 28, 10, 0, tzinfo=UTC)
MER = "mer_01JDQ8Z3V2X4M5N6P7Q8R9S0T1"
KEY = Ed25519PrivateKey.generate()
CLOCK = FakeClock(T0)
SIGNER = InternalJwtSigner(KEY, kid="k1", clock=CLOCK)


class Body(BaseModel):
    model_config = ConfigDict(extra="forbid")
    amount_paise: int


def _app(checks: dict[str, object] | None = None) -> FastAPI:
    verifier = InternalJwtVerifier({"k1": KEY.public_key()}, audience="order-service", clock=CLOCK)
    app = create_app(
        service_name="order-service",
        verifier=verifier,
        readiness_checks=checks or {},  # type: ignore[arg-type]
        registry=CollectorRegistry(),
        check_timeout=0.2,
    )
    router = APIRouter()

    @router.get("/orders")
    async def list_orders(
        principal: InternalClaims = Depends(require_scopes("orders:read")),
    ) -> dict[str, str]:
        logging.getLogger("t").info("listing")
        return {"merchant_id": principal.merchant_id or ""}

    @router.post("/orders", dependencies=[Depends(require_scopes("orders:write"))])
    async def create_order(body: Body) -> dict[str, int]:
        return {"amount_paise": body.amount_paise}

    @router.get("/boom", dependencies=[Depends(public())])
    async def boom() -> None:
        raise RuntimeError("db-primary.internal:5432 password=hunter2hunter2")

    @router.get("/conflict", dependencies=[Depends(public())])
    async def conflict() -> None:
        raise ApiError("reference_in_use", param="reference")

    app.include_router(router)
    return app


def _token(scopes: list[str], **kw: object) -> dict[str, str]:
    args: dict[str, object] = {
        "sub": "key_x",
        "merchant_id": MER,
        "livemode": False,
        "actor_type": "api_key",
        "scopes": scopes,
        "audience": "order-service",
    }
    args.update(kw)
    return {"Authorization": f"Bearer {SIGNER.mint(**args)}"}  # type: ignore[arg-type]


@pytest.fixture
def client() -> TestClient:
    return TestClient(_app(), raise_server_exceptions=False)


class TestPolicies:
    def test_scope_allows(self, client: TestClient) -> None:
        r = client.get("/orders", headers=_token(["orders:read"]))
        assert r.status_code == 200
        assert r.json() == {"merchant_id": MER}

    def test_missing_scope_is_403(self, client: TestClient) -> None:
        r = client.get("/orders", headers=_token(["orders:write"]))
        assert r.status_code == 403
        assert r.json()["error"]["code"] == "insufficient_scope"

    @pytest.mark.parametrize(
        "headers",
        [
            {},
            {"Authorization": "Basic abc"},
            {"Authorization": "Bearer nope"},
            {"Authorization": "Bearer"},
        ],
    )
    def test_missing_or_bad_token_is_401(self, client: TestClient, headers: dict[str, str]) -> None:
        r = client.get("/orders", headers=headers)
        assert r.status_code == 401
        assert r.json()["error"]["code"] == "invalid_internal_token"

    def test_wrong_audience_is_401(self, client: TestClient) -> None:
        r = client.get("/orders", headers=_token(["orders:read"], audience="ledger-service"))
        assert r.status_code == 401

    @pytest.mark.parametrize(
        "extra",
        [
            {"X-Merchant-Id": "mer_01JDQ8Z3V2X4M5N6P7Q8R9S0T9"},
            {"X-Livemode": "true"},
            {"X-Livemode": "maybe"},
        ],
    )
    def test_header_claim_mismatch_is_401(self, client: TestClient, extra: dict[str, str]) -> None:
        r = client.get("/orders", headers={**_token(["orders:read"]), **extra})
        assert r.status_code == 401

    def test_matching_headers_ok(self, client: TestClient) -> None:
        headers = {**_token(["orders:read"]), "X-Merchant-Id": MER, "X-Livemode": "false"}
        assert client.get("/orders", headers=headers).status_code == 200

    def test_no_verifier_fails_closed(self) -> None:
        app = _app()
        app.state.internal_jwt_verifier = None
        r = TestClient(app, raise_server_exceptions=False).get(
            "/orders", headers=_token(["orders:read"])
        )
        assert r.status_code == 500

    def test_every_route_has_policy(self) -> None:
        app = _app()
        assert_routes_have_policy(app)
        policies = route_policies(app)
        assert policies[("GET", "/orders")] == ["scopes:orders:read"]
        assert policies[("GET", "/healthz")] == ["public"]
        assert policies[("GET", "/metrics")] == ["cluster_internal"]

    def test_route_without_policy_detected(self) -> None:
        app = _app()

        @app.get("/naked")
        async def naked() -> None:
            return None

        with pytest.raises(AssertionError, match="/naked"):
            assert_routes_have_policy(app)


class TestErrorsAndHeaders:
    def test_request_id_generated_and_echoed(self, client: TestClient) -> None:
        r = client.get("/healthz")
        rid = r.headers["X-Request-Id"]
        assert rid.startswith("req_")
        good = "req_01JDQ8Z3V2X4M5N6P7Q8R9S0T1"
        assert (
            client.get("/healthz", headers={"X-Request-Id": good}).headers["X-Request-Id"] == good
        )
        bad = client.get("/healthz", headers={"X-Request-Id": "evil\r\nset-cookie: x"})
        assert bad.headers["X-Request-Id"].startswith("req_")
        assert "evil" not in bad.headers["X-Request-Id"]

    def test_security_headers(self, client: TestClient) -> None:
        h = client.get("/healthz").headers
        assert h["X-Content-Type-Options"] == "nosniff"
        assert h["Referrer-Policy"] == "strict-origin"
        assert h["Cross-Origin-Opener-Policy"] == "same-origin"
        assert "default-src 'none'" in h["Content-Security-Policy"]
        assert "Permissions-Policy" in h
        assert h["Cache-Control"] == "no-store"

    def test_api_error_envelope(self, client: TestClient) -> None:
        r = client.get("/conflict", headers={"X-Request-Id": "req_01JDQ8Z3V2X4M5N6P7Q8R9S0T1"})
        assert r.status_code == 409
        err = r.json()["error"]
        assert err["code"] == "reference_in_use"
        assert err["param"] == "reference"
        assert err["request_id"] == "req_01JDQ8Z3V2X4M5N6P7Q8R9S0T1"

    def test_unhandled_exception_is_generic_500(self, client: TestClient) -> None:
        r = client.get("/boom")
        assert r.status_code == 500
        assert r.json()["error"]["code"] == "internal_error"
        assert "hunter2" not in r.text
        assert "db-primary" not in r.text
        assert r.headers["X-Request-Id"].startswith("req_")
        assert r.headers["X-Content-Type-Options"] == "nosniff"

    def test_unknown_field_is_400(self, client: TestClient) -> None:
        r = client.post(
            "/orders", json={"amount_paise": 1, "amount": 2}, headers=_token(["orders:write"])
        )
        assert r.status_code == 400
        assert r.json()["error"] == {
            **r.json()["error"],
            "code": "unknown_field",
            "param": "amount",
        }

    def test_bad_type_is_400(self, client: TestClient) -> None:
        r = client.post("/orders", json={"amount_paise": "x"}, headers=_token(["orders:write"]))
        assert r.status_code == 400
        assert r.json()["error"]["code"] == "invalid_parameter"
        assert r.json()["error"]["param"] == "amount_paise"

    def test_invalid_json_is_400(self, client: TestClient) -> None:
        r = client.post(
            "/orders",
            content=b"{not json",
            headers={**_token(["orders:write"]), "content-type": "application/json"},
        )
        assert r.status_code == 400

    @pytest.mark.parametrize(("method", "path"), [("GET", "/nope"), ("DELETE", "/orders")])
    def test_unknown_route_and_method_are_404(
        self, client: TestClient, method: str, path: str
    ) -> None:
        r = client.request(method, path)
        assert r.status_code == 404
        assert r.json()["error"]["code"] == "resource_missing"

    def test_no_public_docs(self, client: TestClient) -> None:
        for path in ("/docs", "/redoc", "/openapi.json"):
            assert client.get(path).status_code == 404


class TestHealth:
    def test_healthz(self, client: TestClient) -> None:
        r = client.get("/healthz")
        assert r.status_code == 200
        assert r.json() == {"status": "ok"}

    def test_readyz_ok(self) -> None:
        async def ok() -> None:
            return None

        r = TestClient(_app({"db": ok, "nats": ok})).get("/readyz")
        assert r.status_code == 200
        assert r.json() == {"status": "ok", "checks": {"db": "ok", "nats": "ok"}}

    def test_readyz_fails_closed(self) -> None:
        async def ok() -> None:
            return None

        async def broken() -> None:
            raise ConnectionError("db-primary.internal refused, password=hunter2hunter2")

        async def slow() -> None:
            await asyncio.sleep(5)

        r = TestClient(_app({"db": broken, "nats": slow, "cache": ok})).get("/readyz")
        assert r.status_code == 503
        assert r.json() == {
            "status": "unavailable",
            "checks": {"db": "failed", "nats": "failed", "cache": "ok"},
        }
        assert "hunter2" not in r.text

    def test_metrics_exposes_http_metrics(self, client: TestClient) -> None:
        client.get("/healthz")
        client.get("/orders", headers=_token(["orders:read"]))
        r = client.get("/metrics")
        assert r.status_code == 200
        assert r.headers["content-type"].startswith("text/plain")
        assert 'http_requests_total{method="GET",route="/orders",status="200"} 1.0' in r.text
        assert "http_request_duration_seconds_bucket" in r.text

    def test_unmatched_routes_do_not_explode_cardinality(self, client: TestClient) -> None:
        for i in range(5):
            client.get(f"/random/{i}")
        text = client.get("/metrics").text
        assert 'route="unmatched"' in text
        assert "/random/" not in text

    def test_metrics_refused_through_proxy(self, client: TestClient) -> None:
        for header in ("X-Forwarded-For", "Forwarded"):
            assert client.get("/metrics", headers={header: "203.0.113.9"}).status_code == 404


class _FakeNats:
    def __init__(self, connected: bool) -> None:
        self.is_connected = connected


async def test_nats_ready_check() -> None:
    await nats_ready_check(_FakeNats(connected=True))()
    with pytest.raises(ConnectionError):
        await nats_ready_check(_FakeNats(connected=False))()


class TestRolePolicies:
    def _app(self) -> FastAPI:
        app = _app()
        router = APIRouter()

        @router.get("/team", dependencies=[Depends(require_role("owner", "admin"))])
        async def team() -> dict[str, bool]:
            return {"ok": True}

        @router.post(
            "/keys", dependencies=[Depends(require_recent_2fa("owner", "admin", "developer"))]
        )
        async def keys() -> dict[str, bool]:
            return {"ok": True}

        app.include_router(router)
        return app

    def _user(
        self, role: str | None, mfa_age: int | None = 0, actor: str = "user"
    ) -> dict[str, str]:
        now = int(CLOCK.now().timestamp())
        token = SIGNER.mint(
            sub="usr_x",
            merchant_id=MER,
            livemode=False,
            actor_type=actor,  # type: ignore[arg-type]
            scopes=[],
            audience="order-service",
            role=role,  # type: ignore[arg-type]
            mfa_at=None if mfa_age is None else now - mfa_age,
        )
        return {"Authorization": f"Bearer {token}"}

    @pytest.mark.parametrize(
        ("role", "status"),
        [
            ("owner", 200),
            ("admin", 200),
            ("developer", 403),
            ("finance", 403),
            ("viewer", 403),
            (None, 403),
        ],
    )
    def test_role_matrix(self, role: str | None, status: int) -> None:
        client = TestClient(self._app())
        assert client.get("/team", headers=self._user(role)).status_code == status

    def test_api_key_actor_never_passes_role_policy(self) -> None:
        client = TestClient(self._app())
        assert client.get("/team", headers=self._user("owner", actor="api_key")).status_code == 403

    @pytest.mark.parametrize(("age", "status"), [(0, 200), (599, 200), (601, 403), (None, 403)])
    def test_step_up_window(self, age: int | None, status: int) -> None:
        r = TestClient(self._app()).post("/keys", headers=self._user("developer", mfa_age=age))
        assert r.status_code == status
        if status == 403:
            assert r.json()["error"]["code"] == "step_up_required"

    def test_policies_are_visible(self) -> None:
        policies = route_policies(self._app())
        assert policies[("GET", "/team")] == ["roles:admin,owner"]
        assert policies[("POST", "/keys")] == ["roles:admin,developer,owner+recent_2fa"]
