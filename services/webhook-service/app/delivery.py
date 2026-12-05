"""The delivery loop. No database transaction is ever open during an HTTP call.

tick(): claim due rows from the routing queue (FOR UPDATE SKIP LOCKED, lease them, commit), then
start one background task per row. Each task (1) in a tenant transaction loads the delivery,
endpoint and event and marks the delivery `delivering`, commits; (2) sends; (3) in a new tenant
transaction records the outcome (success, retry with jitter, or `failed` + alert) and updates the
endpoint's failure streak. Caps: 50 deliveries in flight, 5 per endpoint, so a slow merchant cannot
starve the others (a row we may not start yet is simply not claimed). A crash leaves a lease that
expires, and the row is claimed again.
"""

import asyncio
import json
import logging
from collections import Counter
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import delete, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.adapters.http import SendResult
from app.domain import retry, signing
from app.domain.translate import TEST_EVENT_TYPE
from app.repo.tables import deliveries, delivery_queue, endpoints, events
from app.services import Services
from directupi_common.clock import Clock, to_wire
from directupi_common.db import TenantContext, tenant_session, worker_session
from directupi_common.outbox import add_event

log = logging.getLogger(__name__)
GLOBAL_CAP = 50
ENDPOINT_CAP = 5
LEASE = timedelta(seconds=60)
CLAIM_SCAN = 200


@dataclass(frozen=True, slots=True)
class Claimed:
    delivery_id: str
    endpoint_id: str
    ctx: TenantContext


@dataclass(frozen=True, slots=True)
class Prepared:
    url: str
    body: bytes
    event_id: str
    secrets_new_first: list[str]


class DeliveryEngine:
    def __init__(
        self,
        svc: Services,
        *,
        global_cap: int = GLOBAL_CAP,
        endpoint_cap: int = ENDPOINT_CAP,
        lease: timedelta = LEASE,
    ) -> None:
        self._svc = svc
        self._global_cap = global_cap
        self._endpoint_cap = endpoint_cap
        self._lease = lease
        self._tasks: set[asyncio.Task[None]] = set()
        self._by_endpoint: Counter[str] = Counter()

    @property
    def in_flight(self) -> int:
        return len(self._tasks)

    async def drain(self) -> None:
        """Wait for everything started so far (tests, graceful shutdown)."""
        while self._tasks:
            await asyncio.gather(*list(self._tasks), return_exceptions=True)

    async def cancel_all(self) -> None:
        for task in list(self._tasks):
            task.cancel()
        await self.drain()

    async def tick(self) -> int:
        """Claim what is due and start it. Returns how many deliveries were started."""
        free = self._global_cap - len(self._tasks)
        if free <= 0:
            return 0
        claimed = await self._claim(free)
        for item in claimed:
            self._by_endpoint[item.endpoint_id] += 1
            task = asyncio.create_task(self._guard(item))
            self._tasks.add(task)
            task.add_done_callback(self._tasks.discard)
        return len(claimed)

    async def _claim(self, free: int) -> list[Claimed]:
        now = self._svc.clock.now()
        chosen: list[Claimed] = []
        taken: Counter[str] = Counter()
        async with worker_session(self._svc.sessions) as session:
            rows = (
                await session.execute(
                    select(
                        delivery_queue.c.delivery_id,
                        delivery_queue.c.endpoint_id,
                        delivery_queue.c.merchant_id,
                        delivery_queue.c.livemode,
                    )
                    .where(
                        delivery_queue.c.due_at <= now,
                        (delivery_queue.c.lease_until.is_(None))
                        | (delivery_queue.c.lease_until <= now),
                    )
                    .order_by(delivery_queue.c.due_at)
                    .limit(CLAIM_SCAN)
                    .with_for_update(skip_locked=True)
                )
            ).all()
            for row in rows:
                if len(chosen) >= free:
                    break
                busy = self._by_endpoint[row.endpoint_id] + taken[row.endpoint_id]
                if busy >= self._endpoint_cap:
                    continue
                taken[row.endpoint_id] += 1
                chosen.append(
                    Claimed(
                        row.delivery_id,
                        row.endpoint_id,
                        TenantContext(row.merchant_id, row.livemode),
                    )
                )
            if chosen:
                await session.execute(
                    update(delivery_queue)
                    .where(delivery_queue.c.delivery_id.in_([c.delivery_id for c in chosen]))
                    .values(lease_until=now + self._lease)
                )
        return chosen

    async def _guard(self, item: Claimed) -> None:
        try:
            await self._run(item)
        except Exception as exc:  # the lease expires and the row is claimed again
            log.error(
                "delivery task failed",
                extra={"delivery_id": item.delivery_id, "error": type(exc).__name__},
            )
        finally:
            self._by_endpoint[item.endpoint_id] -= 1
            if self._by_endpoint[item.endpoint_id] <= 0:
                del self._by_endpoint[item.endpoint_id]

    # --- one delivery ---

    async def _run(self, item: Claimed) -> None:
        prepared = await self._prepare(item)
        if prepared is None:
            return
        timestamp = int(self._svc.clock.now().timestamp())
        headers = {
            "Content-Type": "application/json",
            "DirectUPI-Signature": signing.signature_header(
                prepared.secrets_new_first, timestamp, prepared.body
            ),
            "DirectUPI-Event-Id": prepared.event_id,
            "DirectUPI-Delivery-Id": item.delivery_id,
        }
        try:
            result = await self._svc.sender.send(prepared.url, prepared.body, headers)
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # an unexpected sender bug is a failed attempt, not a crash
            result = SendResult(None, f"internal:{type(exc).__name__}")
        await self._record(item, result)

    async def _finish(
        self, db: AsyncSession, item: Claimed, *, status: str, error: str, now: datetime
    ) -> None:
        await db.execute(
            update(deliveries)
            .where(deliveries.c.id == item.delivery_id)
            .values(
                status=status,
                last_error=error,
                next_attempt_at=None,
                lease_until=None,
                updated_at=now,
            )
        )
        await db.execute(
            delete(delivery_queue).where(delivery_queue.c.delivery_id == item.delivery_id)
        )

    async def _prepare(self, item: Claimed) -> Prepared | None:
        svc = self._svc
        now = svc.clock.now()
        async with tenant_session(svc.sessions, item.ctx) as db:
            delivery = (
                await db.execute(
                    select(deliveries).where(deliveries.c.id == item.delivery_id).with_for_update()
                )
            ).first()
            if delivery is None or delivery.status not in ("pending", "delivering"):
                await db.execute(
                    delete(delivery_queue).where(delivery_queue.c.delivery_id == item.delivery_id)
                )
                return None
            endpoint = (
                await db.execute(select(endpoints).where(endpoints.c.id == delivery.endpoint_id))
            ).first()
            if endpoint is None or endpoint.status != "enabled":
                reason = "endpoint_missing" if endpoint is None else "endpoint_disabled"
                await self._finish(db, item, status="failed", error=reason, now=now)
                return None
            body_obj: dict[str, Any] | None = delivery.payload
            if body_obj is None:
                body_obj = (
                    await db.execute(
                        select(events.c.envelope).where(events.c.id == delivery.event_id)
                    )
                ).scalar_one_or_none()
            if body_obj is None:
                await self._finish(db, item, status="failed", error="event_expired", now=now)
                return None
            signing_secrets = [svc.decrypt_secret(endpoint.id, endpoint.secret_encrypted)]
            if (
                endpoint.previous_secret_encrypted is not None
                and endpoint.previous_secret_expires_at is not None
                and endpoint.previous_secret_expires_at > now
            ):
                signing_secrets.append(
                    svc.decrypt_secret(endpoint.id, endpoint.previous_secret_encrypted)
                )
            await db.execute(
                update(deliveries)
                .where(deliveries.c.id == item.delivery_id)
                .values(status="delivering", lease_until=now + self._lease, updated_at=now)
            )
            return Prepared(
                url=endpoint.url,
                body=json.dumps(body_obj, separators=(",", ":"), ensure_ascii=False).encode(),
                event_id=delivery.event_id,
                secrets_new_first=signing_secrets,
            )

    async def _record(self, item: Claimed, result: SendResult) -> None:
        svc = self._svc
        now = svc.clock.now()
        async with tenant_session(svc.sessions, item.ctx) as db:
            delivery = (
                await db.execute(
                    select(deliveries).where(deliveries.c.id == item.delivery_id).with_for_update()
                )
            ).first()
            if delivery is None:  # endpoint (and its deliveries) deleted while we were sending
                await db.execute(
                    delete(delivery_queue).where(delivery_queue.c.delivery_id == item.delivery_id)
                )
                return
            endpoint = (
                await db.execute(
                    select(endpoints)
                    .where(endpoints.c.id == delivery.endpoint_id)
                    .with_for_update()
                )
            ).first()
            is_test = delivery.event_type == TEST_EVENT_TYPE
            attempt = delivery.attempt + 1
            base = {
                "attempt": attempt,
                "last_status_code": result.status_code,
                "updated_at": now,
                "lease_until": None,
            }
            if result.ok:
                await db.execute(
                    update(deliveries)
                    .where(deliveries.c.id == item.delivery_id)
                    .values(**base, status="succeeded", last_error=None, next_attempt_at=None)
                )
                await db.execute(
                    delete(delivery_queue).where(delivery_queue.c.delivery_id == item.delivery_id)
                )
                if endpoint is not None and endpoint.failing_since is not None:
                    await db.execute(
                        update(endpoints)
                        .where(endpoints.c.id == endpoint.id)
                        .values(failing_since=None, updated_at=now)
                    )
                return
            error = result.error or "unknown"
            wait = None if is_test else retry.delay_after(attempt, svc.rng)
            if wait is not None:
                due = now + wait
                await db.execute(
                    update(deliveries)
                    .where(deliveries.c.id == item.delivery_id)
                    .values(**base, status="pending", last_error=error, next_attempt_at=due)
                )
                await db.execute(
                    update(delivery_queue)
                    .where(delivery_queue.c.delivery_id == item.delivery_id)
                    .values(due_at=due, lease_until=None)
                )
            else:
                await db.execute(
                    update(deliveries)
                    .where(deliveries.c.id == item.delivery_id)
                    .values(**base, status="failed", last_error=error, next_attempt_at=None)
                )
                await db.execute(
                    delete(delivery_queue).where(delivery_queue.c.delivery_id == item.delivery_id)
                )
                if not is_test:
                    await add_event(
                        db,
                        svc.event(
                            "webhook.delivery.failed",
                            {
                                "merchant_id": item.ctx.merchant_id,
                                "endpoint_id": delivery.endpoint_id,
                                "delivery_id": delivery.id,
                                "event_id": delivery.event_id,
                                "type": delivery.event_type,
                                "attempts": attempt,
                            },
                            merchant_id=item.ctx.merchant_id,
                            livemode=item.ctx.livemode,
                        ),
                    )
            if endpoint is None or is_test:
                return
            since = endpoint.failing_since or now
            values: dict[str, Any] = {}
            if endpoint.failing_since is None:
                values["failing_since"] = now
            if endpoint.status == "enabled" and now - since >= retry.AUTO_DISABLE_AFTER:
                values |= {"status": "disabled", "disabled_reason": "consecutive_failures"}
                await add_event(
                    db,
                    svc.event(
                        "webhook.endpoint.disabled",
                        {
                            "merchant_id": item.ctx.merchant_id,
                            "endpoint_id": endpoint.id,
                            "reason": "consecutive_failures",
                            "failing_since": to_wire(since),
                        },
                        merchant_id=item.ctx.merchant_id,
                        livemode=item.ctx.livemode,
                    ),
                )
            if values:
                await db.execute(
                    update(endpoints)
                    .where(endpoints.c.id == endpoint.id)
                    .values(**values, updated_at=now)
                )


def periodic_job(
    engine: DeliveryEngine,
) -> Callable[[async_sessionmaker[AsyncSession], Clock], Awaitable[int]]:
    async def job(factory: async_sessionmaker[AsyncSession], clock: Clock) -> int:
        return await engine.tick()

    return job
