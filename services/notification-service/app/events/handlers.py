"""Consumed events. Each runs once per event (inbox) inside the event's tenant transaction and only
queues work (intents, batch items, scheduled checks): nothing here talks to the network, so an
outage elsewhere can never lose or duplicate a notice. Payloads are read tolerantly (unknown fields
ignored) and only a few non-secret fields are copied into template variables."""

import logging
from collections.abc import Callable
from typing import Any

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.domain.render import ist_display
from app.repo import ops
from app.repo.tables import adapter_incidents
from app.services import Services
from directupi_common.db import TenantContext
from directupi_common.events import EventEnvelope
from directupi_common.inbox import Handler
from directupi_common.scheduler import cancel, schedule

log = logging.getLogger(__name__)
SECURITY_ROLES = ("owner", "admin")
MAX_KEY_ID = 64
TWO_FACTOR_LABELS = {
    "totp_enabled": "authenticator app turned on",
    "totp_removed": "authenticator app removed",
    "passkey_added": "passkey added",
    "passkey_removed": "passkey removed",
    "recovery_codes_regenerated": "recovery codes regenerated",
}


def _text(payload: dict[str, Any], key: str, default: str = "unknown") -> str:
    value = payload.get(key)
    return value if isinstance(value, str) and value else default


def _last4(identifier: str) -> str:
    return f"…{identifier[-4:]}"


def _ctx(event: EventEnvelope) -> TenantContext | None:
    if event.merchant_id is None:
        log.warning("event without a merchant", extra={"event_type": event.event_type})
        return None
    return TenantContext(event.merchant_id, event.livemode)


def base_variables(event: EventEnvelope) -> dict[str, Any]:
    return {
        "mode_label": "Live mode" if event.livemode else "Test mode",
        "occurred_at": ist_display(event.occurred_at),
    }


def _security(
    template: str, build: Callable[[dict[str, Any]], dict[str, Any]]
) -> Callable[[Services], Handler]:
    """Immediate notice to owner + admins, one per source event."""

    def factory(svc: Services) -> Handler:
        async def handle(db: AsyncSession, event: EventEnvelope) -> None:
            ctx = _ctx(event)
            if ctx is None:
                return
            await ops.add_intent(
                db,
                svc,
                ctx,
                template=template,
                dedupe_key=event.event_id,
                roles=SECURITY_ROLES,
                variables={**base_variables(event), **build(event.payload)},
            )

        return handle

    return factory


def _payee_added(p: dict[str, Any]) -> dict[str, Any]:
    return {
        "payee_name": _text(p, "name"),
        "vpa_masked": _text(p, "vpa_masked"),  # masked only, never a full VPA
        "status": _text(p, "status").replace("_", " "),
    }


def _payee_activated(p: dict[str, Any]) -> dict[str, Any]:
    return {"payee_name": _text(p, "name"), "vpa_masked": _text(p, "vpa_masked")}


def _payee_removed(p: dict[str, Any]) -> dict[str, Any]:
    return {"payee_id": _text(p, "payee_id"), "was_active": p.get("was_active") is True}


def _apikey_created(p: dict[str, Any]) -> dict[str, Any]:
    return {"kind": _text(p, "kind"), "key_last4": _last4(_text(p, "key_id"))}


def _apikey_rolled(p: dict[str, Any]) -> dict[str, Any]:
    return {
        "key_last4": _last4(_text(p, "key_id")),
        "new_key_last4": _last4(_text(p, "new_key_id")),
        "old_key_valid_until": _text(p, "old_key_valid_until"),
    }


def _apikey_revoked(p: dict[str, Any]) -> dict[str, Any]:
    return {"key_last4": _last4(_text(p, "key_id")), "reason": _text(p, "reason")}


def _two_factor(p: dict[str, Any]) -> dict[str, Any]:
    change = _text(p, "change")
    return {"change_label": TWO_FACTOR_LABELS.get(change, change.replace("_", " "))}


def on_review_required(svc: Services) -> Handler:
    async def handle(db: AsyncSession, event: EventEnvelope) -> None:
        ctx = _ctx(event)
        if ctx is None:
            return
        amount = event.payload.get("amount_paise")
        await ops.add_batch_item(
            db,
            svc,
            ctx,
            batch_key="attention",
            event_id=event.event_id,
            item={
                "reason": _text(event.payload, "reason"),
                "amount_paise": amount if type(amount) is int and amount > 0 else None,
            },
            window=ops.ATTENTION_WINDOW,
        )

    return handle


def on_delivery_failed(svc: Services) -> Handler:
    async def handle(db: AsyncSession, event: EventEnvelope) -> None:
        ctx = _ctx(event)
        if ctx is None:
            return
        endpoint = _text(event.payload, "endpoint_id")[: ops.MAX_ENDPOINT_ID]
        await ops.add_batch_item(
            db,
            svc,
            ctx,
            batch_key=f"webhooks:{endpoint}",
            event_id=event.event_id,
            item={"endpoint_id": endpoint},
            window=ops.WEBHOOK_WINDOW,
        )

    return handle


def on_endpoint_disabled(svc: Services) -> Handler:
    async def handle(db: AsyncSession, event: EventEnvelope) -> None:
        ctx = _ctx(event)
        if ctx is None:
            return
        reason = event.payload.get("reason")
        await ops.add_intent(
            db,
            svc,
            ctx,
            template="webhook_endpoint_disabled",
            dedupe_key=event.event_id,
            roles=("developer", "owner"),
            variables={
                **base_variables(event),
                "endpoint_id": _text(event.payload, "endpoint_id"),
                "reason": reason if isinstance(reason, str) else "",
            },
        )

    return handle


def on_adapter_degraded(svc: Services) -> Handler:
    """Open an incident and check again in 5 minutes; a recovery before then cancels the check."""

    async def handle(db: AsyncSession, event: EventEnvelope) -> None:
        ctx = _ctx(event)
        if ctx is None:
            return
        connection = _text(event.payload, "connection_id")
        row = (
            await db.execute(
                select(adapter_incidents).where(
                    adapter_incidents.c.merchant_id == ctx.merchant_id,
                    adapter_incidents.c.livemode == ctx.livemode,
                    adapter_incidents.c.connection_id == connection,
                )
            )
        ).first()
        if row is not None and (row.recovered_at is None or event.occurred_at <= row.recovered_at):
            return  # already open, or older than a recovery we have seen
        values = {
            "adapter": _text(event.payload, "adapter"),
            "reason": _text(event.payload, "reason"),
            "degraded_event_id": event.event_id,
            "degraded_at": event.occurred_at,
            "recovered_at": None,
            "notified_at": None,
        }
        stmt = insert(adapter_incidents).values(
            merchant_id=ctx.merchant_id, livemode=ctx.livemode, connection_id=connection, **values
        )
        await db.execute(
            stmt.on_conflict_do_update(
                index_elements=["merchant_id", "livemode", "connection_id"], set_=values
            )
        )
        await schedule(
            db,
            ops.ADAPTER,
            ctx,
            ops.batch_ref(ctx, connection),
            svc.clock.now() + ops.ADAPTER_GRACE,
        )

    return handle


def on_adapter_recovered(svc: Services) -> Handler:
    async def handle(db: AsyncSession, event: EventEnvelope) -> None:
        ctx = _ctx(event)
        if ctx is None:
            return
        connection = _text(event.payload, "connection_id")
        stmt = insert(adapter_incidents).values(
            merchant_id=ctx.merchant_id,
            livemode=ctx.livemode,
            connection_id=connection,
            adapter=_text(event.payload, "adapter"),
            reason="recovered",
            degraded_event_id=event.event_id,
            degraded_at=event.occurred_at,
            recovered_at=event.occurred_at,
        )
        # A recovery older than the incident we hold (out-of-order delivery) changes nothing.
        await db.execute(
            stmt.on_conflict_do_update(
                index_elements=["merchant_id", "livemode", "connection_id"],
                set_={"recovered_at": event.occurred_at},
                where=(adapter_incidents.c.degraded_at < event.occurred_at)
                & (adapter_incidents.c.recovered_at.is_(None)),
            )
        )
        await cancel(db, ops.ADAPTER, ops.batch_ref(ctx, connection))

    return handle


HANDLERS: dict[str, Callable[[Services], Handler]] = {
    "payee.added": _security("security_payee_added", _payee_added),
    "payee.activated": _security("security_payee_activated", _payee_activated),
    "payee.removed": _security("security_payee_removed", _payee_removed),
    "apikey.created": _security("security_apikey_created", _apikey_created),
    "apikey.rolled": _security("security_apikey_rolled", _apikey_rolled),
    "apikey.revoked": _security("security_apikey_revoked", _apikey_revoked),
    "security.two_factor.changed": _security("security_two_factor_changed", _two_factor),
    "match.review_required": on_review_required,
    "adapter.health.degraded": on_adapter_degraded,
    "adapter.health.recovered": on_adapter_recovered,
    "webhook.endpoint.disabled": on_endpoint_disabled,
    "webhook.delivery.failed": on_delivery_failed,
}
