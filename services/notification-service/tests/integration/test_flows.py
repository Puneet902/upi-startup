"""Event -> intent -> notification -> email, against real Postgres (RLS on) with a fake directory
and mailer."""

import logging
import re
from datetime import timedelta
from typing import Any

import pytest
from sqlalchemy import insert, select, text

from app import jobs
from app.repo.tables import intents, notifications, send_log
from directupi_common.clock import FakeClock
from directupi_common.db import TenantContext, tenant_session
from directupi_common.ids import RandomIdGenerator
from directupi_common.testing import TemporaryDatabase
from tests.helpers import IDS, T0, Harness

pytestmark = pytest.mark.integration
MID = IDS.new("mer")
OTHER = IDS.new("mer")
PAYEE = "pye_" + MID[4:]


def _team(h: Harness, mid: str = MID) -> dict[str, Any]:
    return {
        r: h.directory.add(mid, r) for r in ("owner", "admin", "developer", "finance", "viewer")
    }


def _to(h: Harness) -> set[str]:
    return {m.to for m in h.mailer.outbox}


def _added(h: Harness, name: str = "Sri Coaching", **extra: Any) -> Any:
    payload = {
        "payee_id": PAYEE,
        "vpa_masked": "sr***@icici",
        "name": name,
        "status": "verified",
        **extra,
    }
    return h.event("payee.added", payload, MID)


def _review(h: Harness, amount: int | None = 45007, reason: str = "ambiguous") -> Any:
    return h.event(
        "match.review_required",
        {
            "case_id": "cas_1",
            "reason": reason,
            "order_id": None,
            "credit_id": None,
            "amount_paise": amount,
        },
        MID,
    )


class TestSecurity:
    async def test_goes_to_owner_and_admins_only_once_per_event(self, h: Harness) -> None:
        team = _team(h)
        event = _added(h, vpa="full.vpa@icici", secret="sk_live_nope")  # unknown fields tolerated
        assert await h.deliver(event)
        assert not await h.deliver(event)  # redelivery: inbox
        await h.settle()
        await h.settle()
        assert _to(h) == {team["owner"].email, team["admin"].email}
        assert len(h.mailer.outbox) == 2
        mail = h.mailer.outbox[0]
        assert "sr***@icici" in mail.text and "Sri Coaching" in mail.text
        assert "full.vpa" not in mail.text + mail.html and "sk_live" not in mail.text + mail.html
        assert mail.unsubscribe_url is None and "Stop these emails" not in mail.text
        # a different event id for the same facts is a different notice; the same id never repeats
        assert await h.deliver(_added(h))
        await h.settle()
        assert len(h.mailer.outbox) == 4

    async def test_same_source_event_never_queues_twice(
        self, h: Harness, db: TemporaryDatabase
    ) -> None:
        _team(h)
        from app.repo import ops

        ctx = TenantContext(MID, False)
        for _ in range(2):
            async with tenant_session(h.svc.sessions, ctx) as s:
                await ops.add_intent(
                    s,
                    h.svc,
                    ctx,
                    template="security_payee_removed",
                    dedupe_key="evt_same",
                    roles=["owner"],
                    variables={
                        "mode_label": "Test mode",
                        "occurred_at": "x",
                        "payee_id": "p",
                        "was_active": False,
                    },
                )
        async with db.admin.connect() as conn:
            assert len((await conn.execute(select(intents))).all()) == 1

    async def test_every_security_event_type(self, h: Harness) -> None:
        _team(h)
        key = IDS.new("mer").replace("mer_", "key_")
        events = [
            h.event(
                "payee.activated", {"payee_id": PAYEE, "vpa_masked": "a***@b", "name": "N"}, MID
            ),
            h.event("payee.removed", {"payee_id": PAYEE, "was_active": True}, MID),
            h.event("apikey.created", {"key_id": key, "kind": "sk"}, MID, livemode=True),
            h.event(
                "apikey.rolled", {"key_id": key, "new_key_id": key, "old_key_valid_until": "t"}, MID
            ),
            h.event("apikey.revoked", {"key_id": key, "reason": "rolled"}, MID),
            h.event(
                "security.two_factor.changed", {"user_id": "usr_x", "change": "passkey_added"}, MID
            ),
            h.event(
                "security.two_factor.changed", {"user_id": "usr_x", "change": "something_new"}, MID
            ),
            h.event("apikey.created", {}, MID),  # sparse payload still renders
        ]
        for e in events:
            assert await h.deliver(e)
        await h.settle()
        await h.settle()
        assert len(h.mailer.outbox) == 2 * len(events)
        subjects = " ".join(m.subject for m in h.mailer.outbox)
        assert "API key" in subjects and "UPI ID" in subjects and "Two-factor" in subjects
        live = [m for m in h.mailer.outbox if "Live mode" in m.text]
        assert live and all(f"…{key[-4:].upper()}" in m.text for m in live)  # key id last4 only
        assert not any(key in m.text + m.html for m in h.mailer.outbox)

    async def test_hostile_payee_name_is_escaped_end_to_end(self, h: Harness) -> None:
        _team(h)
        await h.deliver(_added(h, name="<script>alert(1)</script>{{ 7*7 }}"))
        await h.settle()
        await h.settle()
        mail = h.mailer.outbox[0]
        assert (
            "<script>" not in mail.html and "&lt;script&gt;" in mail.html and "49" not in mail.text
        )

    async def test_sent_even_when_every_preference_is_off_and_rate_limited(
        self, h: Harness, db: TemporaryDatabase
    ) -> None:
        owner = h.directory.add(MID, "owner")
        c = h.client()
        hdr = h.headers(MID, user_id=owner.user_id)
        r = await c.patch(
            "/notification-preferences",
            json={"attention": False, "adapter": False, "webhooks": False},
            headers=hdr,
        )
        assert r.status_code == 200 and r.json()["security"] is True
        async with db.admin.begin() as conn:
            await conn.execute(
                insert(send_log), [{"user_id": owner.user_id, "at": T0} for _ in range(40)]
            )
        await h.deliver(_added(h))
        await h.settle()
        await h.settle()
        assert _to(h) == {owner.email}

    async def test_user_who_left_the_team_is_suppressed_not_emailed(
        self, h: Harness, db: TemporaryDatabase
    ) -> None:
        owner = h.directory.add(MID, "owner")
        await h.deliver(_added(h))
        await h.tick()  # intent expanded, notification queued
        await h.tick()  # (sent in the second pass)
        assert len(h.mailer.outbox) == 1
        h.directory.members[MID].remove(owner)
        await h.deliver(_added(h))
        await h.settle()
        await h.settle()
        assert len(h.mailer.outbox) == 1  # nobody left to tell
        async with db.admin.connect() as conn:
            assert (await conn.execute(select(notifications.c.status))).scalars().all() == ["sent"]


class TestAttentionDigest:
    async def test_three_cases_in_five_minutes_are_one_email(self, h: Harness) -> None:
        team = _team(h)
        await h.deliver(_review(h, 45007))
        await h.advance(minutes=1)
        await h.deliver(_review(h, 100, "late_payment"))
        await h.advance(minutes=1)
        await h.deliver(_review(h, None, "unmatched_credit"))
        await h.advance(minutes=2)
        assert h.mailer.outbox == []  # window still open
        await h.advance(minutes=1, seconds=1)
        assert _to(h) == {team["owner"].email, team["finance"].email}
        assert len(h.mailer.outbox) == 2  # one digest, two recipients
        mail = h.mailer.outbox[0]
        assert "3 new cases" in mail.text and "₹450.07" in mail.text and "₹1.00" in mail.text
        assert "total ₹451.07" in mail.text
        assert mail.unsubscribe_url and "/unsubscribe/" in mail.unsubscribe_url
        assert mail.unsubscribe_url in mail.text and mail.unsubscribe_url in mail.html
        # the next case opens a new window
        await h.deliver(_review(h, 500))
        await h.advance(minutes=5, seconds=1)
        assert len(h.mailer.outbox) == 4

    async def test_modes_batch_separately(self, h: Harness) -> None:
        _team(h)
        await h.deliver(_review(h))
        await h.deliver(
            h.event(
                "match.review_required",
                {"reason": "ambiguous", "amount_paise": 5},
                MID,
                livemode=True,
            )
        )
        await h.advance(minutes=5, seconds=1)
        assert len(h.mailer.outbox) == 4
        assert {("Live mode" in m.text) for m in h.mailer.outbox} == {True, False}

    async def test_long_digest_is_capped_and_odd_amounts_ignored(self, h: Harness) -> None:
        _team(h)
        for i in range(13):
            await h.deliver(_review(h, 100 + i if i % 2 else 12.5))  # type: ignore[arg-type]
        await h.advance(minutes=5, seconds=1)
        assert "...and 3 more." in h.mailer.outbox[0].text

    async def test_preference_off_suppresses_and_rate_limit_applies(
        self, h: Harness, db: TemporaryDatabase
    ) -> None:
        team = _team(h)
        c = h.client()
        await c.patch(
            "/notification-preferences",
            json={"attention": False},
            headers=h.headers(MID, role="finance", user_id=team["finance"].user_id),
        )
        async with db.admin.begin() as conn:
            await conn.execute(
                insert(send_log), [{"user_id": team["owner"].user_id, "at": T0} for _ in range(30)]
            )
        await h.deliver(_review(h))
        await h.advance(minutes=5, seconds=1)
        assert h.mailer.outbox == []  # finance opted out, owner at the hourly limit
        async with db.admin.connect() as conn:
            rows = (
                await conn.execute(select(notifications.c.status, notifications.c.last_error))
            ).all()
        assert sorted((r.status, r.last_error) for r in rows) == [
            ("suppressed", "preference_off"),
            ("suppressed", "rate_limited"),
        ]
        await h.advance(hours=1, minutes=1)  # the limit window passes
        await h.deliver(_review(h))
        await h.advance(minutes=5, seconds=1)
        assert _to(h) == {team["owner"].email}

    async def test_unsubscribe_link_turns_the_category_off(self, h: Harness) -> None:
        team = _team(h)
        await h.deliver(_review(h))
        await h.advance(minutes=5, seconds=1)
        link = next(m for m in h.mailer.outbox if m.to == team["owner"].email).unsubscribe_url
        assert link
        c = h.client()
        r = await c.get(link.replace("https://notify.test", ""))
        assert r.status_code == 200 and r.json() == {
            "status": "unsubscribed",
            "category": "attention",
        }
        prefs = (
            await c.get(
                "/notification-preferences", headers=h.headers(MID, user_id=team["owner"].user_id)
            )
        ).json()
        assert (
            prefs["attention"] is False and prefs["adapter"] is True and prefs["security"] is True
        )
        h.mailer.outbox.clear()
        await h.deliver(_review(h))
        await h.advance(minutes=5, seconds=1)
        assert _to(h) == {team["finance"].email}


class TestAdapter:
    def _degraded(self, h: Harness, conn: str = "con_1") -> Any:
        return h.event(
            "adapter.health.degraded",
            {"connection_id": conn, "adapter": "phonepe", "reason": "timeout"},
            MID,
        )

    def _recovered(self, h: Harness, conn: str = "con_1") -> Any:
        return h.event(
            "adapter.health.recovered", {"connection_id": conn, "adapter": "phonepe"}, MID
        )

    async def test_recovered_within_five_minutes_sends_nothing(self, h: Harness) -> None:
        _team(h)
        await h.deliver(self._degraded(h))
        await h.advance(minutes=4)
        await h.deliver(self._recovered(h))
        await h.advance(minutes=10)
        assert h.mailer.outbox == []

    async def test_still_degraded_after_five_minutes_emails_owner_and_developer_once(
        self, h: Harness
    ) -> None:
        team = _team(h)
        await h.deliver(self._degraded(h))
        await h.advance(minutes=4)
        assert h.mailer.outbox == []
        await h.deliver(self._degraded(h))  # repeated report while open: no new clock
        await h.advance(minutes=1, seconds=1)
        assert _to(h) == {team["owner"].email, team["developer"].email}
        assert "phonepe" in h.mailer.outbox[0].text and "timeout" in h.mailer.outbox[0].text
        await h.deliver(self._degraded(h))
        await h.advance(minutes=30)
        assert len(h.mailer.outbox) == 2
        # recover, then degrade again: a new incident, a new email
        await h.deliver(self._recovered(h))
        h.clock.advance(seconds=5)
        await h.deliver(self._degraded(h))
        await h.advance(minutes=5, seconds=1)
        assert len(h.mailer.outbox) == 4

    async def test_out_of_order_events(self, h: Harness) -> None:
        _team(h)
        degraded = self._degraded(h)
        h.clock.advance(seconds=30)
        await h.deliver(self._recovered(h))  # arrives first
        await h.deliver(degraded)  # older than the recovery: ignored
        await h.advance(minutes=10)
        assert h.mailer.outbox == []
        # a recovery for a connection we never saw degraded is harmless
        await h.deliver(self._recovered(h, "con_2"))
        # an older recovery does not close a newer incident
        await h.deliver(self._degraded(h, "con_3"))
        stale = self._recovered(h, "con_3")
        h.clock.advance(seconds=1)
        await h.deliver(self._degraded(h, "con_4"))
        await h.deliver(stale)  # at == degraded_at of con_3 is not newer: incident stays open
        await h.advance(minutes=6)
        assert len(h.mailer.outbox) >= 2  # owner + developer for con_3 (and con_4 not recovered)


class TestWebhooks:
    async def test_disabled_is_immediate_to_developer_and_owner(self, h: Harness) -> None:
        team = _team(h)
        await h.deliver(
            h.event(
                "webhook.endpoint.disabled",
                {"endpoint_id": "whk_1", "reason": "too many failures"},
                MID,
            )
        )
        await h.deliver(
            h.event("webhook.endpoint.disabled", {"endpoint_id": "whk_2", "reason": 5}, MID)
        )
        await h.settle()
        await h.settle()
        assert _to(h) == {team["developer"].email, team["owner"].email}
        assert len(h.mailer.outbox) == 4 and "too many failures" in h.mailer.outbox[0].text

    async def test_delivery_failures_batch_per_endpoint_per_hour(self, h: Harness) -> None:
        _team(h)
        for endpoint in ("whk_1", "whk_1", "whk_2", "whk_1", "whk_1"):
            await h.deliver(h.event("webhook.delivery.failed", {"endpoint_id": endpoint}, MID))
        await h.deliver(h.event("webhook.delivery.failed", {}, MID))  # no endpoint id
        await h.advance(minutes=59)
        assert h.mailer.outbox == []
        await h.advance(minutes=1, seconds=1)
        assert len(h.mailer.outbox) == 6  # three endpoints x (developer + owner)
        found = [re.search(r"(\d+) webhook deliver", m.text) for m in h.mailer.outbox]
        counts = sorted(f.group(1) for f in found if f is not None)
        assert counts == ["1", "1", "1", "1", "4", "4"]


class TestRetries:
    async def test_directory_down_keeps_it_queued_then_sends(
        self, h: Harness, db: TemporaryDatabase
    ) -> None:
        team = _team(h)
        h.directory.down = True
        await h.deliver(_added(h))
        await h.settle()
        assert h.mailer.outbox == []
        async with db.admin.connect() as conn:
            row = (await conn.execute(select(intents.c.status, intents.c.attempts))).one()
        assert (row.status, row.attempts) == ("queued", 1)
        await h.advance(seconds=30)
        assert h.mailer.outbox == []
        h.directory.down = False
        await h.advance(minutes=1)
        assert _to(h) == {team["owner"].email, team["admin"].email}

    async def test_directory_outage_at_send_time_retries(self, h: Harness) -> None:
        team = _team(h)
        await h.deliver(_added(h))
        await jobs.run_expand(h.svc.sessions, h.clock, h.svc)  # expanded, not yet sent
        h.directory.down = True
        await h.tick()
        assert h.mailer.outbox == []
        h.directory.down = False
        await h.advance(minutes=1, seconds=1)
        assert _to(h) == {team["owner"].email, team["admin"].email}

    async def test_directory_down_for_a_day_gives_up_loudly(
        self, h: Harness, db: TemporaryDatabase, caplog: pytest.LogCaptureFixture
    ) -> None:
        _team(h)
        h.directory.down = True
        await h.deliver(_added(h))
        await h.settle()
        caplog.set_level(logging.ERROR)
        for _ in range(14):
            await h.advance(hours=2)
        async with db.admin.connect() as conn:
            assert (await conn.execute(select(intents.c.status))).scalar_one() == "failed"
        assert "notification intent failed" in caplog.text
        # same for an already-expanded notification whose lookup keeps failing
        h.directory.down = False
        await h.deliver(_added(h))
        await jobs.run_expand(h.svc.sessions, h.clock, h.svc)
        h.directory.down = True
        for _ in range(14):
            await h.advance(hours=2)
        async with db.admin.connect() as conn:
            assert "failed" in (await conn.execute(select(notifications.c.status))).scalars().all()

    async def test_smtp_failure_retries_on_schedule_then_fails(
        self, h: Harness, db: TemporaryDatabase, caplog: pytest.LogCaptureFixture
    ) -> None:
        h.directory.add(MID, "owner")
        h.mailer.fail = True
        await h.deliver(_added(h))
        await h.settle()
        for wait in (
            timedelta(minutes=1),
            timedelta(minutes=5),
            timedelta(minutes=30),
            timedelta(hours=2),
        ):
            async with db.admin.connect() as conn:
                row = (
                    await conn.execute(
                        select(notifications.c.status, notifications.c.next_attempt_at)
                    )
                ).one()
            assert row.status == "queued" and row.next_attempt_at - h.clock.now() == wait
            await h.advance(seconds=wait.total_seconds() - 1)
            assert len(h.mailer.outbox) == 0
            await h.advance(seconds=1)
        async with db.admin.connect() as conn:
            row = (
                await conn.execute(
                    select(
                        notifications.c.status, notifications.c.attempts, notifications.c.last_error
                    )
                )
            ).one()
        assert (row.status, row.attempts) == ("failed", 5) and row.last_error.startswith("smtp:")
        assert any(
            r.levelno == logging.ERROR and "permanently" in r.message for r in caplog.records
        )

    async def test_smtp_recovers_mid_schedule(self, h: Harness) -> None:
        owner = h.directory.add(MID, "owner")
        h.mailer.fail = True
        await h.deliver(_added(h))
        await h.settle()
        h.mailer.fail = False
        await h.advance(minutes=1, seconds=1)
        assert _to(h) == {owner.email}
        await h.advance(hours=3)
        assert len(h.mailer.outbox) == 1  # sent once

    async def test_unrenderable_notification_fails_without_retry(
        self, h: Harness, db: TemporaryDatabase
    ) -> None:
        h.directory.add(MID, "owner")
        await h.deliver(h.event("payee.activated", {"payee_id": PAYEE}, MID))
        async with db.admin.begin() as conn:
            await conn.execute(text("UPDATE notification_intents SET variables = '{}'::jsonb"))
        await h.settle()
        await h.settle()
        async with db.admin.connect() as conn:
            row = (
                await conn.execute(select(notifications.c.status, notifications.c.last_error))
            ).one()
        assert (row.status, row.last_error) == ("failed", "render") and h.mailer.outbox == []

    async def test_crash_after_claim_is_picked_up_after_the_lease(self, h: Harness) -> None:
        owner = h.directory.add(MID, "owner")
        await h.deliver(_added(h))
        await h.tick()
        assert len(h.mailer.outbox) == 1
        # a second notification: claim it, "crash" (do nothing), then the lease expires
        await h.deliver(_added(h))
        await jobs.run_expand(h.svc.sessions, h.clock, h.svc)
        claims = await jobs._claim(h.svc.sessions, h.clock, "send_notification", notifications)
        assert len(claims) == 1
        await h.advance(minutes=6)  # lease (5 min + margin) expired
        assert [m.to for m in h.mailer.outbox] == [owner.email] * 2

    async def test_no_recipients_is_not_an_error(self, h: Harness, db: TemporaryDatabase) -> None:
        await h.deliver(_added(h))
        await h.settle()
        async with db.admin.connect() as conn:
            assert (await conn.execute(select(intents.c.status))).scalar_one() == "expanded"
            assert (await conn.execute(select(notifications))).all() == []


class TestIsolationAndPrivacy:
    async def test_tenants_and_modes_are_isolated(self, h: Harness) -> None:
        a, b = _team(h, MID), _team(h, OTHER)
        await h.deliver(_added(h))
        await h.deliver(h.event("payee.added", {"name": "live one"}, MID, livemode=True))
        await h.settle()
        await h.settle()
        assert a["owner"].email in _to(h) and b["owner"].email not in _to(h)
        for ctx, expected in (
            (TenantContext(MID, False), 2),
            (TenantContext(MID, True), 2),
            (TenantContext(OTHER, False), 0),
            (TenantContext(OTHER, True), 0),
        ):
            async with tenant_session(h.svc.sessions, ctx) as s:
                rows = (
                    await s.execute(select(notifications.c.livemode, notifications.c.merchant_id))
                ).all()
            assert len(rows) == expected
            assert {(r.merchant_id, r.livemode) for r in rows} <= {(ctx.merchant_id, ctx.livemode)}
        async with h.svc.sessions() as s, s.begin():  # no tenant context: nothing visible
            assert (await s.execute(select(notifications))).all() == []
            assert (await s.execute(select(intents))).all() == []

    async def test_no_email_addresses_in_logs_or_tables(
        self, h: Harness, db: TemporaryDatabase, caplog: pytest.LogCaptureFixture
    ) -> None:
        caplog.set_level(logging.DEBUG)
        team = _team(h)
        h.mailer.fail = True
        await h.deliver(_added(h))
        await h.deliver(_review(h))
        await h.advance(minutes=5)
        h.mailer.fail = False
        h.directory.down = True
        await h.advance(minutes=10)
        h.directory.down = False
        await h.advance(hours=3)
        assert h.mailer.outbox
        everything = caplog.text + "".join(str(r.__dict__) for r in caplog.records)
        for person in team.values():
            assert person.email not in everything and person.email.split("@")[0] not in everything
        async with db.admin.connect() as conn:
            dump = str(
                (
                    await conn.execute(
                        text("SELECT variables::text, last_error FROM notifications")
                    )
                ).all()
            )
            dump += str(
                (
                    await conn.execute(
                        text("SELECT variables::text, last_error FROM notification_intents")
                    )
                ).all()
            )
        assert "@example.com" not in dump

    async def test_ids_have_expected_prefixes(self, h: Harness, db: TemporaryDatabase) -> None:
        _team(h)
        await h.deliver(_added(h))
        await h.settle()
        async with db.admin.connect() as conn:
            ntf: list[str] = list((await conn.execute(select(notifications.c.id))).scalars().all())
            assert ntf and all(str(i).startswith("ntf_") for i in ntf)
            nti: list[str] = list((await conn.execute(select(intents.c.id))).scalars().all())
            assert nti and str(nti[0]).startswith("nti_")
        assert isinstance(h.svc.ids, RandomIdGenerator) and isinstance(h.clock, FakeClock)
