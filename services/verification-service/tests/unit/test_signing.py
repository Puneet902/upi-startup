import hashlib
import hmac
from datetime import UTC, datetime

import pytest

from app.domain import signing

SECRET = b"test-only-signing-key-0123456789abcdef"
NOW = datetime(2026, 12, 3, 10, 0, tzinfo=UTC)
TS = int(NOW.timestamp())
BODY = b'{"utr":"123456789012"}'


def header(ts: int = TS, body: bytes = BODY, secret: bytes = SECRET) -> str:
    return signing.sign(secret, ts, body)


def test_sign_format_and_value() -> None:
    expected = hmac.new(SECRET, f"{TS}.".encode() + BODY, hashlib.sha256).hexdigest()
    assert header() == f"t={TS},v1={expected}"


def test_valid_signature_passes() -> None:
    signing.verify(SECRET, header(), BODY, NOW)


def test_tampered_body_is_bad_signature() -> None:
    with pytest.raises(signing.SignatureError) as exc:
        signing.verify(SECRET, header(), BODY + b" ", NOW)
    assert exc.value.reason == "bad_signature"


def test_wrong_key_is_bad_signature() -> None:
    with pytest.raises(signing.SignatureError) as exc:
        signing.verify(SECRET, header(secret=b"another-key-another-key-another-key!"), BODY, NOW)
    assert exc.value.reason == "bad_signature"


@pytest.mark.parametrize("skew", [301, -301, 86_400, -86_400])
def test_outside_window_is_stale(skew: int) -> None:
    with pytest.raises(signing.SignatureError) as exc:
        signing.verify(SECRET, header(ts=TS + skew), BODY, NOW)
    assert exc.value.reason == "stale_timestamp"


@pytest.mark.parametrize("skew", [0, 300, -300])
def test_window_edges_pass(skew: int) -> None:
    signing.verify(SECRET, header(ts=TS + skew), BODY, NOW)


def test_stale_with_bad_signature_does_not_reveal_staleness() -> None:
    with pytest.raises(signing.SignatureError) as exc:
        signing.verify(SECRET, header(ts=TS - 10_000, secret=b"x" * 40), BODY, NOW)
    assert exc.value.reason == "bad_signature"


@pytest.mark.parametrize(
    "value",
    [
        None,
        "",
        "garbage",
        "t=abc,v1=" + "0" * 64,
        f"t={TS}",
        f"v1={'0' * 64}",
        f"t={TS},v1=nothex",
        f"t={TS},v1={'0' * 63}",
        f"t={TS},v1={'0' * 64},extra=1",
        f"t={TS}, v1={'0' * 64}",
        f"t=-{TS},v1={'0' * 64}",
        f"t={'9' * 30},v1={'0' * 64}",
        f"t={TS},v1={'A' * 64}",
        "t=1,v1=" + "0" * 64 + "x" * 5000,
    ],
)
def test_missing_or_garbled_header(value: str | None) -> None:
    with pytest.raises(signing.SignatureError) as exc:
        signing.verify(SECRET, value, BODY, NOW)
    assert exc.value.reason == "bad_signature"


def test_comparison_is_constant_time() -> None:
    import inspect

    source = inspect.getsource(signing.verify)
    assert "compare_digest" in source
