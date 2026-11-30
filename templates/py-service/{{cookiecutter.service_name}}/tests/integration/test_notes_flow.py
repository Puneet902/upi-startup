"""The M0 exit flow without the network hops: API write -> outbox -> relay -> consumer -> inbox ->
effect, with RLS active (runtime role is NOSUPERUSER NOBYPASSRLS)."""

import json
from dataclasses import dataclass, field

import httpx
import pytest
from alembic import command
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncConnection

from app.events.handlers import on_note_created
from app.main import build_app
from app.repo.migrations import alembic_config
from app.repo.tables import metadata
from directupi_common.consumer import Outcome, handle_message
from directupi_common.db import make_sessionmaker
from directupi_common.ids import RandomIdGenerator
from directupi_common.outbox import OutboxRelay
from directupi_common.testing import TemporaryDatabase
from tests.helpers import auth, make_settings

pytestmark = pytest.mark.integration
outbox = metadata.tables["outbox"]
IDS = RandomIdGenerator()
MER_A, MER_B = IDS.new("mer"), IDS.new("mer")


class Recorder:
    def __init__(self) -> None:
        self.sent: list[tuple[str, bytes, str]] = []

    async def publish(self, subject: str, data: bytes, msg_id: str) -> None:
        self.sent.append((subject, data, msg_id))


@dataclass
class _Meta:
    num_delivered: int = 1


@dataclass
class Msg:
    data: bytes
    metadata: _Meta = field(default_factory=_Meta)
    acked: bool = False

    async def ack(self) -> None:
        self.acked = True

    async def nak(self, delay: float | None = None) -> None:
        raise AssertionError("unexpected nak")


async def _no_dlq(data: bytes, reason: str) -> None:
    raise AssertionError(f"unexpected dead letter: {reason}")


def _client(db: TemporaryDatabase) -> httpx.AsyncClient:
    app = build_app(make_settings(db.app_url.render_as_string(hide_password=False)))
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://svc")


async def test_write_publish_consume_round_trip(db: TemporaryDatabase) -> None:
    async with _client(db) as client:
        headers = auth(MER_A)
        created = await client.post("/v1/notes", json={"text": "  hello   world "}, headers=headers)
        assert created.status_code == 201, created.text
        note = created.json()
        assert note["text"] == "hello world"

        replay = await client.post("/v1/notes", json={"text": "  hello   world "}, headers=headers)
        assert replay.status_code == 201 and replay.json() == note  # idempotent replay
        reused = await client.post("/v1/notes", json={"text": "other"}, headers=headers)
        assert reused.status_code == 422

        got = await client.get(f"/v1/notes/{note['id']}", headers=auth(MER_A))
        assert got.json()["event_processed"] is False

        # RLS + tenant filter: other merchant and other mode see nothing.
        assert (await client.get(f"/v1/notes/{note['id']}", headers=auth(MER_B))).status_code == 404
        live = auth(MER_A, livemode=True)
        assert (await client.get(f"/v1/notes/{note['id']}", headers=live)).status_code == 404

        # Exactly one outbox row for the two identical POSTs.
        async with db.admin.connect() as conn:
            assert (await conn.execute(select(func.count()).select_from(outbox))).scalar_one() == 1

        recorder = Recorder()
        assert await OutboxRelay(make_sessionmaker(db.app), recorder).run_once() == 1
        subject, data, msg_id = recorder.sent[0]
        assert subject.startswith("test.") and subject.endswith(".note_created")
        assert json.loads(data)["payload"] == {"note_id": note["id"]}

        factory = make_sessionmaker(db.app)
        first, again = Msg(data), Msg(data, _Meta(2))

        async def deliver(msg: Msg) -> Outcome:
            return await handle_message(
                msg, factory=factory, handler=on_note_created, dead_letter=_no_dlq
            )

        assert await deliver(first) is Outcome.PROCESSED
        assert await deliver(again) is Outcome.DUPLICATE
        assert first.acked and again.acked

        got = await client.get(f"/v1/notes/{note['id']}", headers=auth(MER_A))
        assert got.json()["event_processed"] is True


@pytest.mark.parametrize(
    ("body", "code"),
    [
        ({"text": ""}, "invalid_parameter"),
        ({"text": "x", "x": 1}, "unknown_field"),
        ({"text": "   "}, "invalid_parameter"),
    ],
)
async def test_rejects_bad_input(db: TemporaryDatabase, body: dict[str, object], code: str) -> None:
    async with _client(db) as client:
        r = await client.post("/v1/notes", json=body, headers=auth(MER_A))
    assert r.status_code == 400
    assert r.json()["error"]["code"] == code


async def test_auth_failures(db: TemporaryDatabase) -> None:
    async with _client(db) as client:
        assert (await client.post("/v1/notes", json={"text": "x"})).status_code == 401
        read_only = auth(MER_A, scopes=["notes:read"])
        assert (
            await client.post("/v1/notes", json={"text": "x"}, headers=read_only)
        ).status_code == 403
        no_tenant = auth(None)
        assert (
            await client.post("/v1/notes", json={"text": "x"}, headers=no_tenant)
        ).status_code == 403
        missing_key = {k: v for k, v in auth(MER_A).items() if k != "Idempotency-Key"}
        r = await client.post("/v1/notes", json={"text": "x"}, headers=missing_key)
        assert r.json()["error"]["code"] == "idempotency_key_missing"
        assert (await client.get("/v1/notes/not-an-id", headers=auth(MER_A))).status_code == 404


async def test_readyz_checks_db_and_migrations(db: TemporaryDatabase) -> None:
    async with _client(db) as client:
        r = await client.get("/readyz")
    assert r.status_code == 200
    assert r.json()["checks"] == {"db": "ok", "migrations": "ok"}


async def test_migration_downgrade_and_upgrade(db: TemporaryDatabase) -> None:
    def run(sync_conn: object, target: str, up: bool) -> None:
        cfg = alembic_config()
        cfg.attributes["connection"] = sync_conn
        (command.upgrade if up else command.downgrade)(cfg, target)

    async with db.admin.begin() as conn:
        await conn.run_sync(run, "base", False)
        tables = await _tables(conn)
        assert "outbox" not in tables and "notes" not in tables
        await conn.run_sync(run, "head", True)
        assert {"outbox", "inbox", "idempotency_keys", "notes", "note_receipts"} <= await _tables(
            conn
        )


async def _tables(conn: AsyncConnection) -> set[str]:
    rows = await conn.execute(text("SELECT tablename FROM pg_tables WHERE schemaname = 'public'"))
    return set(rows.scalars())
