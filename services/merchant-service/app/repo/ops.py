"""Writes shared by the API and the event handlers. Every function runs inside a tenant transaction
(RLS bound to the merchant); each state change is published through the outbox in the same
transaction."""

from typing import Any

from sqlalchemy import insert, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.domain import rules
from app.repo.tables import merchants, payees, settings
from app.services import Services
from directupi_common.outbox import add_event
from directupi_common.vpa import mask_vpa

MODES = (False, True)
_SET_MODE = text("SELECT set_config('app.livemode', :mode, true)")
DEFAULT_SETTINGS: dict[str, Any] = {
    "auto_confirm_cap_paise": rules.PLATFORM_AUTO_CAP_PAISE,
    "device_cap_paise": rules.PLATFORM_DEVICE_CAP_PAISE,
    "order_expiry_seconds": 900,
    "max_order_paise": rules.PLATFORM_MAX_ORDER_PAISE,
    "matching_mode": "reference",
    "allowed_domains": [],
}


async def use_mode(db: AsyncSession, livemode: bool) -> None:
    """Re-point this transaction's RLS mode (same merchant). Used where one change covers both
    modes, e.g. the shared business profile."""
    await db.execute(_SET_MODE, {"mode": "true" if livemode else "false"})


def merchant_snapshot(row: Any) -> dict[str, Any]:  # noqa: ANN401 - Row
    return {
        "display_name": row.display_name,
        "mcc": row.mcc,
        "status": row.status,
        "version": row.version,
    }


def settings_snapshot(row: Any) -> dict[str, Any]:  # noqa: ANN401 - Row
    return {
        "auto_confirm_cap_paise": row.auto_confirm_cap_paise,
        "device_cap_paise": row.device_cap_paise,
        "order_expiry_seconds": row.order_expiry_seconds,
        "max_order_paise": row.max_order_paise,
        "matching_mode": row.matching_mode,
        "allowed_domains": list(row.allowed_domains),
        "version": row.version,
    }


async def publish_merchant(
    db: AsyncSession, svc: Services, merchant_id: str, event_type: str, *, back_to: bool
) -> None:
    """The profile is the same in both modes; each mode's consumers get their own copy, so no
    consumer ever reads across modes. Leaves the transaction in mode `back_to`."""
    row = (await db.execute(select(merchants).where(merchants.c.id == merchant_id))).one()
    for mode in MODES:
        await add_event(
            db,
            svc.event(event_type, merchant_snapshot(row), merchant_id=merchant_id, livemode=mode),
        )
    await use_mode(db, back_to)


async def publish_settings(
    db: AsyncSession, svc: Services, merchant_id: str, livemode: bool
) -> None:
    row = (
        await db.execute(
            select(settings).where(
                settings.c.merchant_id == merchant_id, settings.c.livemode == livemode
            )
        )
    ).one()
    await add_event(
        db,
        svc.event(
            "merchant.settings.updated",
            settings_snapshot(row),
            merchant_id=merchant_id,
            livemode=livemode,
        ),
    )


async def insert_payee(
    db: AsyncSession,
    svc: Services,
    *,
    merchant_id: str,
    livemode: bool,
    vpa: str,
    name: str,
    created_by: str,
) -> str:
    now = svc.clock.now()
    payee_id = svc.ids.new("pye")
    status = rules.initial_payee_status(livemode)
    await db.execute(
        insert(payees).values(
            id=payee_id,
            merchant_id=merchant_id,
            livemode=livemode,
            vpa_encrypted=svc.encrypt_vpa(payee_id, vpa),
            vpa_hash=svc.vpa_hash(vpa),
            vpa_masked=mask_vpa(vpa),
            name=name,
            status=status,
            created_by=created_by,
            verified_at=None if livemode else now,
            active_from=rules.active_from(now, livemode),
            created_at=now,
            updated_at=now,
        )
    )
    await add_event(
        db,
        svc.event(
            "payee.added",
            {"payee_id": payee_id, "vpa_masked": mask_vpa(vpa), "name": name, "status": status},
            merchant_id=merchant_id,
            livemode=livemode,
        ),
    )
    return payee_id


async def activate_payee(db: AsyncSession, svc: Services, payee: Any) -> None:  # noqa: ANN401
    """Make `payee` the one active payee for its merchant and mode, retiring the previous one."""
    now = svc.clock.now()
    previous: str | None = (
        await db.execute(
            update(payees)
            .where(
                payees.c.merchant_id == payee.merchant_id,
                payees.c.livemode == payee.livemode,
                payees.c.status == rules.PayeeStatus.ACTIVE,
            )
            .values(status=rules.PayeeStatus.RETIRED, updated_at=now)
            .returning(payees.c.id)
        )
    ).scalar_one_or_none()
    await db.execute(
        update(payees)
        .where(payees.c.id == payee.id)
        .values(status=rules.PayeeStatus.ACTIVE, activated_at=now, updated_at=now)
    )
    vpa = svc.decrypt_vpa(payee.id, payee.vpa_encrypted)
    await add_event(
        db,
        svc.event(
            "payee.activated",
            {
                "payee_id": payee.id,
                "vpa_encrypted": svc.vpa_for_event(payee.id, vpa),
                "vpa_hash": payee.vpa_hash,
                "vpa_masked": payee.vpa_masked,
                "name": payee.name,
                "replaced_payee_id": previous,
            },
            merchant_id=payee.merchant_id,
            livemode=payee.livemode,
        ),
    )


async def create_merchant_shell(
    db: AsyncSession,
    svc: Services,
    *,
    merchant_id: str,
    owner_user_id: str,
    business_name: str | None,
) -> bool:
    """On sign-up: the profile, settings for both modes and an active test payee, so the merchant
    can create test orders straight away (docs/14 §1). Returns False if it already exists."""
    existing: str | None = (
        await db.execute(select(merchants.c.id).where(merchants.c.id == merchant_id))
    ).scalar_one_or_none()
    if existing is not None:
        return False
    now = svc.clock.now()
    display = business_name or "My business"
    await db.execute(
        insert(merchants).values(
            id=merchant_id,
            display_name=display,
            status=rules.MerchantStatus.PENDING_KYC,
            created_at=now,
            updated_at=now,
        )
    )
    for mode in MODES:
        await use_mode(db, mode)
        await db.execute(
            insert(settings).values(
                merchant_id=merchant_id, livemode=mode, updated_at=now, **DEFAULT_SETTINGS
            )
        )
        await publish_settings(db, svc, merchant_id, mode)
    await publish_merchant(db, svc, merchant_id, "merchant.created", back_to=False)
    payee_id = await insert_payee(
        db,
        svc,
        merchant_id=merchant_id,
        livemode=False,
        vpa=rules.sandbox_payee_vpa(merchant_id),
        name=display,
        created_by=owner_user_id,
    )
    row = (await db.execute(select(payees).where(payees.c.id == payee_id))).one()
    await activate_payee(db, svc, row)
    return True
