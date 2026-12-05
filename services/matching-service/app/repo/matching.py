"""The matching run: one function, used by every trigger (credit.observed, order.*, utr claims, the
retry job). It feeds `rules.decide` with facts from the database and does exactly what `decide`
says: it never confirms anything `decide` did not confirm (CLAUDE.md invariants 2, 4).

Callers hold the tenant advisory lock (`projections.lock_tenant`) and a tenant transaction."""

import logging
from enum import StrEnum
from typing import Any

from sqlalchemy import exists, insert, select, text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.domain import rules
from app.domain.rules import Decision, Reason
from app.repo import projections
from app.repo.tables import OPEN_CASE, attention_cases, matches
from app.services import Services
from directupi_common.db import TenantContext
from directupi_common.outbox import add_event
from directupi_common.scheduler import cancel, schedule

log = logging.getLogger(__name__)
RETRY_KIND = "retry_credit"
_OPEN_CASE = text(OPEN_CASE)


class Outcome(StrEnum):
    MISSING = "missing"  # no such credit in this tenant
    CONFIRMED = "confirmed"
    REVIEW = "review"  # a case was opened (or already open)
    DEFERRED = "deferred"  # waiting for the status lookup
    WAITING = "waiting"  # waiting for the order event
    DONE = "done"  # already has a match or a case; nothing to do


async def open_case(
    db: AsyncSession,
    svc: Services,
    ctx: TenantContext,
    *,
    reason: Reason,
    order_id: str | None,
    credit_id: str,
    amount_paise: int,
) -> str | None:
    """Open a case unless the credit already has an unresolved one for this reason. Returns the new
    case id, or None when it was a repeat (the database's partial unique index decides)."""
    case_id = svc.ids.new("cas")
    stmt = (
        pg_insert(attention_cases)
        .values(
            id=case_id,
            merchant_id=ctx.merchant_id,
            livemode=ctx.livemode,
            reason=reason.value,
            order_id=order_id,
            credit_id=credit_id,
            amount_paise=amount_paise,
            status="open",
            created_at=svc.clock.now(),
        )
        .on_conflict_do_nothing(index_elements=["credit_id", "reason"], index_where=_OPEN_CASE)
        .returning(attention_cases.c.id)
    )
    if (await db.execute(stmt)).first() is None:
        return None
    await add_event(
        db,
        svc.event(
            "match.review_required",
            {
                "case_id": case_id,
                "reason": reason.value,
                "order_id": order_id,
                "credit_id": credit_id,
                "amount_paise": amount_paise,
            },
            merchant_id=ctx.merchant_id,
            livemode=ctx.livemode,
        ),
    )
    return case_id


async def _has_case(db: AsyncSession, credit_id: str) -> bool:
    return bool(await db.scalar(select(exists().where(attention_cases.c.credit_id == credit_id))))


async def run_matching(  # noqa: PLR0911
    db: AsyncSession,
    svc: Services,
    credit_id: str,
    *,
    raised: frozenset[str] = frozenset(),
) -> Outcome:
    """Decide one credit. `raised` names flags (`conflict`, `payee_mismatch`) that this very
    delivery turned true; they matter only for a credit that is already matched."""
    row = await projections.get_credit(db, credit_id)
    if row is None:
        return Outcome.MISSING
    ctx = TenantContext(row.merchant_id, row.livemode)
    now = svc.clock.now()
    match = (await db.execute(select(matches).where(matches.c.credit_id == credit_id))).first()
    if match is not None:
        # The money is already attributed; evidence that now contradicts it never undoes the
        # match (docs/05 §3), it opens a case for a human.
        for flag, reason in (
            ("conflict", Reason.CONFLICT),
            ("payee_mismatch", Reason.SECURITY_REVIEW),
        ):
            if flag in raised:
                await open_case(
                    db,
                    svc,
                    ctx,
                    reason=reason,
                    order_id=match.order_id,
                    credit_id=credit_id,
                    amount_paise=row.amount_paise,
                )
        return Outcome.DONE
    if await _has_case(db, credit_id):
        return Outcome.DONE
    credit = projections.to_credit(row)
    until = rules.lookup_deferred_until(credit, row.first_seen_at, now)
    if until is not None:
        await schedule(db, RETRY_KIND, ctx, credit_id, until)
        return Outcome.DEFERRED
    utr_taken = bool(
        await db.scalar(
            select(
                exists().where(
                    matches.c.merchant_id == row.merchant_id,
                    matches.c.livemode == row.livemode,
                    matches.c.utr == row.utr,
                )
            )
        )
    )
    decision = rules.decide(
        credit,
        await projections.candidate_orders(db, credit),
        utr_already_matched=utr_taken,
        caps=await projections.load_caps(db),
        now=now,
    )
    if decision.kind == "wait":
        wait_until = row.first_seen_at + rules.WAIT_FOR_ORDER
        if now < wait_until:
            await schedule(db, RETRY_KIND, ctx, credit_id, wait_until)
            return Outcome.WAITING
        decision = Decision("review", Reason.UNMATCHED)  # never wait forever
    await cancel(db, RETRY_KIND, credit_id)
    if decision.kind == "confirm":
        return await _confirm(db, svc, ctx, row, decision)
    if decision.reason is None:  # every review carries a reason; fail closed if one ever doesn't
        raise RuntimeError("a review decision must carry a reason")
    await open_case(
        db,
        svc,
        ctx,
        reason=decision.reason,
        order_id=decision.order_id,
        credit_id=credit_id,
        amount_paise=row.amount_paise,
    )
    return Outcome.REVIEW


async def _confirm(
    db: AsyncSession,
    svc: Services,
    ctx: TenantContext,
    row: Any,  # noqa: ANN401 - Row
    decision: Decision,
) -> Outcome:
    if decision.order_id is None or decision.method is None:
        raise RuntimeError("a confirm decision must name an order and a method")
    match_id = svc.ids.new("mat")
    try:
        async with db.begin_nested():  # a violation rolls back only this insert
            await db.execute(
                insert(matches).values(
                    id=match_id,
                    merchant_id=ctx.merchant_id,
                    livemode=ctx.livemode,
                    order_id=decision.order_id,
                    credit_id=row.credit_id,
                    utr=row.utr,
                    method=decision.method,
                    trust_tier=row.trust_tier,
                    decided_by="auto",
                    decided_at=svc.clock.now(),
                )
            )
    except IntegrityError:
        # The order or the UTR was matched by a path we did not see: never a second confirmation.
        log.warning(
            "confirmation refused by a unique constraint", extra={"credit_id": row.credit_id}
        )
        await open_case(
            db,
            svc,
            ctx,
            reason=Reason.DUPLICATE,
            order_id=decision.order_id,
            credit_id=row.credit_id,
            amount_paise=row.amount_paise,
        )
        return Outcome.REVIEW
    await add_event(
        db,
        svc.event(
            "match.confirmed",
            {
                "match_id": match_id,
                "order_id": decision.order_id,
                "credit_id": row.credit_id,
                "utr": row.utr,
                "amount_paise": row.amount_paise,
                "trust_tier": row.trust_tier,
                "method": decision.method,
                "payer_vpa_masked": row.payer_vpa_masked,
                "decided_by": "auto",
            },
            merchant_id=ctx.merchant_id,
            livemode=ctx.livemode,
        ),
    )
    return Outcome.CONFIRMED


async def rerun(db: AsyncSession, svc: Services, credit_ids: list[str]) -> None:
    for credit_id in credit_ids:
        await run_matching(db, svc, credit_id)
