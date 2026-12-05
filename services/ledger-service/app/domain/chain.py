"""Hash chain rules (ledger spec §2). Pure functions: no database, no clock.

`entry_hash = SHA-256(prev_hash || canonical_json(entry))` where the entry is exactly the fields in
`entry_body` below: everything stored except `seq` and `entry_hash` itself. `seq` is left out on
purpose: it comes from a database sequence (gaps after rollbacks are normal) and ordering is already
bound by `prev_hash`. `recorded_at` and `occurred_at` ARE included, truncated to milliseconds before
storing, so the stored value is exactly the hashed value (`to_wire` has millisecond precision).

Canonical JSON: UTF-8, keys sorted, no whitespace, integers as integers, no floats anywhere.
"""

import hashlib
import json
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal

from directupi_common.clock import ensure_utc, to_wire

GENESIS = bytes(32)
AUDIT_CHAIN = "audit"
Kind = Literal["ledger", "audit"]


class CanonicalError(ValueError):
    pass


def _check(value: object) -> None:
    if value is None or isinstance(value, bool | int | str):
        return
    if isinstance(value, list | tuple):
        for item in value:
            _check(item)
        return
    if isinstance(value, dict):
        for key, item in value.items():
            if not isinstance(key, str):
                raise CanonicalError("object keys must be strings")
            _check(item)
        return
    raise CanonicalError(f"{type(value).__name__} is not allowed in canonical JSON")


def canonical_json(value: object) -> bytes:
    _check(value)
    return json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False
    ).encode("utf-8")


def payload_hash(payload: dict[str, Any]) -> bytes:
    """SHA-256 of the canonical JSON of the FULL original payload (proof without retention)."""
    return hashlib.sha256(canonical_json(payload)).digest()


def trunc_ms(dt: datetime) -> datetime:
    utc = ensure_utc(dt)
    return utc.replace(microsecond=utc.microsecond // 1000 * 1000)


def ledger_chain(merchant_id: str, livemode: bool) -> str:
    return f"ledger:{merchant_id}:{'true' if livemode else 'false'}"


def parse_ledger_chain(chain: str) -> tuple[str, bool] | None:
    """(merchant_id, livemode) for a ledger chain key, None for anything else."""
    parts = chain.split(":")
    if len(parts) != 3 or parts[0] != "ledger" or parts[2] not in ("true", "false"):  # noqa: PLR2004
        return None
    return parts[1], parts[2] == "true"


@dataclass(frozen=True)
class Entry:
    merchant_id: str | None
    livemode: bool
    entry_type: str
    ref_id: str
    source_event_id: str
    payload_hash: bytes
    payload: dict[str, Any]
    occurred_at: datetime
    recorded_at: datetime


def entry_body(entry: Entry) -> dict[str, Any]:
    return {
        "merchant_id": entry.merchant_id,
        "livemode": entry.livemode,
        "entry_type": entry.entry_type,
        "ref_id": entry.ref_id,
        "source_event_id": entry.source_event_id,
        "payload_hash": entry.payload_hash.hex(),
        "payload": entry.payload,
        "occurred_at": to_wire(entry.occurred_at),
        "recorded_at": to_wire(entry.recorded_at),
    }


def entry_hash(prev_hash: bytes, entry: Entry) -> bytes:
    if len(prev_hash) != len(GENESIS):
        raise CanonicalError("prev_hash must be 32 bytes")
    return hashlib.sha256(prev_hash + canonical_json(entry_body(entry))).digest()
