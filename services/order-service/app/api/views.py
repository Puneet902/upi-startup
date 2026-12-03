"""Wire shapes for orders (docs/04 §3 order object) and the public checkout."""

from typing import Any

from app.domain import orders as rules
from app.services import Services
from directupi_common.clock import to_wire


def intent(svc: Services, row: Any) -> tuple[str, list[tuple[str, str]]]:  # noqa: ANN401 - Row
    """The clear VPA and the UPI parameters, rebuilt from the frozen order fields."""
    vpa = svc.decrypt_order_vpa(row.id, row.payee_vpa_encrypted)
    params = rules.intent_params(
        vpa=vpa,
        payee_name=row.merchant_display_name,
        payable_paise=row.payable_amount_paise,
        tr=row.tr,
        note=row.reference,
        mcc=row.mcc,
    )
    return vpa, params


def order_view(svc: Services, row: Any, *, checkout_url: str | None = None) -> dict[str, Any]:  # noqa: ANN401
    _, params = intent(svc, row)
    url = rules.intent_url(params)
    payment = None
    if row.status == "paid":
        payment = {
            "utr": row.utr,
            "amount_paise": row.payable_amount_paise,
            "paid_at": to_wire(row.paid_at),
            "trust_tier": row.trust_tier,
            "payer_vpa_masked": row.payer_vpa_masked,
            "match_method": row.match_method,
        }
    return {
        "id": row.id,
        "object": "order",
        "livemode": row.livemode,
        "status": row.status,
        "reference": row.reference,
        "description": row.description,
        "amount_paise": row.amount_paise,
        "payable_amount_paise": row.payable_amount_paise,
        "currency": row.currency,
        "payee": {"vpa_masked": row.payee_vpa_masked, "name": row.payee_name},
        "checkout_url": checkout_url,
        "upi_intent_url": url,
        "qr_svg": rules.qr_svg(url),
        "expires_at": to_wire(row.expires_at),
        "payment": payment,
        "metadata": dict(row.metadata),
        "created_at": to_wire(row.created_at),
    }


def checkout_view(svc: Services, row: Any) -> dict[str, Any]:  # noqa: ANN401
    """Exactly what the anonymous payer sees: no order id, `tr` or merchant id."""
    vpa, params = intent(svc, row)
    url = rules.intent_url(params)
    view: dict[str, Any] = {
        "merchant": {"display_name": row.merchant_display_name},
        "payee": {"name": row.payee_name, "vpa": vpa, "vpa_masked": row.payee_vpa_masked},
        "amount_paise": row.amount_paise,
        "payable_amount_paise": row.payable_amount_paise,
        "reference": row.reference,
        "upi_intent_url": url,
        "app_intents": rules.app_intents(params),
        "qr_data_uri": rules.qr_svg_data_uri(url),
        "expires_at": to_wire(row.expires_at),
        "status": row.status,
        "livemode": row.livemode,
    }
    if row.status == "paid" and row.return_url:
        view["return_url"] = row.return_url
    return view
