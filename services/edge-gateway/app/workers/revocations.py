"""Purges the introspection cache the moment identity-service publishes `apikey.revoked` (edge spec
§2.2). `python -m app.workers.revocations`. Purging is idempotent, so the edge needs no inbox
table."""

import asyncio
import contextlib
import logging
import signal

import nats
from nats.errors import TimeoutError as NatsTimeoutError
from nats.js.api import AckPolicy, ConsumerConfig
from pydantic import ValidationError
from redis.asyncio import Redis

from app.introspection import Introspector
from app.settings import Settings
from directupi_common.clock import SystemClock
from directupi_common.consumer import ensure_stream
from directupi_common.events import EventEnvelope
from directupi_common.logging import configure_logging
from directupi_common.settings import load_settings

log = logging.getLogger(__name__)
STREAM = "SECURITY"
# Explicit modes: a leading "*" would also match dlq.> and overlap the DLQ stream.
SUBJECTS = [
    f"{mode}.{domain}.>" for mode in ("test", "live") for domain in ("user", "apikey", "security")
]


async def handle(introspector: Introspector, data: bytes) -> str | None:
    """Returns the purged key id, or None for anything that isn't a well-formed revocation."""
    try:
        event = EventEnvelope.model_validate_json(data)
    except ValidationError:
        return None
    key_id = event.payload.get("key_id")
    if event.event_type != "apikey.revoked" or not isinstance(key_id, str):
        return None
    await introspector.purge(event.livemode, key_id)
    return key_id


async def main() -> None:
    cfg = load_settings(Settings)
    configure_logging(cfg.service_name, cfg.log_level)
    redis = Redis.from_url(cfg.redis_url.get_secret_value())
    introspector = Introspector(
        identity_url=cfg.upstream_map()["identity-service"],
        service_token=cfg.edge_service_token.get_secret_value(),
        cache=redis,
        clock=SystemClock(),
    )
    nc = await nats.connect(cfg.nats_url, name="edge-gateway-revocations")
    js = nc.jetstream()
    await ensure_stream(js, STREAM, SUBJECTS)
    sub = await js.pull_subscribe(
        "*.apikey.revoked",
        durable="edge-gateway-revocations",
        stream=STREAM,
        config=ConsumerConfig(ack_policy=AckPolicy.EXPLICIT, max_deliver=20),
    )
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        with contextlib.suppress(NotImplementedError):
            loop.add_signal_handler(sig, stop.set)
    try:
        while not stop.is_set():
            try:
                messages = await sub.fetch(50, timeout=1)
            except NatsTimeoutError:
                continue
            for msg in messages:
                try:
                    key_id = await handle(introspector, msg.data)
                except Exception as exc:  # Redis down: redeliver later
                    log.warning("revocation purge failed", extra={"error": type(exc).__name__})
                    await msg.nak(delay=1)
                    continue
                if key_id:
                    log.info("api key cache purged", extra={"key_id": key_id})
                await msg.ack()
    finally:
        await nc.drain()
        await introspector.close()
        await redis.aclose()


if __name__ == "__main__":
    asyncio.run(main())
