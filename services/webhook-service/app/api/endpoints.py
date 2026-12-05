"""Webhook endpoints, deliveries and the public event log (webhook spec §2, docs/04 §3-4).

Called with API-key tokens through the edge (scopes `webhooks:read|write`, `events:read`); the
dashboard routes with step-up 2FA arrive with M4. Everything is scoped to the token's merchant and
mode in the query AND by RLS; anything else is a 404."""

from collections.abc import Callable, Sequence
from datetime import timedelta
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query
from sqlalchemy import delete, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import Svc, tenant
from app.domain import rules, signing
from app.domain.ssrf import SsrfError
from app.domain.translate import PUBLIC_TYPES, TEST_EVENT_TYPE
from app.repo import ops
from app.repo.tables import deliveries, delivery_queue, endpoints, events
from app.services import Services
from directupi_common.auth import InternalClaims
from directupi_common.clock import to_wire
from directupi_common.db import TenantContext, tenant_session
from directupi_common.errors import ApiError
from directupi_common.ids import is_valid_id
from directupi_common.web import require_scopes

router = APIRouter()
EndpointReader = Annotated[InternalClaims, Depends(require_scopes("webhooks:read"))]
EndpointWriter = Annotated[InternalClaims, Depends(require_scopes("webhooks:write"))]
EventReader = Annotated[InternalClaims, Depends(require_scopes("events:read"))]
Limit = Annotated[int, Query(ge=1, le=100)]
Cursor = Annotated[str | None, Query(max_length=64)]
PREFIXES = frozenset({"we", "whd"})


def _valid(value: str, prefix: str) -> bool:
    return is_valid_id(value, prefix, extra_prefixes=PREFIXES)


def _missing() -> ApiError:
    return ApiError("resource_missing")


def _endpoint_view(row: Any, *, secret: str | None = None, now: Any = None) -> dict[str, Any]:  # noqa: ANN401
    view: dict[str, Any] = {
        "id": row.id,
        "object": "webhook_endpoint",
        "livemode": row.livemode,
        "url": row.url,
        "enabled_events": list(row.enabled_events),
        "description": row.description,
        "status": row.status,
        "disabled_reason": row.disabled_reason,
        "created_at": to_wire(row.created_at),
    }
    if (
        row.previous_secret_expires_at is not None
        and now is not None
        and row.previous_secret_expires_at > now
    ):
        view["previous_secret_expires_at"] = to_wire(row.previous_secret_expires_at)
    if secret is not None:
        view["secret"] = secret  # shown once: create and roll-secret responses only
    return view


def _delivery_view(row: Any) -> dict[str, Any]:  # noqa: ANN401 - Row
    return {
        "id": row.id,
        "object": "webhook_delivery",
        "livemode": row.livemode,
        "endpoint_id": row.endpoint_id,
        "event_id": row.event_id,
        "event_type": row.event_type,
        "status": row.status,
        "attempt": row.attempt,
        "next_attempt_at": to_wire(row.next_attempt_at) if row.next_attempt_at else None,
        "last_status_code": row.last_status_code,
        "last_error": row.last_error,
        "created_at": to_wire(row.created_at),
        "updated_at": to_wire(row.updated_at),
    }


async def _check_url(svc: Services, url: str) -> None:
    try:
        await svc.sender.validate(url)
    except SsrfError as exc:
        raise ApiError(
            "invalid_parameter", f"The URL is not allowed ({exc.reason}).", param="url"
        ) from None


def _check_events(types: list[str]) -> None:
    if not rules.valid_event_types(types):
        raise ApiError(
            "invalid_parameter",
            'enabled_events must be ["*"] or a non-empty list of event types: '
            + ", ".join(PUBLIC_TYPES),
            param="enabled_events",
        )


async def _endpoint(
    db: AsyncSession, ctx: TenantContext, endpoint_id: str, *, lock: bool = False
) -> Any:  # noqa: ANN401
    if not _valid(endpoint_id, "we"):
        raise _missing()
    stmt = select(endpoints).where(
        endpoints.c.id == endpoint_id,
        endpoints.c.merchant_id == ctx.merchant_id,
        endpoints.c.livemode == ctx.livemode,
    )
    row = (await db.execute(stmt.with_for_update() if lock else stmt)).first()
    if row is None:
        raise _missing()
    return row


def _page(
    rows: Sequence[Any], limit: int, view: Callable[[Any], dict[str, Any]], key: str = "id"
) -> dict[str, Any]:
    page = rows[:limit]
    has_more = len(rows) > limit
    return {
        "object": "list",
        "data": [view(r) for r in page],
        "has_more": has_more,
        "next_cursor": getattr(page[-1], key) if has_more else None,
    }


# --- endpoints ---


@router.get("/webhook-endpoints")
async def list_endpoints(
    svc: Svc, claims: EndpointReader, limit: Limit = 10, starting_after: Cursor = None
) -> dict[str, Any]:
    ctx = tenant(claims)
    if starting_after is not None and not _valid(starting_after, "we"):
        raise ApiError("invalid_parameter", param="starting_after")
    stmt = select(endpoints).where(
        endpoints.c.merchant_id == ctx.merchant_id, endpoints.c.livemode == ctx.livemode
    )
    if starting_after is not None:
        stmt = stmt.where(endpoints.c.id < starting_after)
    async with tenant_session(svc.sessions, ctx) as db:
        rows = (await db.execute(stmt.order_by(endpoints.c.id.desc()).limit(limit + 1))).all()
    now = svc.clock.now()
    return _page(rows, limit, lambda r: _endpoint_view(r, now=now))


@router.get("/webhook-endpoints/{endpoint_id}")
async def get_endpoint(endpoint_id: str, svc: Svc, claims: EndpointReader) -> dict[str, Any]:
    ctx = tenant(claims)
    async with tenant_session(svc.sessions, ctx) as db:
        row = await _endpoint(db, ctx, endpoint_id)
    return _endpoint_view(row, now=svc.clock.now())


@router.post("/webhook-endpoints", status_code=201)
async def create_endpoint(
    body: rules.CreateEndpoint, svc: Svc, claims: EndpointWriter
) -> dict[str, Any]:
    ctx = tenant(claims)
    _check_events(body.enabled_events)
    await _check_url(svc, body.url)
    now = svc.clock.now()
    endpoint_id = svc.ids.new("we")
    secret = signing.new_secret()
    async with tenant_session(svc.sessions, ctx) as db:
        await ops.lock_tenant(db, ctx, "endpoints")
        if await ops.count_endpoints(db, ctx) >= rules.MAX_ENDPOINTS:
            raise ApiError(
                "invalid_parameter",
                f"At most {rules.MAX_ENDPOINTS} webhook endpoints are allowed per mode.",
            )
        await db.execute(
            endpoints.insert().values(
                id=endpoint_id,
                merchant_id=ctx.merchant_id,
                livemode=ctx.livemode,
                url=body.url,
                description=body.description,
                enabled_events=body.enabled_events,
                status="enabled",
                secret_encrypted=svc.encrypt_secret(endpoint_id, secret),
                created_at=now,
                updated_at=now,
            )
        )
        row = await _endpoint(db, ctx, endpoint_id)
    return _endpoint_view(row, secret=secret, now=now)


@router.patch("/webhook-endpoints/{endpoint_id}")
async def update_endpoint(
    endpoint_id: str, body: rules.UpdateEndpoint, svc: Svc, claims: EndpointWriter
) -> dict[str, Any]:
    ctx = tenant(claims)
    changes = body.model_dump(exclude_unset=True)
    if any(v is None for k, v in changes.items() if k != "description"):
        raise ApiError("invalid_parameter")
    if "enabled_events" in changes:
        _check_events(changes["enabled_events"])
    if "url" in changes:
        await _check_url(svc, changes["url"])
    now = svc.clock.now()
    values: dict[str, Any] = {
        k: changes[k] for k in ("url", "enabled_events", "description") if k in changes
    }
    async with tenant_session(svc.sessions, ctx) as db:
        row = await _endpoint(db, ctx, endpoint_id, lock=True)
        if "disabled" in changes:
            if changes["disabled"]:
                values |= {"status": "disabled", "disabled_reason": "disabled_by_merchant"}
            else:
                values |= {"status": "enabled", "disabled_reason": None, "failing_since": None}
        if values:
            await db.execute(
                update(endpoints).where(endpoints.c.id == row.id).values(**values, updated_at=now)
            )
        row = await _endpoint(db, ctx, endpoint_id)
    return _endpoint_view(row, now=now)


@router.delete("/webhook-endpoints/{endpoint_id}")
async def delete_endpoint(endpoint_id: str, svc: Svc, claims: EndpointWriter) -> dict[str, Any]:
    ctx = tenant(claims)
    async with tenant_session(svc.sessions, ctx) as db:
        row = await _endpoint(db, ctx, endpoint_id, lock=True)
        await db.execute(delete(delivery_queue).where(delivery_queue.c.endpoint_id == row.id))
        await db.execute(delete(deliveries).where(deliveries.c.endpoint_id == row.id))
        await db.execute(delete(endpoints).where(endpoints.c.id == row.id))
    return {"id": endpoint_id, "object": "webhook_endpoint", "deleted": True}


@router.post("/webhook-endpoints/{endpoint_id}/roll-secret")
async def roll_secret(endpoint_id: str, svc: Svc, claims: EndpointWriter) -> dict[str, Any]:
    ctx = tenant(claims)
    now = svc.clock.now()
    secret = signing.new_secret()
    async with tenant_session(svc.sessions, ctx) as db:
        row = await _endpoint(db, ctx, endpoint_id, lock=True)
        await db.execute(
            update(endpoints)
            .where(endpoints.c.id == row.id)
            .values(
                secret_encrypted=svc.encrypt_secret(row.id, secret),
                previous_secret_encrypted=row.secret_encrypted,
                previous_secret_expires_at=now + timedelta(hours=rules.SECRET_GRACE_HOURS),
                updated_at=now,
            )
        )
        row = await _endpoint(db, ctx, endpoint_id)
    return _endpoint_view(row, secret=secret, now=now)


@router.post("/webhook-endpoints/{endpoint_id}/test")
async def test_endpoint(endpoint_id: str, svc: Svc, claims: EndpointWriter) -> dict[str, Any]:
    """Queue one synthetic `webhook_endpoint.test` event (not stored in /events, never retried)."""
    ctx = tenant(claims)
    now = svc.clock.now()
    event_id = svc.ids.new("evt")
    payload = {
        "id": event_id,
        "object": "event",
        "type": TEST_EVENT_TYPE,
        "created": to_wire(now),
        "livemode": ctx.livemode,
        "api_version": "2026-12-01",
        "data": {"object": {"object": "webhook_endpoint", "id": endpoint_id}},
    }
    async with tenant_session(svc.sessions, ctx) as db:
        row = await _endpoint(db, ctx, endpoint_id)
        delivery_id = await ops.add_delivery(
            db,
            svc,
            ctx,
            endpoint_id=row.id,
            event_id=event_id,
            event_type=TEST_EVENT_TYPE,
            payload=payload,
        )
        delivery = (
            await db.execute(select(deliveries).where(deliveries.c.id == delivery_id))
        ).one()
    return _delivery_view(delivery)


# --- deliveries ---


@router.get("/deliveries")
async def list_deliveries(
    svc: Svc,
    claims: EndpointReader,
    limit: Limit = 10,
    starting_after: Cursor = None,
    endpoint_id: Annotated[str | None, Query(max_length=64)] = None,
    status: Annotated[str | None, Query(pattern="^(pending|delivering|succeeded|failed)$")] = None,
    event_id: Annotated[str | None, Query(max_length=64)] = None,
) -> dict[str, Any]:
    ctx = tenant(claims)
    if starting_after is not None and not _valid(starting_after, "whd"):
        raise ApiError("invalid_parameter", param="starting_after")
    if endpoint_id is not None and not _valid(endpoint_id, "we"):
        raise ApiError("invalid_parameter", param="endpoint_id")
    stmt = select(deliveries).where(
        deliveries.c.merchant_id == ctx.merchant_id, deliveries.c.livemode == ctx.livemode
    )
    if endpoint_id is not None:
        stmt = stmt.where(deliveries.c.endpoint_id == endpoint_id)
    if status is not None:
        stmt = stmt.where(deliveries.c.status == status)
    if event_id is not None:
        stmt = stmt.where(deliveries.c.event_id == event_id)
    if starting_after is not None:
        stmt = stmt.where(deliveries.c.id < starting_after)
    async with tenant_session(svc.sessions, ctx) as db:
        rows = (await db.execute(stmt.order_by(deliveries.c.id.desc()).limit(limit + 1))).all()
    return _page(rows, limit, _delivery_view)


@router.post("/deliveries/{delivery_id}/replay")
async def replay_delivery(delivery_id: str, svc: Svc, claims: EndpointWriter) -> dict[str, Any]:
    """A fresh attempt now (and a fresh retry schedule) for the same event id."""
    ctx = tenant(claims)
    if not _valid(delivery_id, "whd"):
        raise _missing()
    now = svc.clock.now()
    async with tenant_session(svc.sessions, ctx) as db:
        row = (
            await db.execute(
                select(deliveries)
                .where(
                    deliveries.c.id == delivery_id,
                    deliveries.c.merchant_id == ctx.merchant_id,
                    deliveries.c.livemode == ctx.livemode,
                )
                .with_for_update()
            )
        ).first()
        if row is None:
            raise _missing()
        if row.status in ("failed", "succeeded"):
            await db.execute(
                update(deliveries)
                .where(deliveries.c.id == row.id)
                .values(
                    status="pending",
                    attempt=0,
                    next_attempt_at=now,
                    lease_until=None,
                    last_error=None,
                    updated_at=now,
                )
            )
            await ops.enqueue(db, ctx, row.id, row.endpoint_id, now)
        elif row.status == "pending":
            await db.execute(
                update(deliveries)
                .where(deliveries.c.id == row.id)
                .values(next_attempt_at=now, updated_at=now)
            )
            await ops.enqueue(db, ctx, row.id, row.endpoint_id, now)
        row = (await db.execute(select(deliveries).where(deliveries.c.id == row.id))).one()
    return _delivery_view(row)


# --- public events ---


@router.get("/events")
async def list_events(
    svc: Svc,
    claims: EventReader,
    limit: Limit = 10,
    starting_after: Cursor = None,
    type: Annotated[str | None, Query(max_length=64)] = None,
) -> dict[str, Any]:
    ctx = tenant(claims)
    if starting_after is not None and not is_valid_id(starting_after, "evt"):
        raise ApiError("invalid_parameter", param="starting_after")
    if type is not None and type not in PUBLIC_TYPES:
        raise ApiError("invalid_parameter", param="type")
    cutoff = svc.clock.now() - timedelta(days=rules.EVENT_RETENTION_DAYS)
    stmt = select(events).where(
        events.c.merchant_id == ctx.merchant_id,
        events.c.livemode == ctx.livemode,
        events.c.stored_at >= cutoff,
    )
    if type is not None:
        stmt = stmt.where(events.c.type == type)
    if starting_after is not None:
        stmt = stmt.where(events.c.id < starting_after)
    async with tenant_session(svc.sessions, ctx) as db:
        rows = (await db.execute(stmt.order_by(events.c.id.desc()).limit(limit + 1))).all()
    page = rows[:limit]
    has_more = len(rows) > limit
    return {
        "object": "list",
        "data": [r.envelope for r in page],
        "has_more": has_more,
        "next_cursor": page[-1].id if has_more else None,
    }


@router.get("/events/{event_id}")
async def get_event(event_id: str, svc: Svc, claims: EventReader) -> dict[str, Any]:
    ctx = tenant(claims)
    if not is_valid_id(event_id, "evt"):
        raise _missing()
    cutoff = svc.clock.now() - timedelta(days=rules.EVENT_RETENTION_DAYS)
    async with tenant_session(svc.sessions, ctx) as db:
        row = (
            await db.execute(
                select(events).where(
                    events.c.id == event_id,
                    events.c.merchant_id == ctx.merchant_id,
                    events.c.livemode == ctx.livemode,
                    events.c.stored_at >= cutoff,
                )
            )
        ).first()
    if row is None:
        raise _missing()
    envelope: dict[str, Any] = row.envelope
    return envelope
