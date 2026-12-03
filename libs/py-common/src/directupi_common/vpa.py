"""UPI virtual payment addresses (VPAs): validation, normalisation, keyed hashing and masking.

A VPA can identify a person (sole proprietors), so it is PII: services compare VPAs by
`vpa_hash` (HMAC-SHA256 with a platform key shared by the services that compare them), show
`mask_vpa` output, and only store or transmit the clear value where the spec needs it (encrypted).
"""

import hashlib
import hmac
import re

_VPA_RE = re.compile(r"[a-z0-9][a-z0-9._-]{1,254}@[a-z][a-z0-9]{1,63}", re.ASCII)


class VpaError(ValueError):
    pass


def normalise_vpa(raw: str) -> str:
    vpa = raw.strip().lower()
    if not _VPA_RE.fullmatch(vpa):
        raise VpaError("not a valid UPI ID (name@handle)")
    return vpa


def vpa_hash(key: bytes, vpa: str) -> str:
    return hmac.new(key, f"vpa:{normalise_vpa(vpa)}".encode(), hashlib.sha256).hexdigest()


def mask_vpa(vpa: str) -> str:
    """`sricoaching@icici` -> `sri***@icici`."""
    name, _, handle = normalise_vpa(vpa).partition("@")
    return f"{name[:3]}***@{handle}"
