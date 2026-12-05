"""The sample receiver verifies signatures exactly like the shared vectors say (no stack needed)."""

import json
import sys
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(Path(__file__).parent / "merchant_sample"))

import app as sample  # noqa: E402

DOC: dict[str, Any] = json.loads(
    (REPO / "contracts" / "webhooks" / "signature-vectors.json").read_text("utf-8")
)
TOLERANCE: int = DOC["tolerance_seconds"]


def test_positive_vectors() -> None:
    for v in DOC["vectors"]:
        body = v["body"].encode()
        assert sample.verify(v["header"], body, v["secrets"], v["timestamp"], TOLERANCE), v["name"]
        assert [sample.sign(s, v["timestamp"], body) for s in v["secrets"]] == v["signatures"]


def test_negative_vectors() -> None:
    for n in DOC["negative"]:
        v = DOC["vectors"][n["vector"]]
        body = n.get("body", v["body"]).encode()
        header = n.get("header", v["header"])
        secrets = n.get("secrets", v["secrets"])
        got = sample.verify(header, body, secrets, n["now"], TOLERANCE)
        assert got is n["verifies"], n["name"]
