# CLAUDE.md: rules for building DirectUPI

Read this whole file before writing any code. It is short on purpose. The detail lives in `docs/`.

## 1. What we are building (one paragraph)

DirectUPI lets an Indian business collect UPI payments straight into **its own bank account** and proves the
money arrived. A merchant integrates with an API key. Our system creates an order, shows the payer a UPI
intent link / QR, learns about the credit from a trusted confirmation source (PhonePe merchant callback, the
merchant's bank API, or later an Android companion app), matches it to the order, and sends the merchant a
signed `order.paid` webhook. We are a **technology service provider**: money never touches us.

## 2. Non-negotiable invariants (breaking any of these is a release blocker)

1. **No code path may move money.** No payouts, refunds, transfers, collect requests, VPA creation, or pooled
   accounts. If a task seems to need one, stop and ask. (ADR-0002)
2. **An order becomes `paid` only from a verified confirmation source** (trust tier `bank_verified` or
   `provider_verified`, or `device_observed` within its cap). Never from: the browser/app return, a payer-typed
   UTR, a screenshot, an email, or a merchant API call.
3. **Money is integer paise** (`amount_paise: int`, DB `BIGINT`). Never floats, never `Decimal` for storage.
4. **Every state change is idempotent** and enforced by the database (unique constraints, conditional
   updates, allowed-transition checks). A UTR can confirm at most one order, ever.
5. **Test and live data never mix.** Every row, key, event and cache entry carries `livemode`. A test key can
   never read or change live data, and the reverse. (docs/09)
6. **Tenant isolation is enforced in two places:** application queries always filter by `merchant_id`, and
   Postgres Row-Level Security enforces it again.
7. **Secrets never appear in code, logs, events, errors, URLs or test fixtures.** Merchant bank/provider
   credentials live only in `credential-service`, envelope-encrypted with KMS.
8. **The ledger and audit log are append-only.** No `UPDATE`/`DELETE` grants exist for them.
9. **Every external input is untrusted:** validate with Pydantic models at the boundary, verify signatures on
   every inbound callback, reject unknown fields.
10. **Fail closed.** If a dependency is down or a check can't run, the order stays `confirming` /
    `needs_attention`. Never default to "paid", never default to "allowed".

## 3. Architecture in brief

Microservices, Python 3.12 + FastAPI, Postgres per service, NATS JetStream for events with the transactional
outbox pattern, Redis for rate limits and short-lived caches, deployed on Kubernetes in AWS Mumbai
(ap-south-1). Full detail: `docs/01-architecture.md`.

| Service | Owns |
|---|---|
| `edge-gateway` | Public entry, API-key auth, rate limits, idempotency keys, routing |
| `identity-service` | Accounts, users, sessions, 2FA, API keys, roles |
| `merchant-service` | Merchant profile, payee VPAs, settings, adapter connections (refs only) |
| `order-service` | Orders, state machine, UPI intent/QR, unique-amount allocation, expiry |
| `verification-service` | Confirmation adapters, inbound callbacks, status lookups, normalised credits |
| `matching-service` | Matching credits to orders, trust tiers, caps, Needs Attention queue, UTR claims |
| `ledger-service` | Append-only hash-chained payment ledger and security audit log |
| `webhook-service` | Merchant webhook endpoints, signing, delivery, retries, DLQ, replay |
| `notification-service` | Email / WhatsApp alerts to merchant staff |
| `risk-service` | KYC, banned categories, velocity rules, abuse reports, kill switch |
| `billing-service` | Plans, usage metering, invoices for our own fees |
| `credential-service` | Encrypted storage and scoped use of merchant adapter credentials |
| `checkout-web`, `dashboard-web`, `admin-web` | Hosted checkout, merchant dashboard, internal ops console |
| `sdk-node`, `sdk-python`, `companion-android` | Client libraries and the Android confirmation app |

Each service has a spec in `docs/02-services/<service>.md`. **The spec is the contract.** If code and spec
disagree, the spec wins until the spec is changed in the same PR.

## 4. How to work (every task)

1. Identify the milestone and task in `docs/13-build-plan.md`. Work on **one task at a time**. Do not start
   the next milestone until the current one meets its exit criteria.
2. Read the relevant service spec, `docs/03-data-model.md`, `docs/04-api-spec.md` and `docs/05-payment-flow.md`.
3. If anything is ambiguous or contradicts another doc, **stop and ask** with the exact conflicting lines.
   Do not invent behaviour for payments, security or money.
4. Write or update tests first (see `docs/10-testing-strategy.md`), including failure cases.
5. Implement the smallest change that passes. Keep services independent: no shared database, no importing
   another service's internals. Share only `libs/` and event/API schemas.
6. Run `make check` for the service (format, lint, type-check, unit, integration, security scan). All green.
7. Update docs in the same change: spec, API, events, data model, ADR if a decision changed.
8. Summarise what changed, what was tested, and anything not verified.

## 5. Coding rules

- Python: type hints everywhere, `mypy --strict`, `ruff`, `ruff format`. Pydantic v2 models for all I/O.
  SQLAlchemy 2.0 (async) + Alembic. No raw string-built SQL.
- IDs: prefixed ULIDs (`mer_`, `ord_`, `crd_`, `mat_`, `whk_`, `evt_`, `key_`). Generated server-side only.
- Time: UTC everywhere, `timestamptz` in Postgres, ISO-8601 with `Z` on the wire. Display IST only in UIs.
- Errors: use the error catalogue in `docs/04-api-spec.md`. Never leak stack traces, SQL or internal hosts.
- Logging: structured JSON via `libs/py-common` logger. Always include `request_id`, `merchant_id`,
  `livemode`. Run every log through the redaction filter. Never log full VPAs, phone numbers, or payloads
  from adapters.
- Config: environment variables parsed by a Pydantic `Settings` class; the service refuses to start if a
  required secret is missing or weak.
- Events: publish only through the outbox. Event payloads follow `contracts/events` (`make contracts` enforces it); add
  optional fields, never rename or remove (breaking changes need a new version).
- Dependencies: pin exact versions with hashes; no new dependency without noting why in the PR.
- Frontend: TypeScript strict, React + Vite, no `dangerouslySetInnerHTML`, strict CSP, no third-party scripts on
  `checkout-web`.

## 6. Definition of done (per task)

- [ ] Behaviour matches the spec; spec updated if it changed.
- [ ] Unit tests for logic, integration tests against real Postgres/NATS (Testcontainers), failure-case tests.
- [ ] Coverage: ≥ 90% lines for `order-service`, `matching-service`, `verification-service`, `ledger-service`,
      `identity-service`; ≥ 80% elsewhere. State machine and matching have property-based tests.
- [ ] `make check` green; no new high/critical findings from Semgrep, Bandit, pip-audit, Trivy, gitleaks.
- [ ] Migrations are backward compatible (expand/contract) and have a tested downgrade or forward-fix note.
- [ ] Metrics, logs and traces added for new paths; alerts for new failure modes.
- [ ] Threat model row added/updated in `docs/06-security.md` if a new input, secret or trust boundary appears.

## 7. Never do

- Never add an endpoint or flag that marks an order paid manually without the review flow and audit entry.
- Never disable signature verification, TLS verification, RLS, CSRF protection or rate limits "for testing".
  Use the simulator adapter and test mode instead.
- Never store raw SMS text, OTPs, card data, Aadhaar numbers, or full bank statements.
- Never call real bank/PhonePe endpoints from tests or CI. Use recorded fixtures and the simulator.
- Never commit `.env` files, keys, certificates, or production data.
- Never weaken a security control to make a test pass. Fix the test or ask.
- Never run destructive commands against shared environments (dev/staging/prod) from a local session.

## 8. Commands (once the monorepo exists)

```
make bootstrap            # install toolchain, pre-commit hooks
make up                   # docker compose: all services + Postgres + NATS + Redis + simulator
make check SERVICE=order  # format, lint, types, tests, scans for one service
make check-all            # everything, as CI runs it
make e2e                  # end-to-end tests against the compose stack (test mode only)
make migrate SERVICE=order
```

CI must be runnable locally with the same commands (`make check-all`), because the hosted CI provider may
change (GitHub Actions minutes are currently unavailable on the founder's account).
