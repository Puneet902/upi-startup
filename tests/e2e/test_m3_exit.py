"""M3 exit criterion (docs/13): signed webhooks reach a merchant app, the ledger records the order
and cannot be edited, and security events become emails without secrets or full VPAs
(`make m3-exit`; compose profile m3 plus docker-compose.e2e.yml).

Everything merchant-facing goes through the public edge with a test secret key. Two things cannot:
- ledger `/verify` needs a dashboard JWT (M4), so the ledger is checked in its database: the order's
  entries exist, the hash chain links up (prev_hash == previous entry_hash, genesis = 32 zero bytes)
  and UPDATE/DELETE are refused even to the superuser (trigger) and to ledger_app (no grant).
  The database is reached with `docker compose exec postgres psql`; passwords come from .env and
  travel in the environment, never on a command line.
- the sample merchant app (tests/e2e/merchant_sample) is read back on 127.0.0.1:8090.
"""

import itertools
import json
import os
import re
import secrets
import subprocess
import time
from pathlib import Path
from typing import Any

import httpx
import pytest

from test_m2_exit import (
    EDGE,
    MAILPIT,
    PASSWORD,
    Browser,
    Merchant,
    totp,
    verification_token,
    wait_until,
)

REPO = Path(__file__).resolve().parents[2]
SAMPLE = os.environ.get("SAMPLE_URL", "http://127.0.0.1:8090")
SAMPLE_INSIDE = "http://merchant-sample:8080/hooks"
COMPOSE = os.environ.get("COMPOSE", "docker compose").split()
ZERO_HASH = "0" * 64
FORBIDDEN_KEYS = ("checkout_url", "upi_intent_url", "qr_svg", "checkout_token")


def dotenv() -> dict[str, str]:
    out: dict[str, str] = {}
    env_file = REPO / ".env"
    if not env_file.is_file():
        pytest.fail("missing .env: run `make dev-env`")
    for line in env_file.read_text("utf-8").splitlines():
        if "=" in line and not line.startswith("#"):
            k, _, v = line.partition("=")
            out[k] = v.strip("'")
    return out


def psql(db: str, user: str, password_var: str, sql: str) -> subprocess.CompletedProcess[str]:
    env = {**os.environ, "PGPASSWORD": dotenv()[password_var]}
    cmd = [
        *COMPOSE,
        "exec",
        "-T",
        "-e",
        "PGPASSWORD",
        "postgres",
        "psql",
        "-h",
        "127.0.0.1",
        "-U",
        user,
        "-d",
        db,
        "-At",
        "-F",
        "|",
        "-c",
        sql,
    ]
    return subprocess.run(  # noqa: S603 - fixed argv, SQL built from ids we generated
        cmd, cwd=REPO, env=env, capture_output=True, text=True, timeout=60, check=False
    )


class Account:
    def __init__(self) -> None:
        self.browser = Browser()
        self.email = f"m3-{secrets.token_hex(4)}@example.com"
        self.keys: list[str] = []
        b = self.browser
        r = b.call(
            "POST",
            "/signup",
            json={"email": self.email, "password": PASSWORD, "business_name": "M3 Exit"},
        )
        assert r.status_code == 202, r.text
        r = b.call("POST", "/email/verify", json={"token": verification_token(self.email)})
        assert r.status_code == 200, r.text
        login = b.call("POST", "/login", json={"email": self.email, "password": PASSWORD}).json()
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
        self.merchant_id: str = b.call("GET", "/me").json()["merchant_id"]
        self.merchant = Merchant(self.new_key("m3-exit"))
        self.endpoint_id = ""
        self.order_id = ""
        self.vpa = ""

    def new_key(self, name: str) -> str:
        r = self.browser.call("POST", "/api-keys", json={"kind": "sk", "name": name})
        assert r.status_code == 201, r.text
        raw: str = r.json()["secret"]
        assert raw.startswith("du_test_sk_")
        self.keys.append(raw)
        return raw


@pytest.fixture(scope="module")
def acct() -> Account:
    a = Account()
    # Projections reach order-service asynchronously: 503 until then (as in test_m2_exit).
    delay, deadline = 0.5, time.monotonic() + 90
    while True:
        r = a.merchant.edge.post(
            "/v1/orders",
            json={"amount_paise": 10_000, "reference": "m3-warmup"},
            headers={"idempotency-key": secrets.token_hex(16)},
        )
        if r.status_code == 201:
            break
        assert r.status_code == 503, r.text
        assert time.monotonic() < deadline, "merchant projections never reached order-service"
        time.sleep(delay)
        delay = min(delay * 2, 30)
    httpx.post(f"{SAMPLE}/_test/reset", timeout=5).raise_for_status()
    return a


def received() -> list[dict[str, Any]]:
    r = httpx.get(f"{SAMPLE}/_test/received", timeout=5)
    r.raise_for_status()
    out: list[dict[str, Any]] = r.json()
    return out


def wait_received(event_type: str, match: str | None, timeout: float = 60) -> dict[str, Any]:
    def probe() -> dict[str, Any] | None:
        for item in received():
            ev = item["event"] or {}
            if ev.get("type") == event_type and (match is None or match in item["raw"]):
                return item
        return None

    return wait_until(f"sample app receives {event_type}", probe, timeout, interval=0.5)


def post(acct: Account, path: str, body: dict[str, Any] | None = None) -> httpx.Response:
    return acct.merchant.edge.post(
        path, json=body, headers={"idempotency-key": secrets.token_hex(16)}
    )


def test_order_paid_webhook_is_signed_and_clean(acct: Account) -> None:
    created = post(acct, "/v1/webhook-endpoints", {"url": SAMPLE_INSIDE, "enabled_events": ["*"]})
    assert created.status_code == 201, created.text
    endpoint = created.json()
    assert endpoint["secret"].startswith("whsec_")
    acct.endpoint_id = endpoint["id"]
    teach = httpx.post(f"{SAMPLE}/_test/secrets", json={"secrets": [endpoint["secret"]]}, timeout=5)
    assert teach.status_code == 200
    listed = acct.merchant.edge.get(f"/v1/webhook-endpoints/{acct.endpoint_id}").json()
    assert "secret" not in listed  # shown once, at creation

    order = acct.merchant.create_order("m3paid", 20_100)
    acct.order_id = order["id"]
    anon = httpx.get(f"{EDGE}/v1/checkout/{acct.merchant.tokens['m3paid']}", timeout=10).json()
    acct.vpa = anon["payee"]["vpa"]
    assert "@" in acct.vpa
    acct.merchant.simulate("m3paid", "paid")
    acct.merchant.wait_status("m3paid", "paid")

    hit = wait_received("order.paid", acct.order_id)
    assert hit["valid"] is True, "signature did not verify against the endpoint secret"
    event = hit["event"]
    assert event["data"]["object"]["id"] == acct.order_id
    assert event["livemode"] is False
    assert hit["event_id_header"] == event["id"]
    for key in FORBIDDEN_KEYS:
        assert key not in hit["raw"], key
    assert acct.vpa not in hit["raw"], "clear payee VPA leaked into the webhook"
    assert all(item["valid"] for item in received()), "an invalid delivery reached the app"

    # The same event is in the public log and its delivery succeeded.
    got = acct.merchant.edge.get(f"/v1/events/{event['id']}")
    assert got.status_code == 200, got.text
    assert got.json()["id"] == event["id"]

    def delivered() -> bool | None:
        r = acct.merchant.edge.get(
            "/v1/deliveries", params={"endpoint_id": acct.endpoint_id, "event_id": event["id"]}
        )
        assert r.status_code == 200, r.text
        data = r.json()["data"]
        return bool(data) and data[0]["status"] == "succeeded"

    wait_until("order.paid delivery succeeded", delivered, 30)


def test_endpoint_test_event(acct: Account) -> None:
    r = post(acct, f"/v1/webhook-endpoints/{acct.endpoint_id}/test")
    assert r.status_code == 200, r.text
    hit = wait_received("webhook_endpoint.test", acct.endpoint_id)
    assert hit["valid"] is True


def test_ledger_records_and_is_append_only(acct: Account) -> None:
    ledger_ready = httpx.get("http://127.0.0.1:8015/readyz", timeout=5)
    assert ledger_ready.status_code == 200
    # /verify is dashboard-only: no credential, no answer.
    assert httpx.get("http://127.0.0.1:8015/verify", timeout=5).status_code in (401, 403)

    mid = acct.merchant_id
    assert re.fullmatch(r"mer_[A-Za-z0-9]+", mid), "unexpected merchant id shape"
    rows_sql = (
        "SELECT seq, entry_type, ref_id, encode(prev_hash,'hex'), encode(entry_hash,'hex') "  # noqa: S608
        f"FROM ledger_entries WHERE merchant_id = '{mid}' AND livemode = false ORDER BY seq"
    )

    def rows() -> list[list[str]] | None:
        r = psql("ledger", "postgres", "POSTGRES_PASSWORD", rows_sql)
        assert r.returncode == 0, r.stderr
        parsed = [line.split("|") for line in r.stdout.splitlines() if line]
        paid = [p for p in parsed if p[1] == "order.paid" and p[2] == acct.order_id]
        return parsed if paid else None

    entries = wait_until("ledger has the order.paid entry", rows, 60)
    assert {e[1] for e in entries} >= {"order.created", "order.paid"}
    assert entries[0][3] == ZERO_HASH, "first entry must chain from the genesis hash"
    for prev, cur in itertools.pairwise(entries):
        assert cur[3] == prev[4], f"chain broken between seq {prev[0]} and {cur[0]}"
    assert len({e[4] for e in entries}) == len(entries)

    for who, var in (("ledger_app", "LEDGER_APP_PASSWORD"), ("postgres", "POSTGRES_PASSWORD")):
        for sql in (
            f"UPDATE ledger_entries SET entry_type = 'x' WHERE merchant_id = '{mid}'",  # noqa: S608
            f"DELETE FROM ledger_entries WHERE merchant_id = '{mid}'",  # noqa: S608
        ):
            r = psql("ledger", who, var, sql)
            assert r.returncode != 0 and "ERROR" in r.stderr, f"{who}: {sql.split()[0]} allowed"
    again = psql("ledger", "postgres", "POSTGRES_PASSWORD", rows_sql)
    assert [line.split("|") for line in again.stdout.splitlines() if line][
        : len(entries)
    ] == entries


def messages_to(email: str) -> list[dict[str, Any]]:
    found = httpx.get(f"{MAILPIT}/api/v1/search", params={"query": f"to:{email}"}, timeout=5).json()
    out: list[dict[str, Any]] = []
    for msg in found.get("messages", []):
        full = httpx.get(f"{MAILPIT}/api/v1/message/{msg['ID']}", timeout=5).json()
        out.append(
            {
                "subject": full.get("Subject", ""),
                "text": full.get("Text", ""),
                "html": full.get("HTML", ""),
            }
        )
    return out


def test_security_events_email_without_secrets(acct: Account) -> None:
    second = acct.new_key("m3-notice")  # produces another apikey.created notice

    def api_key_notices() -> list[dict[str, Any]] | None:
        found = [m for m in messages_to(acct.email) if "API key" in m["subject"]]
        return found if len(found) >= 2 else None

    wait_until("an API key notice per created key", api_key_notices, 60)
    payee_notice = wait_until(
        "payee-added notice",
        lambda: next((m for m in messages_to(acct.email) if "UPI ID" in m["subject"]), None),
        60,
    )
    assert "***@" in payee_notice["text"], "payee notice should show the masked VPA"

    everything = messages_to(acct.email)
    blob = json.dumps(everything)
    for raw in acct.keys:
        assert raw not in blob, "an API key secret appeared in an email"
        assert raw.rsplit("_", 1)[-1] not in blob
    assert second not in blob
    assert acct.vpa not in blob, "the full payee VPA appeared in an email"
    assert not re.search(r"whsec_[A-Za-z0-9_-]{10,}", blob)
