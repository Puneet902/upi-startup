import base64

import pytest
from sqlalchemy import select, update

from app.repo.tables import merchants, outbox_table, payees, settings
from directupi_common.auth import Role
from directupi_common.testing import TemporaryDatabase
from tests.helpers import IDS, Harness, user_created

pytestmark = pytest.mark.integration


async def _events(db: TemporaryDatabase) -> list[tuple[str, bool, dict[str, object]]]:
    async with db.admin.connect() as conn:
        rows = (
            await conn.execute(
                select(outbox_table.c.event_type, outbox_table.c.payload).order_by(
                    outbox_table.c.created_at, outbox_table.c.id
                )
            )
        ).all()
    return [(r.event_type, r.payload["livemode"], r.payload["payload"]) for r in rows]


class TestSignup:
    async def test_user_created_builds_shell_with_active_test_payee(
        self, h: Harness, db: TemporaryDatabase
    ) -> None:
        mid = await h.signup()
        c = h.client()
        me = (await c.get("/merchant", headers=h.headers(mid, role="viewer"))).json()
        assert me["display_name"] == "Sri Coaching Centre" and me["status"] == "pending_kyc"
        listed = (await c.get("/payees", headers=h.headers(mid))).json()["data"]
        assert len(listed) == 1 and listed[0]["status"] == "active"
        assert listed[0]["vpa_masked"].endswith("@simulator")
        live = (await c.get("/payees", headers=h.headers(mid, livemode=True))).json()["data"]
        assert live == []  # live mode starts with nothing
        for mode in (False, True):
            s = (await c.get("/settings", headers=h.headers(mid, livemode=mode))).json()
            assert s["auto_confirm_cap_paise"] == 10_000_000 and s["device_cap_paise"] == 200_000
        kinds = [(t, live) for t, live, _ in await _events(db)]
        assert kinds.count(("merchant.created", False)) == 1
        assert kinds.count(("merchant.created", True)) == 1
        assert ("payee.activated", False) in kinds and ("payee.activated", True) not in kinds
        activated = next(p for t, _, p in await _events(db) if t == "payee.activated")
        vpa = h.svc.event_encryptor.decrypt(
            base64.b64decode(str(activated["vpa_encrypted"])),
            aad=f"payee.vpa:{activated['payee_id']}",
        ).decode()
        assert vpa.endswith("@simulator") and activated["vpa_hash"] == h.svc.vpa_hash(vpa)

    async def test_redelivery_and_replay_create_nothing_twice(
        self, h: Harness, db: TemporaryDatabase
    ) -> None:
        mid = IDS.new("mer")
        payload = {"user_id": IDS.new("usr"), "merchant_id": mid, "role": "owner"}
        event = user_created(mid, payload)
        assert await h.deliver(event)
        assert not await h.deliver(event)  # same event id: inbox
        assert await h.deliver(user_created(mid, payload))  # new id, same merchant: no-op
        async with db.admin.connect() as conn:
            assert len((await conn.execute(select(payees))).all()) == 1
            assert (
                await conn.execute(select(merchants.c.display_name))
            ).scalar_one() == "My business"

    async def test_mismatched_envelope_is_refused(self, h: Harness) -> None:
        mid = IDS.new("mer")
        bad = user_created(
            mid, {"user_id": IDS.new("usr"), "merchant_id": IDS.new("mer"), "role": "owner"}
        )
        with pytest.raises(ValueError, match="does not match"):
            await h.deliver(bad)

    async def test_member_signup_is_ignored(self, h: Harness, db: TemporaryDatabase) -> None:
        mid = IDS.new("mer")
        await h.deliver(
            user_created(mid, {"user_id": IDS.new("usr"), "merchant_id": mid, "role": "admin"})
        )
        async with db.admin.connect() as conn:
            assert (await conn.execute(select(merchants))).first() is None


class TestProfileAndSettings:
    async def test_update_profile_publishes_both_modes(
        self, h: Harness, db: TemporaryDatabase
    ) -> None:
        mid = await h.signup()
        c = h.client()
        r = await c.patch(
            "/merchant",
            json={"display_name": "Sri Tuition", "mcc": "8299", "gstin": "29ABCDE1234F1Z5"},
            headers=h.headers(mid, role="admin"),
        )
        assert r.status_code == 200, r.text
        assert r.json()["display_name"] == "Sri Tuition"
        updates = [(live, p) for t, live, p in await _events(db) if t == "merchant.updated"]
        assert {live for live, _ in updates} == {False, True}
        assert all(p["display_name"] == "Sri Tuition" and p["version"] == 2 for _, p in updates)

    @pytest.mark.parametrize(
        "body",
        [
            {"display_name": None},
            {"mcc": "82"},
            {"gstin": "nope"},
            {"status": "active"},  # status is risk-service's decision, never the merchant's
            {"display_name": "x" * 101},
        ],
    )
    async def test_profile_validation(self, h: Harness, body: dict[str, object]) -> None:
        mid = await h.signup()
        r = await h.client().patch("/merchant", json=body, headers=h.headers(mid))
        assert r.status_code == 400, r.text

    async def test_roles(self, h: Harness) -> None:
        mid = await h.signup()
        c = h.client()
        roles: tuple[Role, ...] = ("developer", "finance", "viewer")
        for role in roles:
            hdr = h.headers(mid, role=role)
            r = await c.patch("/settings", json={"device_cap_paise": 1}, headers=hdr)
            assert r.status_code == 403
            assert (await c.get("/settings", headers=hdr)).status_code == 200

    async def test_settings_bounds_and_domains(self, h: Harness, db: TemporaryDatabase) -> None:
        mid = await h.signup()
        c = h.client()
        hdr = h.headers(mid, role="admin")
        for bad in (
            {"auto_confirm_cap_paise": 10_000_001},
            {"device_cap_paise": 200_001},
            {"order_expiry_seconds": 60},
            {"max_order_paise": 10_000_001},
            {"allowed_domains": ["https://shop.example"]},
            {"allowed_domains": [f"d{i}.example" for i in range(21)]},
            {"matching_mode": "unique_amount"},
            {"device_cap_paise": "100"},
        ):
            assert (await c.patch("/settings", json=bad, headers=hdr)).status_code == 400, bad
        r = await c.patch(
            "/settings",
            json={
                "device_cap_paise": 100_000,
                "allowed_domains": ["Shop.Example.", "pay.shop.example"],
            },
            headers=hdr,
        )
        assert r.status_code == 200, r.text
        assert r.json()["allowed_domains"] == ["pay.shop.example", "shop.example"]
        live = (await c.get("/settings", headers=h.headers(mid, livemode=True))).json()
        assert live["device_cap_paise"] == 200_000  # per mode
        snaps = [
            p for t, live_, p in await _events(db) if t == "merchant.settings.updated" and not live_
        ]
        assert max(snaps, key=lambda x: int(str(x["version"])))["device_cap_paise"] == 100_000

    async def test_unknown_merchant_and_missing_token(self, h: Harness) -> None:
        c = h.client()
        assert (await c.get("/merchant", headers=h.headers(IDS.new("mer")))).status_code == 404
        assert (await c.get("/merchant")).status_code == 401


class TestPayees:
    async def test_test_mode_lifecycle(self, h: Harness, db: TemporaryDatabase) -> None:
        mid = await h.signup()
        c = h.client()
        r = await c.post(
            "/payees",
            json={"vpa": " Sri.Coaching@ICICI ", "name": "Sri"},
            headers=h.headers(mid, role="admin"),
        )
        assert r.status_code == 201, r.text
        p = r.json()
        assert p["status"] == "verified" and p["vpa_masked"] == "sri***@icici"
        assert "sri.coaching" not in r.text
        assert (await c.post(f"/payees/{p['id']}/verify", headers=h.headers(mid))).json()[
            "status"
        ] == "verified"
        r = await c.post(f"/payees/{p['id']}/activate", headers=h.headers(mid))
        assert r.status_code == 200 and r.json()["status"] == "active"
        statuses = {
            x["vpa_masked"]: x["status"]
            for x in (await c.get("/payees", headers=h.headers(mid))).json()["data"]
        }
        assert statuses["sri***@icici"] == "active" and list(statuses.values()).count("active") == 1
        again = await c.post(
            "/payees", json={"vpa": "sri.coaching@icici", "name": "Sri"}, headers=h.headers(mid)
        )
        assert again.status_code == 409 and again.json()["error"]["code"] == "payee_exists"
        r = await c.delete(f"/payees/{p['id']}", headers=h.headers(mid))
        assert r.json()["deleted"] is True
        removed = [x for t, _, x in await _events(db) if t == "payee.removed"]
        assert removed[-1]["was_active"] is True
        assert (
            await c.post(f"/payees/{p['id']}/activate", headers=h.headers(mid))
        ).status_code == 404
        # removed VPAs can be added again
        assert (
            await c.post(
                "/payees", json={"vpa": "sri.coaching@icici", "name": "Sri"}, headers=h.headers(mid)
            )
        ).status_code == 201

    async def test_step_up_and_owner_only_activation(self, h: Harness) -> None:
        mid = await h.signup()
        c = h.client()
        r = await c.post(
            "/payees", json={"vpa": "a1@okaxis", "name": "A"}, headers=h.headers(mid, mfa=False)
        )
        assert r.json()["error"]["code"] == "step_up_required"
        r = await c.post(
            "/payees",
            json={"vpa": "a1@okaxis", "name": "A"},
            headers=h.headers(mid, role="developer"),
        )
        assert r.status_code == 403
        pid = (
            await c.post("/payees", json={"vpa": "a1@okaxis", "name": "A"}, headers=h.headers(mid))
        ).json()["id"]
        r = await c.post(f"/payees/{pid}/activate", headers=h.headers(mid, role="admin"))
        assert r.json()["error"]["code"] == "insufficient_scope"

    @pytest.mark.parametrize("vpa", ["not-a-vpa", "x@", "@bank", "a b@okaxis", "test.x@simulator"])
    async def test_bad_vpas(self, h: Harness, vpa: str) -> None:
        mid = await h.signup()
        r = await h.client().post("/payees", json={"vpa": vpa, "name": "A"}, headers=h.headers(mid))
        assert r.status_code == 400

    async def test_live_payee_needs_adapter_and_cooling(
        self, h: Harness, db: TemporaryDatabase
    ) -> None:
        mid = await h.signup()
        c = h.client()
        live = h.headers(mid, livemode=True)
        p = (await c.post("/payees", json={"vpa": "sri@icici", "name": "Sri"}, headers=live)).json()
        assert p["status"] == "pending_verification"
        assert p["active_from"] == "2026-12-04T10:00:00Z"
        r = await c.post(f"/payees/{p['id']}/verify", headers=live)
        assert r.json()["error"]["code"] == "adapter_not_connected"  # fail closed until M6
        r = await c.post(f"/payees/{p['id']}/activate", headers=live)
        assert r.json()["error"]["code"] == "payee_not_verified"
        # Simulate the M6 verification result to exercise the cooling rule.
        async with db.admin.begin() as conn:
            await conn.execute(
                update(payees).where(payees.c.id == p["id"]).values(status="verified")
            )
        h.clock.advance(hours=23, minutes=59)
        r = await c.post(f"/payees/{p['id']}/activate", headers=h.headers(mid, livemode=True))
        assert r.json()["error"]["code"] == "payee_cooling_period"
        h.clock.advance(minutes=1)
        r = await c.post(f"/payees/{p['id']}/activate", headers=h.headers(mid, livemode=True))
        assert r.status_code == 200 and r.json()["status"] == "active"
        assert ("payee.activated", True) in [(t, lv) for t, lv, _ in await _events(db)]

    async def test_isolation_across_tenants_and_modes(self, h: Harness) -> None:
        a, b = await h.signup(), await h.signup()
        c = h.client()
        pid = (
            await c.post("/payees", json={"vpa": "a1@okaxis", "name": "A"}, headers=h.headers(a))
        ).json()["id"]
        for headers in (h.headers(b), h.headers(a, livemode=True)):
            for path in (f"/payees/{pid}/activate", f"/payees/{pid}/verify"):
                assert (await c.post(path, headers=headers)).status_code == 404
            assert (await c.delete(f"/payees/{pid}", headers=headers)).status_code == 404
        assert (await c.post("/payees/not_an_id/activate", headers=h.headers(a))).status_code == 404

    async def test_rls_blocks_runtime_role_without_context(self, h: Harness) -> None:
        await h.signup()
        async with h.svc.sessions() as s, s.begin():
            assert (await s.execute(select(payees))).all() == []
            assert (await s.execute(select(merchants))).all() == []
            assert (await s.execute(select(settings))).all() == []
