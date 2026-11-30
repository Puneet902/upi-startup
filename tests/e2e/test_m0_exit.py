"""M0 exit criterion (docs/13): the generated hello-service, running in compose, writes with RLS
active, publishes through the outbox to NATS and consumes its own event through the inbox.

Run with `make m0-exit` (builds the stack, then runs this). Needs `make dev-env` first.
"""

import os
import secrets
import time
from pathlib import Path

import httpx
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from directupi_common.auth import InternalJwtSigner
from directupi_common.ids import RandomIdGenerator

REPO = Path(__file__).resolve().parents[2]
BASE = os.environ.get("HELLO_URL", "http://127.0.0.1:8001")
IDS = RandomIdGenerator()


def _signer() -> InternalJwtSigner:
    pem = REPO / ".dev" / "internal-jwt.pem"
    if not pem.is_file():
        pytest.fail("missing .dev/internal-jwt.pem: run `make dev-env`")
    key = serialization.load_pem_private_key(pem.read_bytes(), password=None)
    assert isinstance(key, Ed25519PrivateKey)
    kid = (REPO / ".dev" / "internal-jwt.kid").read_text(encoding="utf-8").strip()
    return InternalJwtSigner(key, kid=kid)


def _headers(signer: InternalJwtSigner, merchant_id: str) -> dict[str, str]:
    token = signer.mint(
        sub="key_e2e",
        merchant_id=merchant_id,
        livemode=False,
        actor_type="api_key",
        scopes=["notes:write", "notes:read"],
        audience="hello-service",
    )
    return {"Authorization": f"Bearer {token}", "Idempotency-Key": secrets.token_hex(8)}


def test_note_round_trips_through_outbox_nats_and_inbox() -> None:
    signer = _signer()
    merchant, other = IDS.new("mer"), IDS.new("mer")
    with httpx.Client(base_url=BASE, timeout=5) as client:
        assert client.get("/readyz").status_code == 200
        created = client.post(
            "/v1/notes", json={"text": "m0 exit"}, headers=_headers(signer, merchant)
        )
        assert created.status_code == 201, created.text
        note_id = created.json()["id"]

        assert (
            client.get(f"/v1/notes/{note_id}", headers=_headers(signer, other)).status_code == 404
        )

        deadline = time.monotonic() + 20
        processed = False
        while time.monotonic() < deadline and not processed:
            got = client.get(f"/v1/notes/{note_id}", headers=_headers(signer, merchant))
            processed = got.json()["event_processed"]
            if not processed:
                time.sleep(0.5)
        assert processed, "event was not consumed within 20 s (relay/NATS/consumer path broken)"
