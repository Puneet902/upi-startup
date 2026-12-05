import json
from pathlib import Path
from typing import Any

import pytest

from app.domain import signing

VECTORS: dict[str, Any] = json.loads(
    (
        Path(__file__).resolve().parents[4] / "contracts" / "webhooks" / "signature-vectors.json"
    ).read_text("utf-8")
)


@pytest.mark.parametrize("vector", VECTORS["vectors"], ids=lambda v: v["name"])
def test_generator_matches_shared_vectors(vector: dict[str, Any]) -> None:
    body = vector["body"].encode()
    assert (
        signing.signature_header(vector["secrets"], vector["timestamp"], body) == vector["header"]
    )
    assert [signing.sign(s, vector["timestamp"], body) for s in vector["secrets"]] == vector[
        "signatures"
    ]


@pytest.mark.parametrize("vector", VECTORS["vectors"], ids=lambda v: v["name"])
def test_verifier_accepts_shared_vectors(vector: dict[str, Any]) -> None:
    assert signing.verify(
        vector["header"], vector["body"].encode(), vector["secrets"], now=vector["timestamp"]
    )


@pytest.mark.parametrize("case", VECTORS["negative"], ids=lambda c: c["name"])
def test_verifier_negative_vectors(case: dict[str, Any]) -> None:
    base = VECTORS["vectors"][case["vector"]]
    ok = signing.verify(
        case.get("header", base["header"]),
        case.get("body", base["body"]).encode(),
        case.get("secrets", base["secrets"]),
        now=case["now"],
        tolerance=VECTORS["tolerance_seconds"],
    )
    assert ok is case["verifies"]


def test_new_secret_shape_and_uniqueness() -> None:
    a, b = signing.new_secret(), signing.new_secret()
    assert a != b
    assert a.startswith("whsec_")
    assert len(a) == len("whsec_") + 43  # 32 random bytes, urlsafe base64 without padding


def test_header_needs_a_secret() -> None:
    with pytest.raises(ValueError, match="at least one"):
        signing.signature_header([], 1, b"{}")


@pytest.mark.parametrize("header", ["", "t=abc,v1=ff", "t=1", "v1=ff", "t=1,v1", "t=-5,v1=ff"])
def test_parse_rejects_malformed(header: str) -> None:
    assert signing.parse_header(header) is None
