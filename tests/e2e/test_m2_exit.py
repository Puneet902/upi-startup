"""M2 exit criterion (docs/13): order -> simulator -> credit -> match -> paid for every docs/05 §5
scenario, all through edge-gateway with a test secret key, against the compose stack
(`make m2-exit`, which applies docker-compose.e2e.yml: shorter simulator lookup offsets and
outage, nothing else).

The test plays the merchant's browser for signup (like test_m1_exit) and then only talks to the
public edge (`/v1/...`). Orders are created and simulated in one batch; `adapter_down` runs last
because the simulated outage is per merchant connection and would delay every other scenario.
"""

import base64
import hmac
import os
import re
import secrets
import struct
import time
from collections.abc import Callable
from typing import Any

import httpx
import pytest

IDENTITY = os.environ.get("IDENTITY_URL", "http://127.0.0.1:8002")
EDGE = os.environ.get("EDGE_URL", "http://127.0.0.1:8003")
MAILPIT = os.environ.get("MAILPIT_URL", "http://127.0.0.1:8025")
ORIGIN = "https://dashboard.localhost"
PASSWORD = "an end to end passphrase"
TOKEN_RE = re.compile(r"/c/([A-Za-z0-9_-]{20,64})$")
POLL = 1.0
ADAPTER_DOWN_SECONDS = 30  # keep in step with docker-compose.e2e.yml


def totp(secret: str, at: float) -> str:
    key = base64.b32decode(secret + "=" * (-len(secret) % 8))
    digest = hmac.new(key, struct.pack(">Q", int(at) // 30), "sha1").digest()
    offset = digest[-1] & 0x0F
    return str(
        (struct.unpack(">I", digest[offset : offset + 4])[0] & 0x7FFFFFFF) % 1_000_000
    ).zfill(6)


class Browser:
    def __init__(self) -> None:
        self.http = httpx.Client(
            base_url=IDENTITY,
            timeout=10,
            headers={"origin": ORIGIN, "user-agent": "Mozilla/5.0 Chrome/131.0"},
        )
        self.cookies: dict[str, str] = {}

    def call(self, method: str, path: str, **kw: Any) -> httpx.Response:
        headers = dict(kw.pop("headers", {}))
        if self.cookies:
            headers["cookie"] = "; ".join(f"{k}={v}" for k, v in self.cookies.items())
            headers["x-csrf-token"] = self.cookies.get("__Host-du_csrf", "")
        r = self.http.request(method, path, headers=headers, **kw)
        for raw in r.headers.get_list("set-cookie"):
            name, _, rest = raw.partition("=")
            self.cookies[name] = rest.split(";", 1)[0]
        return r


def verification_token(email: str) -> str:
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline:
        found = httpx.get(
            f"{MAILPIT}/api/v1/search", params={"query": f"to:{email}"}, timeout=5
        ).json()
        for msg in found.get("messages", []):
            text = httpx.get(f"{MAILPIT}/api/v1/message/{msg['ID']}", timeout=5).json()["Text"]
            match = re.search(r"#token=([A-Za-z0-9_\-]+)", text)
            if match:
                return match.group(1)
        time.sleep(0.3)
    raise AssertionError("verification email never arrived")


def wait_until[T](
    what: str, probe: Callable[[], T | None], timeout: float, interval: float = POLL
) -> T:
    deadline = time.monotonic() + timeout
    last: T | None = None
    while time.monotonic() < deadline:
        last = probe()
        if last:
            return last
        time.sleep(interval)
    raise AssertionError(f"timed out after {timeout:.0f}s waiting for: {what}")


class Merchant:
    def __init__(self, key: str) -> None:
        self.edge = httpx.Client(
            base_url=EDGE, timeout=10, headers={"authorization": f"Bearer {key}"}
        )
        self.orders: dict[str, str] = {}  # scenario label -> order id
        self.should_be_paid: set[str] = set()
        self.tokens: dict[str, str] = {}

    def create_order(self, label: str, amount: int, **extra: Any) -> dict[str, Any]:
        r = self.edge.post(
            "/v1/orders",
            json={
                "amount_paise": amount,
                "reference": f"m2-{label}-{secrets.token_hex(3)}",
                **extra,
            },
            headers={"idempotency-key": secrets.token_hex(16)},
        )
        assert r.status_code == 201, r.text
        order = r.json()
        assert order["status"] == "awaiting_payment"
        assert order["qr_svg"].lstrip().startswith("<svg")
        assert order["upi_intent_url"].startswith("upi://pay?")
        match = TOKEN_RE.search(order["checkout_url"])
        assert match, order["checkout_url"]
        self.orders[label] = order["id"]
        self.tokens[label] = match.group(1)
        return order  # type: ignore[no-any-return]

    def simulate(self, label: str, scenario: str) -> None:
        # verification-service learns the order from order.created asynchronously: 404 until then.
        deadline = time.monotonic() + 30
        while True:
            r = self.edge.post(
                "/v1/test/simulations",
                json={"order_id": self.orders[label], "scenario": scenario},
                headers={"idempotency-key": secrets.token_hex(16)},
            )
            if r.status_code != 404 or time.monotonic() > deadline:
                break
            time.sleep(0.5)
        assert r.status_code == 202, r.text
        assert r.json()["scenario"] == scenario

    def get(self, label: str) -> dict[str, Any]:
        r = self.edge.get(f"/v1/orders/{self.orders[label]}")
        assert r.status_code == 200, r.text
        return r.json()  # type: ignore[no-any-return]

    def cases(self) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        cursor: str | None = None
        while True:
            r = self.edge.get(
                "/v1/attention-cases",
                params={"limit": 100, **({"starting_after": cursor} if cursor else {})},
            )
            assert r.status_code == 200, r.text
            body = r.json()
            out += body["data"]
            if not body["has_more"]:
                return out
            cursor = body["next_cursor"]

    def case_reasons(self, label: str) -> set[str]:
        oid = self.orders[label]
        return {c["reason"] for c in self.cases() if c["order_id"] == oid}

    def wait_status(self, label: str, status: str, timeout: float = 60) -> dict[str, Any]:
        def probe() -> dict[str, Any] | None:
            o = self.get(label)
            return o if o["status"] == status else None

        try:
            return wait_until(f"{label} -> {status}", probe, timeout)
        except AssertionError:
            raise AssertionError(
                f"{label}: wanted {status}, order is {self.get(label)['status']}, "
                f"cases {self.case_reasons(label)}"
            ) from None

    def wait_case(self, label: str, reason: str, timeout: float = 60) -> None:
        wait_until(
            f"{label} has {reason} case",
            lambda: reason in self.case_reasons(label) or None,
            timeout,
        )

    def all_orders(self) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        cursor: str | None = None
        while True:
            r = self.edge.get(
                "/v1/orders",
                params={"limit": 100, **({"starting_after": cursor} if cursor else {})},
            )
            assert r.status_code == 200, r.text
            body = r.json()
            out += body["data"]
            if not body["has_more"]:
                return out
            cursor = body["next_cursor"]


@pytest.fixture(scope="module")
def merchant() -> Merchant:
    b = Browser()
    email = f"m2-{secrets.token_hex(4)}@example.com"
    assert (
        b.call(
            "POST",
            "/signup",
            json={"email": email, "password": PASSWORD, "business_name": "M2 Exit"},
        ).status_code
        == 202
    )
    assert (
        b.call("POST", "/email/verify", json={"token": verification_token(email)}).status_code
        == 200
    )
    login = b.call("POST", "/login", json={"email": email, "password": PASSWORD}).json()
    assert login["next"] == "enroll_2fa"
    secret = b.call(
        "POST", "/login/2fa/totp/enroll", json={"challenge": login["challenge"]}
    ).json()["secret"]
    confirmed = b.call(
        "POST",
        "/login/2fa/totp/confirm",
        json={"challenge": login["challenge"], "code": totp(secret, time.time())},
    )
    assert confirmed.status_code == 200, confirmed.text
    key = b.call("POST", "/api-keys", json={"kind": "sk", "name": "m2-exit"})
    assert key.status_code == 201, key.text
    raw = key.json()["secret"]
    assert raw.startswith("du_test_sk_")
    m = Merchant(raw)

    # The merchant/payee projections reach order-service asynchronously: 503 until then.
    delay = 0.5
    deadline = time.monotonic() + 90
    while True:
        r = m.edge.post(
            "/v1/orders",
            json={"amount_paise": 10_000, "reference": "m2-warmup"},
            headers={"idempotency-key": secrets.token_hex(16)},
        )
        if r.status_code == 201:
            warm = r.json()
            m.orders["warmup"] = warm["id"]
            break
        assert r.status_code == 503, r.text
        assert time.monotonic() < deadline, "merchant projections never reached order-service"
        time.sleep(delay)
        delay = min(delay * 2, 30)
    return m


@pytest.fixture(scope="module")
def batch(merchant: Merchant) -> dict[str, float]:
    """One order per scenario (all but adapter_down), created and simulated together."""
    m = merchant
    started = time.monotonic()
    plan = {
        "paid": 10_100,
        "paid_twice": 10_200,
        "paid_wrong_amount": 10_300,
        "paid_late": 10_400,
        "callback_lost": 10_500,
        "callback_forged": 10_600,
        "payee_mismatch": 10_700,
    }
    for scenario, amount in plan.items():
        m.create_order(
            scenario, amount, **({"expires_in_seconds": 120} if scenario == "paid_late" else {})
        )
    for scenario in plan:
        m.simulate(scenario, scenario)
    m.should_be_paid |= {"paid", "paid_twice", "callback_lost"}
    return {"started": started}


def test_paid(merchant: Merchant, batch: dict[str, float]) -> None:
    t0 = time.monotonic()
    order = merchant.wait_status("paid", "paid")
    p = order["payment"]
    assert p is not None
    assert re.fullmatch(r"\d{12}", p["utr"])
    assert p["amount_paise"] == order["payable_amount_paise"]
    assert p["match_method"] == "reference"
    assert p["trust_tier"] == "simulated"
    assert merchant.case_reasons("paid") == set()
    print(f"paid: {time.monotonic() - t0:.1f}s after batch start+")  # noqa: T201


def test_paid_twice(merchant: Merchant, batch: dict[str, float]) -> None:
    order = merchant.wait_status("paid_twice", "paid")
    assert order["payment"] is not None
    merchant.wait_case("paid_twice", "duplicate_credit")
    assert merchant.case_reasons("paid_twice") == {"duplicate_credit"}
    # still exactly one payment on the order
    assert merchant.get("paid_twice")["payment"]["utr"] == order["payment"]["utr"]


def test_paid_wrong_amount(merchant: Merchant, batch: dict[str, float]) -> None:
    merchant.wait_case("paid_wrong_amount", "amount_mismatch")
    order = merchant.wait_status("paid_wrong_amount", "needs_attention")
    assert order["payment"] is None
    assert merchant.case_reasons("paid_wrong_amount") == {"amount_mismatch"}


def test_paid_late(merchant: Merchant, batch: dict[str, float]) -> None:
    # the simulator credits at expires_at + 2 min: never an auto-confirm, always late_payment
    merchant.wait_case("paid_late", "late_payment")
    order = merchant.get("paid_late")
    assert order["status"] != "paid"
    assert order["payment"] is None
    assert merchant.case_reasons("paid_late") == {"late_payment"}


def test_callback_lost_found_by_lookup(merchant: Merchant, batch: dict[str, float]) -> None:
    order = merchant.wait_status("callback_lost", "paid", timeout=90)
    assert order["payment"] is not None
    assert merchant.case_reasons("callback_lost") == set()


def test_payee_mismatch(merchant: Merchant, batch: dict[str, float]) -> None:
    merchant.wait_case("payee_mismatch", "security_review")
    order = merchant.get("payee_mismatch")
    assert order["status"] != "paid"
    assert order["payment"] is None


def test_checkout_routes(merchant: Merchant, batch: dict[str, float]) -> None:
    m = merchant
    created = m.create_order("checkout_simulate", 11_000)
    token = m.tokens["checkout_simulate"]
    m.create_order("checkout_utr", 11_100)
    utr_token = m.tokens["checkout_utr"]
    with httpx.Client(base_url=EDGE, timeout=10) as anon:  # no API key at all
        view = anon.get(f"/v1/checkout/{token}")
        assert view.status_code == 200, view.text
        body = view.json()
        assert set(body) == {
            "merchant",
            "payee",
            "amount_paise",
            "payable_amount_paise",
            "reference",
            "upi_intent_url",
            "app_intents",
            "qr_data_uri",
            "expires_at",
            "status",
            "livemode",
        }
        assert set(body["merchant"]) == {"display_name"}
        assert set(body["payee"]) == {"name", "vpa", "vpa_masked"}
        assert set(body["app_intents"]) == {"phonepe", "gpay", "paytm"}
        assert body["status"] == "awaiting_payment"
        assert body["livemode"] is False
        assert body["amount_paise"] == 11_000
        assert body["payable_amount_paise"] == created["payable_amount_paise"]
        assert created["id"] not in view.text
        assert "tr" not in body
        assert "return_url" not in body

        unknown = anon.get("/v1/checkout/" + secrets.token_urlsafe(32))
        assert unknown.status_code == 404
        assert unknown.json()["error"]["code"] == "resource_missing"

        sim = anon.post(f"/v1/checkout/{token}/simulate", json={"scenario": "paid"})
        assert sim.status_code == 202, sim.text
        assert sim.json() == {"status": "accepted"}

        claim = anon.post(
            f"/v1/checkout/{utr_token}/utr-claims",
            json={"utr": f"{secrets.randbelow(10**12):012d}"},
        )
        assert claim.status_code == 202, claim.text
        assert m.get("checkout_utr")["status"] == "awaiting_payment"
        time.sleep(3)
        assert m.get("checkout_utr")["status"] == "awaiting_payment"  # a claim never confirms

    m.wait_status("checkout_simulate", "paid")
    m.should_be_paid.add("checkout_simulate")
    final = anon_view(token)
    assert final["status"] == "paid"


def anon_view(token: str) -> dict[str, Any]:
    r = httpx.get(f"{EDGE}/v1/checkout/{token}", timeout=10)
    assert r.status_code == 200, r.text
    return r.json()  # type: ignore[no-any-return]


def test_callback_forged_never_paid(merchant: Merchant, batch: dict[str, float]) -> None:
    # Observe until every sibling scenario has settled: ample time for callback + all lookups.
    merchant.wait_status("callback_lost", "paid", timeout=90)
    remaining = 45 - (time.monotonic() - batch["started"])
    if remaining > 0:
        time.sleep(remaining)
    order = merchant.get("callback_forged")
    assert order["status"] == "awaiting_payment"
    assert order["payment"] is None


def test_adapter_down_then_recovery(merchant: Merchant, batch: dict[str, float]) -> None:
    m = merchant
    m.create_order("adapter_down", 12_000)
    m.simulate("adapter_down", "adapter_down")
    t0 = time.monotonic()
    time.sleep(ADAPTER_DOWN_SECONDS / 2)
    mid = m.get("adapter_down")
    assert time.monotonic() - t0 < ADAPTER_DOWN_SECONDS
    assert mid["status"] in {"awaiting_payment", "confirming"}, mid["status"]
    assert mid["payment"] is None
    order = m.wait_status("adapter_down", "paid", timeout=ADAPTER_DOWN_SECONDS + 90)
    assert order["payment"] is not None
    assert time.monotonic() - t0 >= ADAPTER_DOWN_SECONDS - 2  # not paid before recovery
    m.should_be_paid.add("adapter_down")
    print(f"adapter_down: paid {time.monotonic() - t0:.0f}s after trigger")  # noqa: T201


def test_zz_no_order_paid_without_its_scenario(merchant: Merchant, batch: dict[str, float]) -> None:
    m = merchant
    expected = {m.orders[label] for label in m.should_be_paid}
    orders = m.all_orders()
    assert len(orders) >= len(m.orders)
    paid = {o["id"] for o in orders if o["status"] == "paid"}
    assert paid == expected, f"unexpected paid: {paid - expected}, missing: {expected - paid}"
    for o in orders:
        if o["status"] == "paid":
            assert o["payment"] is not None
        else:
            assert o["payment"] is None
    # every paid order has exactly one confirmed payment; the duplicate sits in a case
    assert sum(1 for c in m.cases() if c["reason"] == "duplicate_credit") == 1
