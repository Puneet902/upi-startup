# 02. Service specifications

Every service spec follows the same template so Claude can build each one the same way.

```
1. Purpose and boundaries (what it owns, what it must never do)
2. Public/internal API (endpoints, auth, request/response, errors)
3. Events published / consumed (with idempotency notes)
4. Data owned (tables → see docs/03)
5. Business rules and invariants
6. Failure modes and handling
7. Security notes
8. Observability (metrics, alerts)
9. Tests that must exist
```

| Service | Criticality | Spec |
|---|---|---|
| edge-gateway | High | [edge-gateway.md](edge-gateway.md) |
| identity-service | Critical | [identity-service.md](identity-service.md) |
| merchant-service | High | [merchant-service.md](merchant-service.md) |
| order-service | Critical | [order-service.md](order-service.md) |
| verification-service | Critical | [verification-service.md](verification-service.md) |
| matching-service | Critical | [matching-service.md](matching-service.md) |
| ledger-service | Critical | [ledger-service.md](ledger-service.md) |
| webhook-service | High | [webhook-service.md](webhook-service.md) |
| notification-service | Medium | [notification-service.md](notification-service.md) |
| risk-service | High | [risk-service.md](risk-service.md) |
| billing-service | Medium | [billing-service.md](billing-service.md) |
| credential-service | Critical | [credential-service.md](credential-service.md) |
| Frontends (checkout, dashboard, admin) | High | [frontends.md](frontends.md) |
| SDKs and companion app | High | [clients.md](clients.md) |

Every Python service is generated from the same template (`templates/py-service/`) and uses `libs/py-common`
for: settings, logging + redaction, error envelope, internal-JWT verification, DB session + RLS context,
outbox relay, inbox dedupe, idempotency, health/readiness endpoints, OpenTelemetry, Prometheus metrics.

Standard endpoints on every service: `GET /healthz` (liveness, no dependencies), `GET /readyz` (DB, NATS
reachable, migrations at expected head), `GET /metrics` (cluster-internal only).
