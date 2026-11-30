# {{ cookiecutter.service_name }}

{{ cookiecutter.description }}

Spec (the contract): [docs/02-services/{{ cookiecutter.service_name }}.md](../../docs/02-services/{{ cookiecutter.service_name }}.md)

Generated from `templates/py-service`. Everything marked **EXAMPLE** (the `notes` resource, its table, event and
consumer) only shows the patterns end to end; replace it with the service's real domain.

## Layout (docs/12 §3)
| Path | What lives there |
|---|---|
| `app/domain/` | Pure logic, no I/O. Most unit tests target this. |
| `app/api/` | FastAPI routers. Every route declares a policy (`require_scopes`, `public`, `cluster_internal`). |
| `app/repo/` | Tables and tenant-scoped queries (always via `tenant_session`, so RLS applies). |
| `app/events/` | Event handlers (consumed through the inbox). Publish only via `add_event` (outbox). |
| `app/workers/` | Separate processes: `relay` (outbox → NATS) and `consumer` (NATS → inbox → handler). |
| `migrations/` | Alembic, expand/contract (docs/09 §6). Tenant tables get RLS in the same migration. |

## Run
Configuration is environment variables only (`DU_*`, see `app/settings.py`); the service refuses to start with a
missing or weak secret.

```
uvicorn app.main:build_app --factory --host 0.0.0.0 --port 8000   # API
python -m app.workers.relay                                          # outbox relay
python -m app.workers.consumer                                       # event consumer
alembic upgrade head                                                 # migrations (migration user only)
```

From the repo root: `make check SERVICE={{ cookiecutter.service_name }}` runs format, lint, types, tests and scans.
Integration tests need Postgres: Docker (Testcontainers) or `DU_TEST_PG_DSN`.
