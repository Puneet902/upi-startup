# 01. Architecture

## 1. Principles

1. **Never touch funds.** The platform only observes and confirms. (ADR-0002)
2. **Each service owns its data.** One Postgres database per service; no cross-service joins or shared tables.
   (ADR-0003)
3. **Async by default, sync where the user is waiting.** Business facts travel as events over NATS JetStream
   via the transactional outbox; synchronous REST is used only for request/response the caller needs right now.
   (ADR-0004)
4. **Idempotency everywhere.** Every command and every event handler can run twice with the same result.
5. **Zero trust inside the cluster.** mTLS between services (Linkerd), per-service identity, network policies
   deny by default, per-service DB users with least privilege.
6. **Fail closed, degrade visibly.** When unsure, keep the order unconfirmed and show it in Needs Attention.
7. **Test and live are separate worlds** sharing code, not data. (docs/09)

## 2. System context

```
                         ┌──────────────────────────────────────────────┐
  Payer's UPI app ──────►│   NPCI / payer bank / merchant's bank        │  money moves ONLY here
  (PhonePe/GPay/Paytm)   └───────────────┬──────────────────────────────┘
        ▲                                │ credit notification / status / statement
        │ upi://pay intent / QR          ▼
┌───────┴───────┐              ┌────────────────────┐        ┌──────────────────────┐
│  checkout-web │              │ PhonePe merchant   │        │ Merchant's bank API  │
│ (hosted page) │              │ callback + txn API │        │ (ICICI, …)           │
└───────┬───────┘              └─────────┬──────────┘        └──────────┬───────────┘
        │                                │ HTTPS (signed)               │ mTLS / OAuth
        ▼                                ▼                              ▼
┌─────────────────────────── DirectUPI platform (AWS ap-south-1) ─────────────────────┐
│ Cloudflare (WAF, DDoS, bot rules) → AWS ALB → edge-gateway                           │
│                                                                                      │
│  identity  merchant  order  verification  matching  ledger  webhook  notification    │
│  risk      billing   credential                                                      │
│                                                                                      │
│  Postgres (one DB per service, RDS Multi-AZ) · NATS JetStream · Redis · KMS · S3     │
└───────────────────────────────────────┬──────────────────────────────────────────────┘
                                        │ signed webhooks (order.paid …)
                                        ▼
                             Merchant's backend / SDK
                             Merchant staff ◄── dashboard-web, email/WhatsApp alerts
```

## 3. Service map

| Service | Type | Sync API (internal unless noted) | Publishes | Consumes | DB |
|---|---|---|---|---|---|
| `edge-gateway` | Edge | **Public** `/v1/*`, routes to services | `api.request.logged` (sampled) | — | Redis only |
| `identity-service` | Core | auth, sessions, API keys, key introspection | `user.*`, `apikey.*`, `security.*` | `merchant.suspended` | `identity_db` |
| `merchant-service` | Core | merchant profile, payee VPAs, settings | `merchant.*`, `payee.*` | `risk.kyc.*`, `risk.killswitch.*` | `merchant_db` |
| `order-service` | Core, critical | create/get/list/cancel orders, checkout session | `order.*` | `match.confirmed`, `match.review_required`, `merchant.suspended` | `order_db` |
| `verification-service` | Core, critical | **Public** adapter callback endpoints; status lookup | `credit.observed`, `adapter.health.*` | `order.awaiting` (for lookups), `adapter.connected` | `verification_db` |
| `matching-service` | Core, critical | attention queue, UTR claims, review decisions | `match.*` | `credit.observed`, `order.*`, `utr.claimed` | `matching_db` |
| `ledger-service` | Core, critical | read ledger/audit, verify chain | `ledger.anchor.created` | `order.*`, `match.*`, `credit.observed`, `security.*`, `review.*` | `ledger_db` |
| `webhook-service` | Supporting | endpoints CRUD, deliveries, replay | `webhook.delivery.*` | merchant-facing events (`order.*`, `match.review_required`) | `webhook_db` |
| `notification-service` | Supporting | templates, preferences | `notification.sent/failed` | `match.review_required`, `security.*`, `adapter.health.degraded`, … | `notification_db` |
| `risk-service` | Core | KYC submit/status, abuse reports, kill switch | `risk.kyc.*`, `risk.killswitch.*`, `risk.flag.*` | `order.*`, `match.*`, `merchant.*` | `risk_db` |
| `billing-service` | Supporting | plans, subscription, usage, invoices | `billing.*` | `order.paid` (usage), `merchant.*` | `billing_db` |
| `credential-service` | Core, critical | store/rotate/use adapter credentials (sign/fetch on behalf) | `credential.*` | `merchant.suspended` | `credential_db` |

Frontends: `checkout-web` (payer), `dashboard-web` (merchant), `admin-web` (internal, behind SSO + VPN).
Clients: `sdk-node`, `sdk-python`, `companion-android`.

Specs: `docs/02-services/*.md`.

## 4. Communication

### Synchronous (REST over HTTP/2, mTLS)
- Only edge-gateway is reachable from the internet, plus the adapter callback routes of verification-service
  and the static/checkout assets, all through Cloudflare + ALB.
- Internal calls carry: `X-Request-Id`, `X-Merchant-Id`, `X-Livemode`, `X-Actor` (user/key id), and a short-lived
  **internal JWT** signed by identity-service (5-minute TTL, audience = target service). Services verify it;
  they never trust headers alone.
- Timeouts: 2 s default, 5 s for adapter lookups. Retries only on idempotent calls, with jittered backoff,
  max 2. Circuit breakers on every outbound client.

### Asynchronous (NATS JetStream)
- Streams: `ORDERS`, `CREDITS`, `MATCHES`, `MERCHANTS`, `SECURITY`, `WEBHOOKS`, `LEDGER`, `BILLING`, `NOTIFY`. Replicas = 3, file
  storage, `max_age` 30 days (ledger keeps the permanent record).
- Subjects: `<livemode>.<domain>.<event>` e.g. `live.order.paid`, `test.credit.observed`.
- Every event uses the envelope in `contracts/events/envelope.json`:
  `{event_id, event_type, schema_version, occurred_at, producer, merchant_id, livemode, correlation_id,
  causation_id, payload}`.
- Producers write events to an `outbox` table in the same DB transaction as the state change; a relay publishes
  and marks them sent (at-least-once). Consumers store processed `event_id`s in an `inbox` table (dedupe,
  exactly-once effect).
- Consumers use durable pull subscriptions, explicit ack, `max_deliver` 10 with backoff, then a dead-letter
  subject `dlq.<service>` with an alert.

## 5. Core flows (summary; full detail in docs/05)

1. **Create order:** merchant → edge-gateway → order-service (idempotency key) → `order.created` →
   checkout-web shows QR/intent.
2. **Payer pays** in UPI app; money moves bank to bank.
3. **Confirmation:** PhonePe/bank calls verification-service callback (signature-verified) or verification
   performs a status lookup → normalised `credit.observed` (with trust tier, UTR, amount, payee VPA, time).
4. **Matching:** matching-service matches credit ↔ order → `match.confirmed` or `match.review_required`.
5. **Paid:** order-service applies `match.confirmed` (conditional transition) → `order.paid`.
6. **Notify:** webhook-service delivers signed `order.paid`; ledger-service appends; billing-service meters
   usage; notification-service alerts if configured.

This is a **choreographed saga**: each step reacts to the previous event; there is no distributed transaction.
Compensations are explicit events (e.g. `match.reversed` if a confirmed credit is later found invalid by
reconciliation; it never "un-pays" silently, it opens a review case).

## 6. Deployment topology

- AWS **ap-south-1** (Mumbai), 3 AZs. DR copy of backups in **ap-south-2** (Hyderabad). All data stays in India.
- **EKS** cluster per environment (dev, staging, prod). Prod node groups across 3 AZs; critical services ≥ 3
  replicas with PodDisruptionBudgets and topology spread.
- **RDS Postgres 16**, Multi-AZ, one instance hosting multiple databases in early stages (separate DB +
  separate user per service), split into separate instances for critical services as load grows. PITR 35 days.
- **NATS JetStream** 3-node cluster on dedicated nodes (or Synadia Cloud India region if available [verify]).
- **ElastiCache Redis** (rate limits, idempotency response cache, sessions). Never the source of truth.
- **KMS** (per-environment CMKs; separate CMK for credential-service), **Secrets Manager** for service
  secrets, **S3** (object-lock for ledger anchors and audit exports).
- **Cloudflare** in front: WAF managed rules, rate limiting, bot management, TLS 1.2+.
- GitOps with **Argo CD**, progressive delivery with **Argo Rollouts**. IaC with **Terraform**. (docs/09)

## 7. Why microservices here (and the cost we accept)

The founder chose microservices for isolation, independent scaling and blast-radius control. The cost is
operational complexity. We reduce it by: one shared service template, one shared library, one deployment
pattern, contract tests between services, and building services in the order of `docs/13-build-plan.md` (the
platform runs end-to-end in test mode early, with fewer services, and grows). (ADR-0001)

Boundaries are drawn by **data ownership and trust level**: the services that can make an order `paid`
(verification, matching, order) and the service that holds secrets (credential) are small, separately deployed,
and most heavily tested and locked down.

## 8. Trust boundaries (summary; full model in docs/06)

| Boundary | Between | Protection |
|---|---|---|
| TB1 | Internet ↔ edge | Cloudflare WAF/DDoS, TLS, API-key/session auth, rate limits, schema validation |
| TB2 | PhonePe/bank ↔ verification callbacks | IP allowlist where offered, signature/HMAC verification, replay window, schema validation, then **confirm by lookup** |
| TB3 | Service ↔ service | mTLS (Linkerd), internal JWT, network policies |
| TB4 | Service ↔ its DB | Per-service DB user, RLS, no superuser at runtime, TLS |
| TB5 | credential-service ↔ KMS | Dedicated IAM role (IRSA), dedicated CMK, decrypt only inside the service |
| TB6 | Companion app ↔ verification | Device key pairing, signed events, sequence numbers, Play Integrity, low trust tier |
| TB7 | Staff ↔ admin-web | SSO + hardware-key 2FA, VPN, maker-checker for sensitive actions, full audit |
