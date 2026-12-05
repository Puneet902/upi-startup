# webhook-service

Delivers merchant-facing events to merchant HTTPS endpoints: endpoint CRUD, HMAC signing, SSRF-guarded
delivery with retries, replay, test events, secret rolling and the 30-day `/events` reconciliation feed.

Spec (the contract): [docs/02-services/webhook-service.md](../../docs/02-services/webhook-service.md)

| Path | What lives there |
|---|---|
| `app/domain/` | Pure logic: `signing`, `ssrf`, `retry`, `translate` (public event allow-list), `rules` |
| `app/adapters/http.py` | `Sender`: pinned-IP, SNI, no-redirect, size-capped outbound POST |
| `app/delivery.py` | `DeliveryEngine`: claims from `delivery_queue`, no DB transaction held during HTTP |
| `app/api/` | Routers (`webhooks:read`, `webhooks:write`, `events:read` scopes) |
| `app/events/` | Inbound public order/match/adapter events become stored public events + deliveries |
| `app/workers/` | Worker process (NATS subscriptions + the 1 s `deliver` periodic job) |

Emitted events: `webhook.delivery.failed`, `webhook.endpoint.disabled` (contracts/events).

## Test
`DU_TEST_PG_DSN=postgresql+asyncpg://postgres@127.0.0.1:55432/postgres uv run pytest --cov=app --cov-fail-under=90`
