"""M1 exit criterion (docs/13): "a test key can call a protected echo route through edge; revoked
key fails within 1 s". Runs against the compose stack (`make m1-exit`): identity-api, its outbox
relay, NATS, Redis, edge-api and the edge revocation worker, all real.

The dashboard isn't built yet (M4), so this test plays the browser: it keeps the __Host- cookies
itself (they are Secure and the local stack speaks plain HTTP) and sends the CSRF token and Origin
like the dashboard will.
"""

import base64
import hmac
import os
import re
import secrets
import struct
import time
from typing import Any

import httpx

IDENTITY = os.environ.get("IDENTITY_URL", "http://127.0.0.1:8002")
EDGE = os.environ.get("EDGE_URL", "http://127.0.0.1:8003")
MAILPIT = os.environ.get("MAILPIT_URL", "http://127.0.0.1:8025")
ORIGIN = "https://dashboard.localhost"
PASSWORD = "an end to end passphrase"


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


def test_test_key_through_edge_and_revocation_within_one_second() -> None:
    b = Browser()
    email = f"m1-{secrets.token_hex(4)}@example.com"
    assert (
        b.call(
            "POST",
            "/signup",
            json={"email": email, "password": PASSWORD, "business_name": "M1 Exit"},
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
    me = b.call("GET", "/me").json()
    key = b.call("POST", "/api-keys", json={"kind": "sk", "name": "m1-exit"})
    assert key.status_code == 201, key.text
    raw, key_id = key.json()["secret"], key.json()["id"]
    assert raw.startswith("du_test_sk_")

    with httpx.Client(base_url=EDGE, timeout=5) as edge:
        ok = edge.get("/v1/whoami", headers={"authorization": f"Bearer {raw}"})
        assert ok.status_code == 200, ok.text
        echoed = ok.json()
        assert (echoed["key_id"], echoed["merchant_id"], echoed["livemode"]) == (
            key_id,
            me["merchant_id"],
            False,
        )
        assert (
            edge.get("/v1/whoami", headers={"authorization": f"Bearer {raw}"}).status_code == 200
        )  # now cached

        revoked = b.call("DELETE", f"/api-keys/{key_id}")
        assert revoked.status_code == 200
        started = time.monotonic()
        while True:
            r = edge.get("/v1/whoami", headers={"authorization": f"Bearer {raw}"})
            elapsed = time.monotonic() - started
            if r.status_code == 401:
                break
            assert elapsed < 1.0, "revoked key still accepted after 1 s"
            time.sleep(0.02)
    assert r.json()["error"]["code"] == "api_key_revoked"
    assert elapsed < 1.0
    print(f"revoked key refused after {elapsed * 1000:.0f} ms")  # noqa: T201
