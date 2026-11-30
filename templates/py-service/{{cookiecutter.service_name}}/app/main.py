"""App factory: `uvicorn app.main:build_app --factory`."""

import json

from fastapi import FastAPI

from app.api import notes
from app.repo.migrations import migrations_ready_check
from app.settings import Settings
from directupi_common.auth import InternalJwtVerifier, keys_from_jwks
from directupi_common.db import create_engine, db_ready_check, make_sessionmaker
from directupi_common.logging import configure_logging
from directupi_common.otel import instrument_app, setup_tracing
from directupi_common.settings import load_settings
from directupi_common.web import create_app


def build_app(settings: Settings | None = None) -> FastAPI:
    cfg = settings or load_settings(Settings)
    configure_logging(cfg.service_name, cfg.log_level)
    engine = create_engine(cfg.database_url.get_secret_value())
    verifier = InternalJwtVerifier(
        keys_from_jwks(json.loads(cfg.internal_jwks.get_secret_value())),
        audience=cfg.service_name,
    )
    app = create_app(
        service_name=cfg.service_name,
        verifier=verifier,
        readiness_checks={
            "db": db_ready_check(engine),
            "migrations": migrations_ready_check(engine),
        },
    )
    app.state.sessions = make_sessionmaker(engine)
    app.include_router(notes.router)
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
