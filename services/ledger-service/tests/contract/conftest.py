"""The emitted-events contract test needs the real-database fixtures."""

from tests.integration.conftest import admin_dsn, db, h

__all__ = ["admin_dsn", "db", "h"]
