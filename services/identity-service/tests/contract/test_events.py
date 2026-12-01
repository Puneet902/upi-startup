"""Every event identity-service actually emits must match contracts/events (envelope + payload
schema). Drives one flow that produces all eight event types, then validates the whole outbox."""

import json
from pathlib import Path
from typing import Any

import pytest
from jsonschema import Draft202012Validator
from sqlalchemy import select

from app.repo.tables import metadata
from directupi_common.testing import TemporaryDatabase
from tests.helpers import CHROME, FIREFOX, ORIGIN, RP_ID, Harness, csrf
from tests.softkey import SoftAuthenticator

pytestmark = pytest.mark.integration
EVENTS = Path(__file__).resolve().parents[4] / "contracts" / "events"
ENVELOPE = Draft202012Validator(json.loads((EVENTS / "envelope.json").read_text("utf-8")))
EXPECTED_TYPES = {
    "user.created",
    "user.login.succeeded",
    "user.login.failed",
    "apikey.created",
    "apikey.rolled",
    "apikey.revoked",
    "security.two_factor.changed",
    "security.session.anomaly",
}


def _payload_validator(event_type: str, version: int) -> Draft202012Validator:
    schema: dict[str, Any] = json.loads(
        (EVENTS / event_type / f"v{version}.json").read_text("utf-8")
    )
    return Draft202012Validator(schema)


async def test_all_emitted_events_match_their_contracts(h: Harness, db: TemporaryDatabase) -> None:
    c = h.client(user_agent=CHROME)
    acct = await h.enroll(c)  # user.created, user.login.succeeded, security.two_factor.changed
    await c.post(
        "/login", json={"email": acct.email, "password": "wrong but long enough"}
    )  # failed
    key = (await c.post("/api-keys", json={"kind": "sk", "name": "k"}, headers=csrf(c))).json()
    rolled = (
        await c.post(f"/api-keys/{key['id']}/roll", json={"grace_hours": 0}, headers=csrf(c))
    ).json()
    await c.delete(f"/api-keys/{rolled['id']}", headers=csrf(c))
    soft = SoftAuthenticator(rp_id=RP_ID, origin=ORIGIN)
    options = (await c.post("/2fa/webauthn/register/options", headers=csrf(c))).json()["options"]
    await c.post(
        "/2fa/webauthn/register",
        json={"credential": soft.register(options), "name": "k"},
        headers=csrf(c),
    )
    thief = h.client(user_agent=FIREFOX)
    thief.cookies.set(
        "__Host-du_session", c.cookies.get("__Host-du_session") or "", domain="identity.test"
    )
    await thief.get("/me")  # security.session.anomaly

    outbox = metadata.tables["outbox"]
    async with db.admin.connect() as conn:
        rows = (await conn.execute(select(outbox.c.event_type, outbox.c.payload))).all()
    assert {r.event_type for r in rows} == EXPECTED_TYPES
    for row in rows:
        envelope = row.payload
        assert not list(ENVELOPE.iter_errors(envelope)), (row.event_type, envelope)
        payload_errors = list(
            _payload_validator(row.event_type, envelope["schema_version"]).iter_errors(
                envelope["payload"]
            )
        )
        assert not payload_errors, (row.event_type, envelope["payload"], payload_errors[0].message)
        assert acct.email not in json.dumps(envelope)  # no PII in events
