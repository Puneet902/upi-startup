import base64
from datetime import timedelta
from typing import Any

import pytest

from app.domain import render as r
from app.domain.render import RenderError, render
from app.domain.tokens import TOKEN_TTL, TokenError, make_token, read_token
from tests.helpers import T0

KEY = b"k" * 32
COMMON = {"mode_label": "Test mode", "occurred_at": "03 Dec 2026, 15:30 IST"}
SAMPLES: dict[str, dict[str, Any]] = {
    "security_payee_added": {
        "payee_name": "Sri",
        "vpa_masked": "sr***@icici",
        "status": "verified",
    },
    "security_payee_activated": {"payee_name": "Sri", "vpa_masked": "sr***@icici"},
    "security_payee_removed": {"payee_id": "pye_1", "was_active": True},
    "security_apikey_created": {"kind": "sk", "key_last4": "…ABCD"},
    "security_apikey_rolled": {
        "key_last4": "…ABCD",
        "new_key_last4": "…WXYZ",
        "old_key_valid_until": "2026-12-04T10:00:00Z",
    },
    "security_apikey_revoked": {"key_last4": "…ABCD", "reason": "revoked"},
    "security_two_factor_changed": {"change_label": "passkey added"},
    "attention_digest": {
        "count": 2,
        "total_amount": "₹450.07",
        "cases": [
            {"reason_label": "ambiguous", "amount": "₹450.07"},
            {"reason_label": "x", "amount": ""},
        ],
        "more": 3,
    },
    "adapter_degraded": {"adapter": "phonepe", "connection_id": "con_1", "reason": "timeout"},
    "webhook_endpoint_disabled": {"endpoint_id": "whk_1", "reason": "too many failures"},
    "webhook_delivery_failed": {"endpoint_id": "whk_1", "count": 3},
}


def test_every_template_has_a_sample_and_files() -> None:
    assert set(SAMPLES) == set(r.TEMPLATE_CATEGORIES)
    for name in SAMPLES:
        assert (r.TEMPLATE_DIR / f"{name}.txt").exists() and (
            r.TEMPLATE_DIR / f"{name}.html"
        ).exists()


@pytest.mark.parametrize("name", sorted(SAMPLES))
def test_templates_render_in_both_formats(name: str) -> None:
    switchable = r.TEMPLATE_CATEGORIES[name] != r.SECURITY
    extra = {"unsubscribe_url": "https://notify.test/unsubscribe/t"} if switchable else {}
    out = render(name, {**COMMON, **SAMPLES[name], **extra})
    assert out.subject and "\n" not in out.subject and "Subject:" not in out.text
    assert "Test mode" in out.text and "<html" in out.html
    assert ("Stop these emails" in out.text) == switchable
    assert ("Stop these emails" in out.html) == switchable
    if not switchable:
        assert "cannot be turned off" in out.text


def test_hostile_values_are_escaped_and_never_evaluated() -> None:
    evil = "<script>alert(1)</script>{{ 7*7 }}{% raw %}\r\nBcc: x@y"
    out = render(
        "security_payee_added",
        {**COMMON, "payee_name": evil, "vpa_masked": "a***@b", "status": "verified"},
    )
    assert "<script>" not in out.html and "&lt;script&gt;" in out.html
    assert "{{ 7*7 }}" in out.html and "49" not in out.html  # literal, not evaluated
    assert "{{ 7*7 }}" in out.text and "49" not in out.text
    assert "\r" not in out.subject and "\n" not in out.subject
    hostile_subject = render(
        "attention_digest",
        {**COMMON, **SAMPLES["attention_digest"], "unsubscribe_url": "u"},
    )
    assert "\n" not in hostile_subject.subject


def test_missing_variable_and_unknown_template_fail_closed() -> None:
    with pytest.raises(RenderError):
        render("security_payee_added", COMMON)  # StrictUndefined: never a blank
    with pytest.raises(RenderError):
        render("nope", COMMON)


def test_clean_caps_and_recurses() -> None:
    assert r.clean("a\x00b\nc") == "a b c"
    assert len(r.clean("x" * 1000)) == r.MAX_VALUE_LEN
    assert r.clean({"k": ["a\tb", 3, True]}) == {"k": ["a b", 3, True]}


def test_template_without_subject_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    class _Tpl:
        def render(self, **_: Any) -> str:
            return "no subject here"

    class _Env:
        def get_template(self, _: str) -> _Tpl:
            return _Tpl()

    monkeypatch.setattr(r, "_TEXT_ENV", _Env())
    monkeypatch.setattr(r, "_HTML_ENV", _Env())
    with pytest.raises(RenderError, match="subject"):
        render("security_payee_added", COMMON)


def test_ist_display() -> None:
    assert r.ist_display(T0) == "03 Dec 2026, 15:30 IST"


def test_token_roundtrip_and_tamper_and_expiry() -> None:
    token = make_token(KEY, "usr_abc", "attention", T0)
    who = read_token(KEY, token, T0 + timedelta(days=29))
    assert (who.user_id, who.category) == ("usr_abc", "attention")
    with pytest.raises(TokenError, match="expired"):
        read_token(KEY, token, T0 + TOKEN_TTL)
    payload, mac = token.split(".")
    forged = base64.urlsafe_b64encode(b"usr_other|attention|9999999999").rstrip(b"=").decode()
    for bad in (
        f"{forged}.{mac}",
        f"{payload}.{mac[:-2]}AA",
        token + "x",
        "nodot",
        "a.b.c",
        "x" * 600,
    ):
        with pytest.raises(TokenError):
            read_token(KEY, bad, T0)
    with pytest.raises(TokenError, match="bad signature"):
        read_token(b"z" * 32, token, T0)


def test_security_cannot_be_unsubscribed_and_malformed_payloads() -> None:
    with pytest.raises(TokenError, match="cannot be unsubscribed"):
        make_token(KEY, "usr_abc", "security", T0)
    with pytest.raises(TokenError):
        make_token(KEY, "usr|abc", "adapter", T0)
    # A correctly signed token for security (only possible with the key) is still refused.
    import app.domain.tokens as t

    for body in ("usr_abc|security|9999999999", "only|two", "usr|adapter|notanumber", "\xff"):
        payload = t._b64(body.encode("latin-1"))
        with pytest.raises(TokenError):
            read_token(KEY, f"{payload}.{t._mac(KEY, payload)}", T0)
