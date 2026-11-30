"""JetStream consumer loop (docs/01 §4, ADR-0004): durable pull subscription, explicit ack, bounded
redelivery with backoff, then a dead-letter subject `dlq.<service>`.

`handle_message` holds the decisions and is unit-tested with fake messages; `run_consumer` wires it
to NATS.
"""

import asyncio
import contextlib
import logging
from collections.abc import Awaitable, Callable
from datetime import timedelta
from enum import StrEnum
from typing import Protocol

from nats.errors import TimeoutError as NatsTimeoutError
from nats.js import JetStreamContext
from nats.js.api import AckPolicy, ConsumerConfig, StorageType, StreamConfig
from nats.js.errors import NotFoundError
from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from directupi_common.clock import Clock
from directupi_common.events import EventEnvelope
from directupi_common.inbox import Handler, process_once
from directupi_common.logging import log_context
from directupi_common.outbox import retry_delay

log = logging.getLogger(__name__)

DEFAULT_MAX_DELIVER = 10
DeadLetter = Callable[[bytes, str], Awaitable[None]]


class Outcome(StrEnum):
    PROCESSED = "processed"
    DUPLICATE = "duplicate"
    RETRY = "retry"
    DEAD_LETTERED = "dead_lettered"


class _Metadata(Protocol):
    @property
    def num_delivered(self) -> int: ...


class Message(Protocol):
    @property
    def data(self) -> bytes: ...

    @property
    def metadata(self) -> _Metadata: ...

    async def ack(self) -> None: ...

    async def nak(self, delay: float | None = None) -> None: ...


async def handle_message(
    msg: Message,
    *,
    factory: async_sessionmaker[AsyncSession],
    handler: Handler,
    dead_letter: DeadLetter,
    max_deliver: int = DEFAULT_MAX_DELIVER,
    clock: Clock | None = None,
    max_backoff: timedelta = timedelta(minutes=5),
) -> Outcome:
    try:
        event = EventEnvelope.model_validate_json(msg.data)
    except ValidationError:
        # Poison: retrying can never succeed. Park it and move on.
        await dead_letter(msg.data, "invalid envelope")
        await msg.ack()
        return Outcome.DEAD_LETTERED

    with log_context(merchant_id=event.merchant_id, livemode=event.livemode):
        try:
            first_time = await process_once(factory, event, handler, clock=clock)
        except Exception as exc:
            attempt = msg.metadata.num_delivered
            if attempt >= max_deliver:
                log.error(
                    "event dead-lettered",
                    extra={"event_id": event.event_id, "error": type(exc).__name__},
                )
                await dead_letter(msg.data, f"handler failed {attempt} times: {type(exc).__name__}")
                await msg.ack()
                return Outcome.DEAD_LETTERED
            delay = retry_delay(attempt, cap=max_backoff, jitter=lambda: 1.0)
            log.warning(
                "event handler failed, will retry",
                extra={"event_id": event.event_id, "attempt": attempt, "error": type(exc).__name__},
            )
            await msg.nak(delay=delay.total_seconds())
            return Outcome.RETRY
    await msg.ack()
    return Outcome.PROCESSED if first_time else Outcome.DUPLICATE


async def ensure_stream(js: JetStreamContext, name: str, subjects: list[str]) -> None:
    """Create the stream if missing (file storage, 30-day retention, 2-minute dedupe window, docs/01
    §4). Replicas are set by the environment's NATS config; production streams are R3."""
    try:
        await js.stream_info(name)
    except NotFoundError:
        await js.add_stream(
            StreamConfig(
                name=name,
                subjects=subjects,
                storage=StorageType.FILE,
                max_age=30 * 24 * 3600,
                duplicate_window=120,
            )
        )


async def run_consumer(
    js: JetStreamContext,
    *,
    stream: str,
    durable: str,
    subject: str,
    dlq_subject: str,
    factory: async_sessionmaker[AsyncSession],
    handler: Handler,
    stop: asyncio.Event,
    batch: int = 10,
    max_deliver: int = DEFAULT_MAX_DELIVER,
) -> None:
    """Consume until `stop` is set. Redelivery timing is driven by `nak(delay)`; JetStream's own
    `max_deliver` is set one higher as a backstop in case a crash skips our dead-letter step."""
    sub = await js.pull_subscribe(
        subject,
        durable=durable,
        stream=stream,
        config=ConsumerConfig(ack_policy=AckPolicy.EXPLICIT, max_deliver=max_deliver + 1),
    )

    async def dead_letter(data: bytes, reason: str) -> None:
        await js.publish(dlq_subject, data, headers={"DirectUPI-DLQ-Reason": reason[:200]})

    while not stop.is_set():
        try:
            messages = await sub.fetch(batch, timeout=1)
        except NatsTimeoutError:
            continue
        for msg in messages:
            await handle_message(
                msg,
                factory=factory,
                handler=handler,
                dead_letter=dead_letter,
                max_deliver=max_deliver,
            )
    with contextlib.suppress(Exception):
        await sub.unsubscribe()
