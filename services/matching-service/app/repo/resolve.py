"""Resolving an attention case (matching spec §2, §7). The only way a human turns a credit into a
payment; every resolution is a `match.review_resolved` event, the audit trail the ledger consumes.

Runs in the caller's tenant transaction after `projections.lock_tenant`."""

from typing import Any

from sqlalchemy import exists, insert, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.domain.models import ResolveBody
from app.domain.rules import needs_second_approver
from app.repo import projections
from app.repo.tables import attention_cases, matches
from app.services import Services
from directupi_common.db import TenantContext
from directupi_common.errors import ApiError
from directupi_common.outbox import add_event

ALREADY_MATCHED = "This payment is already matched to another order."
ORDER_ALREADY_MATCHED = "This order is already matched to another payment."


def _maker_decision(decision: str, order_id: str | None, note: str) -> dict[str, Any]:
    return {"decision": decision, "order_id": order_id, "note": note}


async def resolve_case(
    db: AsyncSession,
    svc: Services,
    ctx: TenantContext,
    *,
    user_id: str,
    case_id: str,
    body: ResolveBody,
) -> Any:  # noqa: ANN401 - Row
    """Apply one resolve call and return the updated case row."""
    case = (
        await db.execute(
            select(attention_cases)
            .where(
                attention_cases.c.id == case_id,
                attention_cases.c.merchant_id == ctx.merchant_id,
                attention_cases.c.livemode == ctx.livemode,
            )
            .with_for_update()
        )
    ).first()
    if case is None:
        raise ApiError("resource_missing")
    if case.status not in ("open", "pending_checker"):
        raise ApiError("case_not_open")
    if body.order_id is not None and case.order_id is not None and body.order_id != case.order_id:
        raise ApiError("invalid_parameter", param="order_id")
    if body.order_outcome is not None and body.decision != "reject":
        raise ApiError("invalid_parameter", param="order_outcome")
    order_id = case.order_id or body.order_id
    checker = case.status == "pending_checker"
    if checker:
        if case.maker_user_id == user_id:
            raise ApiError("maker_checker_same_user")
        maker = case.maker_decision or {}
        if maker.get("decision") != body.decision or maker.get("order_id") != order_id:
            raise ApiError(
                "invalid_parameter",
                "The second approver must give the same decision for the same order.",
                param="decision",
            )

    credit = await projections.get_credit(db, case.credit_id) if case.credit_id else None
    if body.decision == "confirm_to_order":
        return await _confirm_to_order(
            db, svc, ctx, case, credit, body, order_id, user_id=user_id, checker=checker
        )
    return await _close_without_payment(db, svc, ctx, case, credit, body, user_id=user_id)


async def _confirm_to_order(
    db: AsyncSession,
    svc: Services,
    ctx: TenantContext,
    case: Any,  # noqa: ANN401 - Row
    credit: Any,  # noqa: ANN401 - Row
    body: ResolveBody,
    order_id: str | None,
    *,
    user_id: str,
    checker: bool,
) -> Any:  # noqa: ANN401 - Row
    if credit is None:
        raise ApiError(
            "invalid_parameter", "This case has no payment to confirm.", param="decision"
        )
    if order_id is None:
        raise ApiError("invalid_parameter", param="order_id")
    order = await projections.get_order(db, order_id)
    if order is None or order.merchant_id != ctx.merchant_id or order.livemode != ctx.livemode:
        raise ApiError("resource_missing")  # also another tenant's or mode's order
    if order.status == "paid":
        raise ApiError("case_not_open", ORDER_ALREADY_MATCHED)

    if needs_second_approver(credit.amount_paise) and not checker:
        await db.execute(
            update(attention_cases)
            .where(attention_cases.c.id == case.id)
            .values(
                status="pending_checker",
                maker_user_id=user_id,
                maker_decision=_maker_decision(body.decision, order_id, body.note),
            )
        )
        return await _reload(db, case.id)  # nothing is emitted until the checker approves

    own = (await db.execute(select(matches).where(matches.c.credit_id == credit.credit_id))).first()
    if own is not None:
        # order-service refused our own confirmation (cancelled_but_paid, late payment): the match
        # stays; the human's approval re-confirms that same pair, never a second match.
        if own.order_id != order_id:
            raise ApiError("case_not_open", ALREADY_MATCHED)
        match_id = own.id
    else:
        if await db.scalar(
            select(
                exists().where(
                    matches.c.merchant_id == ctx.merchant_id,
                    matches.c.livemode == ctx.livemode,
                    matches.c.utr == credit.utr,
                )
            )
        ):
            raise ApiError("case_not_open", ALREADY_MATCHED)
        if await db.scalar(select(exists().where(matches.c.order_id == order_id))):
            raise ApiError("case_not_open", ORDER_ALREADY_MATCHED)
        match_id = svc.ids.new("mat")
        maker_id = case.maker_user_id if checker else user_id
        try:
            async with db.begin_nested():
                await db.execute(
                    insert(matches).values(
                        id=match_id,
                        merchant_id=ctx.merchant_id,
                        livemode=ctx.livemode,
                        order_id=order_id,
                        credit_id=credit.credit_id,
                        utr=credit.utr,
                        method="manual",
                        trust_tier=credit.trust_tier,
                        decided_by=maker_id,
                        decided_at=svc.clock.now(),
                    )
                )
        except IntegrityError:
            raise ApiError("case_not_open", ALREADY_MATCHED) from None
    resolver = case.maker_user_id if checker else user_id
    await _finish(
        db,
        svc,
        ctx,
        case,
        resolver=resolver,
        checker_id=user_id if checker else None,
        resolution={
            **_maker_decision(body.decision, order_id, body.note),
            "match_id": match_id,
            "outcome": "paid",
        },
        event={
            "order_id": order_id,
            "outcome": "paid",
            "match_id": match_id,
            "utr": credit.utr,
            "trust_tier": credit.trust_tier,
            "payer_vpa_masked": credit.payer_vpa_masked,
        },
    )
    return await _reload(db, case.id)


async def _close_without_payment(
    db: AsyncSession,
    svc: Services,
    ctx: TenantContext,
    case: Any,  # noqa: ANN401 - Row
    credit: Any,  # noqa: ANN401 - Row
    body: ResolveBody,
    *,
    user_id: str,
) -> Any:  # noqa: ANN401 - Row
    """reject / mark_unrelated: nothing is confirmed. An order that is waiting on this case in
    needs_attention gets the outcome the human chose; anything else is `none`."""
    outcome = "none"
    if case.order_id is not None:
        order = await projections.get_order(db, case.order_id)
        if order is not None and order.status == "needs_attention":
            outcome = body.order_outcome or "expired"
    await _finish(
        db,
        svc,
        ctx,
        case,
        resolver=user_id,
        checker_id=None,
        resolution={
            **_maker_decision(body.decision, case.order_id, body.note),
            "outcome": outcome,
        },
        event={
            "order_id": case.order_id,
            "outcome": outcome,
            "match_id": None,
            "utr": credit.utr if credit is not None else None,
            "trust_tier": credit.trust_tier if credit is not None else None,
            "payer_vpa_masked": credit.payer_vpa_masked if credit is not None else None,
        },
    )
    return await _reload(db, case.id)


async def _finish(
    db: AsyncSession,
    svc: Services,
    ctx: TenantContext,
    case: Any,  # noqa: ANN401 - Row
    *,
    resolver: str,
    checker_id: str | None,
    resolution: dict[str, Any],
    event: dict[str, Any],
) -> None:
    now = svc.clock.now()
    await db.execute(
        update(attention_cases)
        .where(attention_cases.c.id == case.id)
        .values(
            status="resolved",
            checker_user_id=checker_id,
            resolution={**resolution, "resolved_by": resolver},
            resolved_at=now,
        )
    )
    await add_event(
        db,
        svc.event(
            "match.review_resolved",
            {
                "case_id": case.id,
                **event,
                "resolved_by": resolver,
                "checker_user_id": checker_id,
            },
            merchant_id=ctx.merchant_id,
            livemode=ctx.livemode,
        ),
    )


async def _reload(db: AsyncSession, case_id: str) -> Any:  # noqa: ANN401 - Row
    return (await db.execute(select(attention_cases).where(attention_cases.c.id == case_id))).one()
