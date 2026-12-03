from datetime import timedelta
from typing import Any

import pytest
from sqlalchemy import text

from app.services import Services
from directupi_common.testing import TemporaryDatabase
from tests.helpers import IDS, T0, VPA, Harness

pytestmark = pytest.mark.integration


async def one(db: TemporaryDatabase, sql: str) -> Any:
    async with db.admin.connect() as conn:
        return (await conn.execute(text(sql))).one()


def profile(version: int, name: str, status: str = "active") -> dict[str, Any]:
    return {"display_name": name, "mcc": None, "status": status, "version": version}


def settings_payload(version: int, mode: str = "reference") -> dict[str, Any]:
    return {
        "auto_confirm_cap_paise": 1,
        "device_cap_paise": 0,
        "order_expiry_seconds": 600,
        "max_order_paise": 5000,
        "matching_mode": mode,
        "allowed_domains": ["a.example"],
        "version": version,
    }


class TestVersioning:
    async def test_older_profile_never_overwrites_newer(
        self, h: Harness, db: TemporaryDatabase
    ) -> None:
        mid = IDS.new("mer")
        await h.deliver(h.evt("merchant.updated", profile(3, "Three"), mid))
        await h.deliver(h.evt("merchant.created", profile(1, "One"), mid))
        await h.deliver(h.evt("merchant.updated", profile(2, "Two", "suspended"), mid))
        row = await one(db, "SELECT display_name, status, version FROM merchant_profiles")
        assert tuple(row) == ("Three", "active", 3)
        await h.deliver(h.evt("merchant.updated", profile(4, "Four"), mid))
        assert (await one(db, "SELECT display_name FROM merchant_profiles")).display_name == "Four"

    async def test_older_settings_never_overwrite_newer(
        self, h: Harness, db: TemporaryDatabase
    ) -> None:
        mid = IDS.new("mer")
        await h.deliver(
            h.evt("merchant.settings.updated", settings_payload(2, "unique_amount"), mid)
        )
        await h.deliver(h.evt("merchant.settings.updated", settings_payload(1, "reference"), mid))
        row = await one(db, "SELECT matching_mode, version, allowed_domains FROM merchant_settings")
        assert (row.matching_mode, row.version, row.allowed_domains) == (
            "unique_amount",
            2,
            ["a.example"],
        )

    async def test_modes_are_projected_separately(self, h: Harness, db: TemporaryDatabase) -> None:
        mid = IDS.new("mer")
        await h.deliver(h.evt("merchant.created", profile(1, "T"), mid, False))
        await h.deliver(h.evt("merchant.created", profile(1, "L", "pending_kyc"), mid, True))
        async with db.admin.connect() as conn:
            rows = (
                await conn.execute(
                    text("SELECT livemode, status FROM merchant_profiles ORDER BY livemode")
                )
            ).all()
        assert [tuple(r) for r in rows] == [(False, "active"), (True, "pending_kyc")]

    async def test_suspension_applies_to_new_orders(self, h: Harness) -> None:
        mid = await h.provision()
        await h.create_order(mid)
        await h.deliver(h.evt("merchant.updated", profile(2, "X", "suspended"), mid))
        r = await h.client().post(
            "/orders", json={"amount_paise": 500, "reference": "n"}, headers=h.headers(mid)
        )
        assert r.status_code == 403 and r.json()["error"]["code"] == "merchant_suspended"


class TestPayees:
    async def test_vpa_is_reencrypted_under_our_key(
        self, h: Harness, db: TemporaryDatabase
    ) -> None:
        mid = await h.provision()
        row = await one(db, "SELECT payee_id, vpa_encrypted FROM active_payees")
        assert VPA.encode() not in bytes(row.vpa_encrypted)
        svc: Services = h.svc
        assert svc.decrypt_active_vpa(row.payee_id, bytes(row.vpa_encrypted)) == VPA
        assert mid

    async def test_replacement_and_new_orders_use_the_new_payee(self, h: Harness) -> None:
        mid = await h.provision()
        old = await h.create_order(mid)
        pid = (
            await h.client().get(f"/orders/{old['id']}", headers=h.headers(mid, idem=None))
        ).json()
        await h.activate_payee(mid, vpa="new.shop@ybl", name="New", at=T0 + timedelta(minutes=1))
        new = await h.create_order(mid)
        assert new["payee"]["name"] == "New" and "new.shop%40ybl" in new["upi_intent_url"]
        again = (
            await h.client().get(f"/orders/{old['id']}", headers=h.headers(mid, idem=None))
        ).json()
        assert again["upi_intent_url"] == pid["upi_intent_url"]  # frozen payee

    async def test_stale_activation_is_ignored(self, h: Harness, db: TemporaryDatabase) -> None:
        mid = await h.provision()
        first = (await one(db, "SELECT payee_id FROM active_payees")).payee_id
        second = await h.activate_payee(
            mid, vpa="b@ybl", at=T0 + timedelta(minutes=2), replaced=first
        )
        await h.activate_payee(mid, vpa="c@ybl", at=T0 + timedelta(minutes=1))  # late and older
        assert (await one(db, "SELECT payee_id FROM active_payees")).payee_id == second

    async def test_replaced_chain_wins_even_with_equal_timestamps(
        self, h: Harness, db: TemporaryDatabase
    ) -> None:
        mid = await h.provision()
        first = (await one(db, "SELECT payee_id FROM active_payees")).payee_id
        second = await h.activate_payee(mid, vpa="b@ybl", replaced=first)  # same instant
        assert (await one(db, "SELECT payee_id FROM active_payees")).payee_id == second

    async def test_removal_clears_only_the_active_payee(
        self, h: Harness, db: TemporaryDatabase
    ) -> None:
        mid = await h.provision()
        active = (await one(db, "SELECT payee_id FROM active_payees")).payee_id
        await h.deliver(
            h.evt(
                "payee.removed",
                {"payee_id": IDS.new("pye"), "vpa_hash": "ab" * 32, "was_active": False},
                mid,
            )
        )
        assert (await one(db, "SELECT payee_id FROM active_payees")).payee_id == active
        await h.deliver(
            h.evt(
                "payee.removed",
                {"payee_id": active, "vpa_hash": "ab" * 32, "was_active": True},
                mid,
            )
        )
        async with db.admin.connect() as conn:
            assert (
                await conn.execute(text("SELECT count(*) FROM active_payees"))
            ).scalar_one() == 0

    async def test_removal_overtaking_activation_cannot_resurrect_a_payee(
        self, h: Harness, db: TemporaryDatabase
    ) -> None:
        mid = await h.provision(vpa="keep@ybl")
        gone = IDS.new("pye")
        await h.deliver(
            h.evt(
                "payee.removed", {"payee_id": gone, "vpa_hash": "ab" * 32, "was_active": True}, mid
            )
        )
        await h.activate_payee(mid, vpa="gone@ybl", payee_id=gone, at=T0 + timedelta(minutes=5))
        pid = (await one(db, "SELECT payee_id FROM active_payees")).payee_id
        assert pid != gone

    async def test_bad_payee_events_raise(self, h: Harness) -> None:
        mid = IDS.new("mer")
        pid = IDS.new("pye")
        base = {
            "payee_id": pid,
            "vpa_hash": "ab" * 32,
            "vpa_masked": "a***@b",
            "name": "n",
            "replaced_payee_id": None,
        }
        with pytest.raises(ValueError, match="base64"):
            await h.deliver(h.evt("payee.activated", {**base, "vpa_encrypted": "!!notbase64"}, mid))
        with pytest.raises(
            Exception, match="cannot decrypt"
        ):  # wrong AAD: ciphertext for another payee
            import base64

            blob = h.svc.event_encryptor.encrypt(b"x@y", aad=f"payee.vpa:{IDS.new('pye')}")
            await h.deliver(
                h.evt(
                    "payee.activated",
                    {**base, "vpa_encrypted": base64.b64encode(blob).decode()},
                    mid,
                )
            )
        with pytest.raises(ValueError, match="merchant_id"):
            from app.events.handlers import HANDLERS

            ev = h.evt("payee.removed", {"payee_id": pid, "was_active": True}, mid)
            ev2 = ev.model_copy(update={"merchant_id": None})
            await HANDLERS["payee.removed"](h.svc)(None, ev2)  # type: ignore[arg-type]
