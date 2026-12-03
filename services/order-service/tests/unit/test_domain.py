import base64
from urllib.parse import parse_qsl, urlsplit

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from pydantic import ValidationError

from app.domain import orders, states
from app.domain.states import ALLOWED, S, Status, sources_of


class TestStateMachine:
    def test_paid_is_terminal(self) -> None:
        assert ALLOWED[S.PAID] == frozenset()
        for status in Status:
            assert states.on_match_confirmed(S.PAID) is None
            assert states.on_review_required(S.PAID) is None
            assert states.on_review_resolved(S.PAID, "expired") is None
            assert status in ALLOWED

    def test_table_matches_docs(self) -> None:
        assert not states.can(S.CREATED, S.PAID)  # never skip awaiting_payment
        assert not states.can(S.CONFIRMING, S.EXPIRED)
        assert states.can(S.EXPIRED, S.NEEDS_ATTENTION) and states.can(
            S.CANCELLED, S.NEEDS_ATTENTION
        )
        assert sources_of(S.PAID) == frozenset({S.AWAITING, S.CONFIRMING, S.NEEDS_ATTENTION})
        with pytest.raises(states.IllegalTransition):
            states.check(S.PAID, S.CANCELLED)

    @pytest.mark.parametrize(
        ("status", "expected"),
        [
            (S.AWAITING, (S.PAID, None)),
            (S.CONFIRMING, (S.PAID, None)),
            (S.CANCELLED, (S.NEEDS_ATTENTION, "cancelled_but_paid")),
            (S.EXPIRED, (S.NEEDS_ATTENTION, "late_payment")),
            (S.CREATED, None),
            (S.NEEDS_ATTENTION, None),
        ],
    )
    def test_match_confirmed(self, status: Status, expected: object) -> None:
        assert states.on_match_confirmed(status) == expected

    def test_expiry_never_while_confirming(self) -> None:
        assert states.on_expiry(S.CONFIRMING) is None
        assert states.on_expiry(S.AWAITING) == S.EXPIRED

    EVENTS = st.sampled_from(
        [
            "confirmed",
            "review",
            "resolved_paid",
            "resolved_expired",
            "unconfirmed",
            "expire",
            "cancel",
        ]
    )

    @settings(max_examples=10_000, deadline=None)
    @given(st.lists(EVENTS, max_size=30))
    def test_random_event_sequences_never_break_the_machine(self, events: list[str]) -> None:
        """Paid only ever follows a confirmation (automatic or reviewed), never leaves paid, never
        illegal."""
        status = S.AWAITING
        confirmed_seen = False
        for ev in events:
            nxt: Status | None
            if ev == "confirmed":
                res = states.on_match_confirmed(status)
                nxt = res[0] if res else None
            elif ev == "review":
                nxt = states.on_review_required(status)
            elif ev == "resolved_paid":
                nxt = states.on_review_resolved(status, "paid")
            elif ev == "resolved_expired":
                nxt = states.on_review_resolved(status, "expired")
            elif ev == "unconfirmed":
                nxt = states.on_unconfirmed_credit(status)
            elif ev == "expire":
                nxt = states.on_expiry(status)
            else:
                nxt = status if not states.can(status, S.CANCELLED) else S.CANCELLED
            if nxt is not None and nxt != status:
                states.check(status, nxt)
                if nxt == S.PAID:
                    assert ev in ("confirmed", "resolved_paid")
                    confirmed_seen = True
                if status == S.PAID:
                    pytest.fail("left paid")
                status = nxt
        if status == S.PAID:
            assert confirmed_seen


class TestCreateRules:
    @pytest.mark.parametrize(
        ("amount", "ok"), [(99, False), (100, True), (10_000_000, True), (10_000_001, False)]
    )
    def test_amount_bounds(self, amount: int, ok: bool) -> None:
        if ok:
            orders.check_amount(amount)
        else:
            with pytest.raises(orders.OrderRuleError, match="between"):
                orders.check_amount(amount)

    def test_merchant_max_never_exceeds_hard_ceiling(self) -> None:
        orders.check_amount(50_000_000, max_paise=60_000_000)
        with pytest.raises(orders.OrderRuleError):
            orders.check_amount(50_000_001, max_paise=60_000_000)

    @pytest.mark.parametrize(
        "body",
        [
            {"amount_paise": 450.0, "reference": "A"},
            {"amount_paise": "450", "reference": "A"},
            {"amount_paise": 450, "reference": "has space"},
            {"amount_paise": 450, "reference": "x" * 65},
            {"amount_paise": 450, "reference": "A", "currency": "USD"},
            {"amount_paise": 450, "reference": "A", "expires_in_seconds": 60},
            {"amount_paise": 450, "reference": "A", "metadata": {"k": {"nested": "x"}}},
            {"amount_paise": 450, "reference": "A", "metadata": {f"k{i}": "v" for i in range(21)}},
            {"amount_paise": 450, "reference": "A", "livemode": True},
        ],
    )
    def test_validation_rejects(self, body: dict[str, object]) -> None:
        with pytest.raises(ValidationError):
            orders.CreateOrder.model_validate(body)

    @pytest.mark.parametrize(
        ("url", "ok"),
        [
            ("https://shop.example/thanks", True),
            ("https://pay.shop.example/x?y=1", True),
            ("http://shop.example/thanks", False),
            ("https://evilshop.example/", False),
            ("https://shop.example.evil.com/", False),
            ("https://user:pw@shop.example/", False),
            ("https://127.0.0.1/", False),
            ("javascript:alert(1)", False),
        ],
    )
    def test_return_url(self, url: str, ok: bool) -> None:
        if ok:
            orders.check_return_url(url, ["shop.example"])
        else:
            with pytest.raises(orders.OrderRuleError):
                orders.check_return_url(url, ["shop.example"])


class TestIntent:
    def test_tr_format_and_uniqueness(self) -> None:
        trs = {orders.new_tr() for _ in range(2000)}
        assert len(trs) == 2000
        assert all(len(t) == 14 and t.startswith("DU") for t in trs)

    def test_intent_url_encodes_everything(self) -> None:
        params = orders.intent_params(
            vpa="sri.coaching@icici",
            payee_name="Sri Coaching & Tuition #1 – ಕನ್ನಡ",  # noqa: RUF001
            payable_paise=45_007,
            tr="DUABCDEFGHIJKL",
            note="Class fee <Nov>&x=1",
        )
        url = orders.intent_url(params)
        assert url.startswith("upi://pay?pa=sri.coaching%40icici&pn=Sri%20Coaching%20%26")
        parsed = dict(parse_qsl(urlsplit(url).query))
        assert (
            parsed["am"] == "450.07" and parsed["cu"] == "INR" and parsed["tr"] == "DUABCDEFGHIJKL"
        )
        assert parsed["pn"].startswith("Sri Coaching & Tuition")
        assert "<" not in parsed["tn"] and "&" not in parsed["tn"] and "=" not in parsed["tn"]
        assert len(parsed["tn"]) <= 50

    def test_app_intents_share_parameters(self) -> None:
        params = orders.intent_params(
            vpa="a1@okaxis", payee_name="A", payable_paise=100, tr="DUAAAAAAAAAAAA", note=""
        )
        apps = orders.app_intents(params)
        assert set(apps) == {"phonepe", "gpay", "paytm"}
        base_query = urlsplit(orders.intent_url(params)).query
        assert all(urlsplit(u).query == base_query for u in apps.values())

    @given(st.integers(min_value=100, max_value=50_000_000))
    def test_amount_never_through_floats(self, paise: int) -> None:
        params = dict(
            orders.intent_params(
                vpa="a1@okaxis", payee_name="A", payable_paise=paise, tr="DUAAAAAAAAAAAA", note=""
            )
        )
        rupees, frac = params["am"].split(".")
        assert int(rupees) * 100 + int(frac) == paise

    def test_qr_is_an_svg_data_uri(self) -> None:
        uri = orders.qr_svg_data_uri("upi://pay?pa=a1%40okaxis&am=1.00")
        assert uri.startswith("data:image/svg+xml;base64,")
        assert base64.b64decode(uri.split(",", 1)[1]).startswith(b"<svg")
