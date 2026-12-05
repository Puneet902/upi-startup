"""App factory: `uvicorn app.main:build_app --factory`."""

import asyncio
import contextlib
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.adapters.email import EmailSender, SmtpEmailSender
from app.api import apikeys, auth, internal, me, team
from app.domain.passwords import (
    BreachChecker,
    BundledBreachList,
    HibpRangeDirectory,
    PasswordHasher,
)
from app.keys import SigningKeys
from app.repo.migrations import migrations_ready_check
from app.services import Services
from app.settings import SERVICE_NAME, Settings
from directupi_common.clock import Clock, SystemClock
from directupi_common.crypto import FieldEncryptor
from directupi_common.db import create_engine, db_ready_check, make_sessionmaker
from directupi_common.logging import configure_logging
from directupi_common.otel import instrument_app, setup_tracing
from directupi_common.settings import load_settings
from directupi_common.web import create_app

log = logging.getLogger(__name__)
KEY_REFRESH_SECONDS = 300


def build_services(
    cfg: Settings,
    sessions: async_sessionmaker[AsyncSession],
    *,
    email: EmailSender | None = None,
    breach: BreachChecker | None = None,
    clock: Clock | None = None,
) -> Services:
    clk = clock or SystemClock()
    keys = {cfg.field_key_id: cfg.field_key}
    if cfg.field_key_previous is not None and cfg.field_key_previous_id is not None:
        keys[cfg.field_key_previous_id] = cfg.field_key_previous
    encryptor = FieldEncryptor(keys, current=cfg.field_key_id)
    if breach is None:
        breach = (
            HibpRangeDirectory(cfg.breached_passwords_dir)
            if cfg.breached_passwords_dir is not None
            else BundledBreachList()
        )
    return Services(
        sessions=sessions,
        clock=clk,
        hasher=PasswordHasher(
            memory_kib=cfg.argon2_memory_kib,
            time_cost=cfg.argon2_time_cost,
            parallelism=cfg.argon2_parallelism,
        ),
        breach=breach,
        encryptor=encryptor,
        email=email or SmtpEmailSender(cfg.smtp_host, cfg.smtp_port, cfg.email_from),
        keys=SigningKeys(sessions, encryptor, clk),
        lookup_pepper=cfg.lookup_pepper.get_secret_value().encode(),
        api_key_pepper=cfg.api_key_pepper.get_secret_value().encode(),
        edge_service_token=cfg.edge_service_token.get_secret_value(),
        notify_service_token=cfg.notify_service_token.get_secret_value(),
        dashboard_origin=cfg.dashboard_origin,
        webauthn_rp_id=cfg.webauthn_rp_id,
    )


def build_app(
    settings: Settings | None = None,
    *,
    email: EmailSender | None = None,
    breach: BreachChecker | None = None,
    clock: Clock | None = None,
) -> FastAPI:
    cfg = settings or load_settings(Settings)
    configure_logging(cfg.service_name, cfg.log_level)
    engine = create_engine(cfg.database_url.get_secret_value())
    svc = build_services(cfg, make_sessionmaker(engine), email=email, breach=breach, clock=clock)

    async def load_keys(app: FastAPI) -> None:
        await svc.keys.rotate_if_due()  # creates the first key on an empty database
        await svc.keys.load()
        app.state.internal_jwt_verifier = svc.keys.verifier(SERVICE_NAME)

    async def refresh(app: FastAPI) -> None:
        while True:
            await asyncio.sleep(KEY_REFRESH_SECONDS)
            try:
                await svc.keys.load()
                app.state.internal_jwt_verifier = svc.keys.verifier(SERVICE_NAME)
            except Exception as exc:  # keep serving with the keys we have
                log.error("signing key refresh failed", extra={"error": type(exc).__name__})

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        await load_keys(app)
        task = asyncio.create_task(refresh(app))
        try:
            yield
        finally:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task
            await engine.dispose()

    app = create_app(
        service_name=cfg.service_name,
        verifier=None,  # set in lifespan once keys load; until then /internal/* fails closed
        readiness_checks={
            "db": db_ready_check(engine),
            "migrations": migrations_ready_check(engine),
        },
    )
    app.router.lifespan_context = lifespan
    app.state.services = svc
    for module in (auth, me, team, apikeys, internal):
        app.include_router(module.router)
    app.include_router(team.accept_router)
    if cfg.otlp_endpoint:
        instrument_app(
            app,
            setup_tracing(
                cfg.service_name,
                otlp_endpoint=cfg.otlp_endpoint,
                sample_ratio=cfg.trace_sample_ratio,
            ),
        )
    return app
