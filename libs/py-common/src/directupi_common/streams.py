"""JetStream streams (docs/01 §4), defined once so every producer and consumer agrees.

Subjects are `<test|live>.<event_type>`. Each stream lists both modes explicitly: a leading `*`
would also match `dlq.>` and overlap the DLQ stream.
"""

from nats.js import JetStreamContext

from directupi_common.consumer import ensure_stream

_MODES = ("test", "live")


def _subjects(*domains: str) -> list[str]:
    return [f"{mode}.{domain}.>" for mode in _MODES for domain in domains]


STREAMS: dict[str, list[str]] = {
    "SECURITY": _subjects("user", "apikey", "security"),
    "MERCHANTS": _subjects("merchant", "payee"),
    "ORDERS": _subjects("order"),
    "CREDITS": _subjects("credit", "adapter"),
    "MATCHES": _subjects("match"),
    "WEBHOOKS": _subjects("webhook"),
    "LEDGER": _subjects("ledger"),
    "DLQ": ["dlq.>"],
}


def stream_for(event_type: str) -> str:
    domain = event_type.split(".", 1)[0]
    for name, subjects in STREAMS.items():
        if any(s.split(".")[1] == domain for s in subjects if s != "dlq.>"):
            return name
    raise ValueError(f"no stream carries {event_type!r}")


async def ensure_streams(js: JetStreamContext) -> None:
    for name, subjects in STREAMS.items():
        await ensure_stream(js, name, subjects)
