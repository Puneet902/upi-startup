"""Structured JSON logging with mandatory redaction (CLAUDE.md §5, docs/06 §3.3, docs/10 §3).

Every line carries `request_id`, `merchant_id` and `livemode` (null outside a request), and every
message, argument, extra field and traceback passes through `redact` before it is written.
"""

import json
import logging
import re
import sys
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from typing import IO, Any

from directupi_common.clock import Clock, SystemClock, to_wire

REDACTED = "[REDACTED]"

# Order matters: secrets, then email (dotted domain) before VPA (bare handle), then phone.
_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    # Key ids contain "_" (du_test_sk_key_01J…_<secret>), so the whole tail is redacted.
    (re.compile(r"\bdu_(test|live)_(sk|pk)_[A-Za-z0-9_]+"), r"du_\1_\2_" + REDACTED),
    (re.compile(r"\bwhsec_[A-Za-z0-9+/=_\-]+"), "whsec_" + REDACTED),
    (re.compile(r"\beyJ[A-Za-z0-9_\-]+\.[A-Za-z0-9_\-]+\.[A-Za-z0-9_\-]*"), "[JWT]"),
    (re.compile(r"(?i)\b(bearer|basic)\s+[A-Za-z0-9._~+/=\-]+"), r"\1 " + REDACTED),
    (
        re.compile(
            r"(?i)(?<![A-Za-z0-9])(password|passwd|secret|token|api[_-]?key|access[_-]?key|private[_-]?key"
            r"|otp|authorization|cookie)(\s*[=:]\s*)(\"?)[^\s\"&,;]+"
        ),
        r"\1\2\3" + REDACTED,
    ),
    (re.compile(r"[A-Za-z0-9._%+\-]+@([A-Za-z0-9\-]+(?:\.[A-Za-z0-9\-]+)+)"), r"***@\1"),
    (re.compile(r"[A-Za-z0-9._\-]{2,256}@([A-Za-z][A-Za-z0-9]{1,63})\b"), r"***@\1"),
    (re.compile(r"(?<![\w+])(?:\+?91[\s\-]?)?[6-9][0-9]{4}[\s\-]?[0-9]{5}(?!\w)"), "[PHONE]"),
]

_SENSITIVE_KEY_PARTS = (
    "password",
    "passwd",
    "secret",
    "token",
    "authorization",
    "cookie",
    "otp",
    "credential",
    "private_key",
    "api_key",
    "apikey",
    "signature",
)
_SENSITIVE_KEYS_EXACT = frozenset({"pin", "key", "auth"})


def redact(text: str) -> str:
    for pattern, replacement in _PATTERNS:
        text = pattern.sub(replacement, text)
    return text


def _is_sensitive_key(key: str) -> bool:
    k = key.lower().replace("-", "_")
    return k in _SENSITIVE_KEYS_EXACT or any(part in k for part in _SENSITIVE_KEY_PARTS)


def redact_value(value: Any) -> Any:  # noqa: ANN401 - accepts any JSON-like structure
    """Recursively redact a JSON-like value. Returns a new structure; never mutates the input."""
    if isinstance(value, Mapping):
        return {
            str(k): REDACTED if _is_sensitive_key(str(k)) else redact_value(v)
            for k, v in value.items()
        }
    if isinstance(value, list | tuple | set | frozenset):
        return [redact_value(v) for v in value]
    if isinstance(value, str):
        return redact(value)
    if value is None or isinstance(value, bool | int | float):
        return value
    return redact(str(value))


# --- request context ---

CONTEXT_FIELDS = ("request_id", "merchant_id", "livemode")
_EMPTY: dict[str, object] = {}
_context: ContextVar[Mapping[str, object]] = ContextVar("directupi_log_context", default=_EMPTY)


@contextmanager
def log_context(**fields: str | bool | None) -> Iterator[None]:
    """Attach request_id / merchant_id / livemode to every log line inside the block."""
    unknown = set(fields) - set(CONTEXT_FIELDS)
    if unknown:
        raise ValueError(f"unknown log context fields: {sorted(unknown)}")
    token = _context.set({**_context.get(), **fields})
    try:
        yield
    finally:
        _context.reset(token)


def bind_log_context(**fields: str | bool | None) -> None:
    """Add fields to the current context without a `with` block. The enclosing `log_context` (opened
    by the request middleware) restores the previous values when the request ends."""
    unknown = set(fields) - set(CONTEXT_FIELDS)
    if unknown:
        raise ValueError(f"unknown log context fields: {sorted(unknown)}")
    _context.set({**_context.get(), **fields})


# --- handler pieces ---

_STD_ATTRS = frozenset(logging.LogRecord("", 0, "", 0, "", (), None).__dict__) | {
    "message",
    "asctime",
}


class RedactionFilter(logging.Filter):
    """Rewrites the record in place so nothing downstream can see unredacted text."""

    def filter(self, record: logging.LogRecord) -> bool:
        record.msg = redact(record.getMessage())
        record.args = None
        for key in list(record.__dict__):
            if key not in _STD_ATTRS:
                setattr(record, key, redact_value(record.__dict__[key]))
        return True


class JsonFormatter(logging.Formatter):
    def __init__(self, service: str, clock: Clock | None = None) -> None:
        super().__init__()
        self._service = service
        self._clock = clock or SystemClock()

    def format(self, record: logging.LogRecord) -> str:
        ctx = _context.get()
        data: dict[str, object] = {
            "ts": to_wire(self._clock.now()),
            "level": record.levelname,
            "logger": record.name,
            "msg": redact(record.getMessage()),
            "service": self._service,
        }
        for name in CONTEXT_FIELDS:
            data[name] = ctx.get(name)
        for key, value in record.__dict__.items():
            if key not in _STD_ATTRS and key not in data:
                data[key] = redact_value(value)
        if record.exc_info:
            data["exc"] = redact(self.formatException(record.exc_info))
        return json.dumps(data, ensure_ascii=False, default=lambda o: redact(str(o)))


def configure_logging(
    service: str,
    level: str = "INFO",
    *,
    stream: IO[str] | None = None,
    clock: Clock | None = None,
) -> None:
    """Replace root handlers with one redacting JSON handler. Call once at process start."""
    root = logging.getLogger()
    root.handlers.clear()
    handler = logging.StreamHandler(stream or sys.stdout)
    handler.addFilter(RedactionFilter())
    handler.setFormatter(JsonFormatter(service, clock))
    root.addHandler(handler)
    root.setLevel(level)
    logging.captureWarnings(True)
