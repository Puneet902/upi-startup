# notification-service

Email notifications to merchant staff (security notices, Needs Attention digests, adapter health, webhook
problems). WhatsApp/SMS are Phase 2.

Spec (the contract): [docs/02-services/notification-service.md](../../docs/02-services/notification-service.md)

| Path | What lives there |
|---|---|
| `app/events/` | Consumed events; they only queue intents, batch items and scheduled checks |
| `app/jobs.py` | Scheduled jobs: expand intent to recipients, send with retries, digest flush, adapter check |
| `app/adapters/` | `RecipientDirectory` (identity-service over HTTP) and `Mailer` (SMTP) |
| `app/domain/` | Jinja2 rendering (`app/templates/`) and signed unsubscribe tokens |
| `app/api/` | `GET/PATCH /notification-preferences`, `GET /unsubscribe/{token}` |

```
uvicorn app.main:build_app --factory --host 0.0.0.0 --port 8000   # API
python -m app.workers.main                                          # relay + consumers + jobs
```
Integration tests need Postgres: export `DU_TEST_PG_DSN` (otherwise they are skipped).
