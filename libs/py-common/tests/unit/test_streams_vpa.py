import pytest

from directupi_common.streams import STREAMS, stream_for
from directupi_common.vpa import VpaError, mask_vpa, normalise_vpa, vpa_hash


@pytest.mark.parametrize(
    ("event_type", "stream"),
    [
        ("user.created", "SECURITY"),
        ("apikey.revoked", "SECURITY"),
        ("merchant.created", "MERCHANTS"),
        ("payee.activated", "MERCHANTS"),
        ("order.paid", "ORDERS"),
        ("credit.observed", "CREDITS"),
        ("adapter.health.degraded", "CREDITS"),
        ("match.confirmed", "MATCHES"),
        ("webhook.endpoint.disabled", "WEBHOOKS"),
        ("ledger.anchor.created", "LEDGER"),
    ],
)
def test_stream_for(event_type: str, stream: str) -> None:
    assert stream_for(event_type) == stream


def test_unknown_domain() -> None:
    with pytest.raises(ValueError, match="no stream"):
        stream_for("billing.invoice_created")


def test_streams_do_not_overlap() -> None:
    seen: set[str] = set()
    for subjects in STREAMS.values():
        assert not seen & set(subjects)
        seen |= set(subjects)
    assert not any(s.startswith("*") for s in seen)


def test_vpa_helpers() -> None:
    assert normalise_vpa("  SriCoaching@ICICI ") == "sricoaching@icici"
    assert mask_vpa("sricoaching@icici") == "sri***@icici"
    key = b"k" * 32
    assert vpa_hash(key, "SriCoaching@icici") == vpa_hash(key, "sricoaching@ICICI")
    assert vpa_hash(key, "a1@icici") != vpa_hash(b"x" * 32, "a1@icici")


@pytest.mark.parametrize("bad", ["", "noat", "@icici", "a@", "a b@icici", "x@1bank", "a@b@c"])
def test_vpa_rejects(bad: str) -> None:
    with pytest.raises(VpaError):
        normalise_vpa(bad)
