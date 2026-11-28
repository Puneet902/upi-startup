# 10. Testing strategy

## 1. Test pyramid and gates

| Level | Tooling | Scope | Gate |
|---|---|---|---|
| Unit | pytest, pytest-asyncio, Vitest | Pure logic: validation, state machine, matching, signing, parsing | Every PR |
| Property-based | Hypothesis | State machine, matching, slot allocation, money/UTR normalisation, chain hashing | Every PR (critical services) |
| Integration | pytest + Testcontainers (Postgres 16, NATS, Redis) | Repos, migrations, RLS, outbox/inbox, idempotency, concurrency | Every PR |
| Contract | Schemathesis (OpenAPI), JSON-Schema validation for events, Pact-style consumer tests for internal APIs | Service ↔ service and public API compatibility (N−1) | Every PR |
| Adapter fixtures | Recorded provider payloads (sanitised) | Signature verification, normalisation, error codes | Every PR |
| E2E | Playwright + API test suite against compose / dev | Full journeys in test mode | Merge to main, pre-release |
| Security | Semgrep, Bandit, pip-audit, npm audit, gitleaks, Trivy, ZAP baseline, authz matrix | Code, deps, images, running app | PR (static), nightly (DAST) |
| Load | k6 | Order create 200 rps, callback burst 500 rps, webhook backlog 1M | Pre-release, monthly |
| Chaos | Chaos Mesh in staging | Kill pods, partition NATS, RDS failover, adapter latency | Monthly game day |
| DR drill | Scripted restore | Restore backups in ap-south-2, verify ledger | Monthly (restore), yearly (full DR) |

Coverage gates: ≥ 90% line + branch on critical services, ≥ 80% elsewhere. Mutation testing (mutmut) on matching and
state machine modules monthly, target ≥ 80% killed mutants.

## 2. Mandatory test cases (must exist before the related milestone exits)

### Money and state
- Amount boundaries: 99, 100, 10_000_000, 10_000_001 paise; floats rejected; strings rejected.
- Every allowed transition succeeds; every disallowed transition is refused (generated from the transition table).
- Property: any random interleaving of `credit.observed`, `order.*`, duplicate events and restarts ends with each UTR
  matched to ≤ 1 order and each order matched to ≤ 1 credit.
- Concurrency: 50 parallel identical create requests → 1 order; 100 parallel credits for one merchant → no double match.

### Security
- Authz matrix: every route × {no auth, wrong tenant, test key on live, publishable key, each role} → expected status.
- Route policy completeness test (fails if a route has no declared policy).
- RLS: direct SQL with another tenant's settings returns zero rows.
- Callback: valid, wrong signature, replayed (old timestamp), reused nonce, oversized, wrong content type, unknown fields.
- Webhook SSRF: private IPs, IPv6 ULA, DNS rebinding, redirects, metadata IP.
- Log redaction: VPAs, phones, emails, keys, tokens never appear in captured logs.
- JWT: `alg=none`, HS/ES confusion, expired, wrong `aud`, replayed `jti` (where tracked).
- Password reset & login: no enumeration (response and timing).

### Reliability
- Outbox relay crash after publish before marking sent → duplicate event → consumers dedupe.
- NATS down during order creation → order created; event delivered after recovery.
- Consumer poison message → DLQ after max deliveries, others continue.
- Adapter timeouts → circuit opens/half-opens correctly.
- Graceful shutdown completes in-flight requests.

### Test/live isolation
- Every resource type: create in test, access with live key → 404; and reverse.
- Simulator routes absent in live router; simulator adapter refuses live connection.

## 3. Test data and fixtures
- Factories (factory-boy / custom) per service; no shared mutable fixtures; deterministic ULIDs and clocks via
  injectable `Clock` and `IdGenerator`.
- Adapter fixtures sanitised (no real VPAs/UTRs), stored under `tests/fixtures/<adapter>/` with a README of provenance.
- Never call real provider endpoints in tests; network is blocked in unit/integration runs (pytest-socket).

## 4. Writing tests with Claude
For each task: write failing tests from the spec first (including at least one failure-path test per rule), then
implement. Test names describe behaviour: `test_late_credit_creates_late_payment_case_and_does_not_confirm`.
