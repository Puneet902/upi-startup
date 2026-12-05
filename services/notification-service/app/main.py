"""App factory: `uvicorn app.main:build_app --factory`."""

import json

from fastapi import FastAPI

from app.adapters.directory import RecipientDirectory
from app.adapters.mailer import Mailer
from app.api import preferences
from app.repo.migrations import migrations_ready_check
from app.services import Services
from app.settings import Settings
from directupi_common.auth import InternalJwtVerifier, keys_from_jwks
from directupi_common.clock import Clock, SystemClock
from directupi_common.db import create_engine, db_ready_check, make_sessionmaker
from directupi_common.jwks import attach_jwks_refresh
from directupi_common.logging import configure_logging
from directupi_common.otel import instrument_app, setup_tracing
from directupi_common.settings import load_settings
from directupi_common.web import create_app


def build_app(
    settings: Settings | None = None,
    *,
    clock: Clock | None = None,
    directory: RecipientDirectory | None = None,
    mailer: Mailer | None = None,
) -> FastAPI:
    cfg = settings or load_settings(Settings)
    clk = clock or SystemClock()
    configure_logging(cfg.service_name, cfg.log_level)
    engine = create_engine(cfg.database_url.get_secret_value())
    verifier = (
        InternalJwtVerifier(
            keys_from_jwks(json.loads(cfg.internal_jwks.get_secret_value())),
            audience=cfg.service_name,
            clock=clk,
        )
        if cfg.internal_jwks is not None
        else None
    )
    app = create_app(
        service_name=cfg.service_name,
        verifier=verifier,
        readiness_checks={
            "db": db_ready_check(engine),
            "migrations": migrations_ready_check(engine),
        },
    )
    app.state.services = Services.from_settings(
        cfg, make_sessionmaker(engine), clk, directory=directory, mailer=mailer
    )
    app.include_router(preferences.router)
    if cfg.internal_jwks_url is not None:
        attach_jwks_refresh(app, cfg.internal_jwks_url, audience=cfg.service_name, clock=clk)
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
