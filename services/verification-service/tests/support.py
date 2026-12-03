"""Shared test actions: drive the simulator over the API and read the database as the superuser."""

from datetime import datetime
from typing import Any

from sqlalchemy import Table, select

from app.repo.tables import credits, outbox_table
from directupi_common.testing import TemporaryDatabase
from tests.helpers import IDS, Harness, Order


def new_merchant() -> str:
    return IDS.new("mer")


async def tick(h: Harness, seconds: float) -> None:
    """Move the clock forward, then run every job that is due."""
    h.clock.advance(seconds=seconds)
    await h.run_all()


async def simulate(h: Harness, mid: str, order: Order, scenario: str) -> dict[str, Any]:
    r = await h.client().post(
        "/simulations",
        json={"order_id": order.order_id, "scenario": scenario},
        headers=h.headers(mid),
    )
    assert r.status_code == 202, r.text
    body: dict[str, Any] = r.json()
    return body


async def rows(db: TemporaryDatabase, table: Table) -> list[Any]:
    async with db.admin.connect() as conn:
        return list((await conn.execute(select(table))).all())


async def events(db: TemporaryDatabase, event_type: str | None = None) -> list[dict[str, Any]]:
    """Outbox payloads (payload field of each envelope) in emission order."""
    async with db.admin.connect() as conn:
        stmt = select(outbox_table.c.event_type, outbox_table.c.payload).order_by(
            outbox_table.c.created_at
        )
        found = (await conn.execute(stmt)).all()
    out = [
        {"type": r.event_type, **r.payload["payload"], "_at": r.payload["occurred_at"]}
        for r in found
    ]
    return [e for e in out if event_type is None or e["type"] == event_type]


async def credit_rows(db: TemporaryDatabase) -> list[Any]:
    return await rows(db, credits)


def at(dt: datetime) -> str:
    return dt.isoformat()
