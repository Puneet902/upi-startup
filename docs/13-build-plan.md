# 13. Build plan (step by step)

Build strictly in order. Each milestone has deliverables, required tests, and **exit criteria** that must all be true
before the next milestone starts. Claude: work one task (M#.#) at a time, follow CLAUDE.md §4.

Estimates assume 2 senior engineers + Claude Code. "w" = calendar weeks.

---

## M0. Foundations (w1–w3)
| Task | Deliverable |
|---|---|
| M0.1 | Monorepo skeleton (docs/12 §2), Makefile targets, pre-commit, editorconfig, CODEOWNERS, PR template with security checklist |
| M0.2 | `libs/py-common`: Settings (refuse weak secrets), JSON logger + redaction filter, error envelope, `Clock`/`IdGenerator` (prefixed ULID), money helpers (paise only) |
| M0.3 | `libs/py-common`: DB session with `SET LOCAL app.merchant_id/livemode`, base RLS migration helper, outbox table + relay worker, inbox dedupe, idempotency store |
| M0.4 | `libs/py-common`: internal JWT verify (Ed25519, aud, exp), route policy decorators, `/healthz` `/readyz` `/metrics`, OpenTelemetry setup |
| M0.5 | `contracts/events/envelope.json` + schema tooling (validate, compatibility check N−1); `contracts/openapi/public-v1.yaml` skeleton |
| M0.6 | `templates/py-service` cookiecutter; `docker-compose.yml` with Postgres, NATS (JetStream), Redis, Jaeger/Tempo, Prometheus, Grafana |
| M0.7 | CI pipeline as `make check-all` (lint, types, tests, Semgrep, Bandit, pip-audit, gitleaks, Trivy, SBOM) |
**Tests:** redaction filter, ULID/money helpers, outbox relay crash-safety, inbox dedupe, JWT negative cases, RLS helper.
**Exit:** a generated hello-service passes `make check`, publishes an event via outbox, consumes it via inbox, with
RLS active, in compose.

## M1. Identity + edge (w3–w6)
| Task | Deliverable |
|---|---|
| M1.1 | identity-service: signup, email verification, login, Argon2id, lockouts, breached-password check |
| M1.2 | 2FA (TOTP + WebAuthn), recovery codes, sessions (`__Host-` cookie), CSRF, step-up auth |
| M1.3 | Teams and roles; invite flow |
| M1.4 | API keys (test/live, sk/pk), HMAC storage, roll/revoke, introspection, JWKS + internal JWT minting |
| M1.5 | edge-gateway: key auth with cache + revocation purge, mode from key, rate limits, idempotency, body limits, header stripping, routing, error shaping |
**Tests:** authz matrix skeleton, enumeration tests, JWT confusion, rate-limit accuracy, idempotency replay.
**Exit:** a test key can call a protected echo route through edge; revoked key fails within 1 s; all security tests green.

## M2. Merchant + order + test mode end-to-end (w6–w10)
| Task | Deliverable |
|---|---|
| M2.1 | merchant-service: profile, payees (add/verify-in-test/cooling/activate), settings, allowed domains |
| M2.2 | order-service: create/get/list/cancel, state machine + DB trigger, intent URL + QR, checkout sessions, expiry scheduler, unique-amount slots |
| M2.3 | verification-service with **simulator adapter** only (test mode), credit normalisation, durable evidence |
| M2.4 | matching-service: full algorithm, attention cases, UTR claims, review resolution with maker-checker |
| M2.5 | checkout-web (test mode): QR/app buttons, SSE status, simulator buttons, stuck-payment help |
| M2.6 | `POST /v1/test/simulations` all scenarios (docs/09 §1) |
**Tests:** state machine generated tests, Hypothesis matching properties, concurrency tests, cross-mode isolation,
E2E: create → simulate paid → order paid; every simulator scenario → expected order/case state.
**Exit:** in compose, every scenario in docs/05 §5 that the simulator can produce behaves as specified, with 0 false paid
in a 10,000-run randomized property suite.

## M3. Webhooks + ledger + notifications (w10–w12)
| Task | Deliverable |
|---|---|
| M3.1 | webhook-service: endpoints, SSRF guards, signing, retries, DLQ, replay, dual-secret rolling |
| M3.2 | ledger-service: hash-chained ledger + audit log, append-only grants/triggers, anchors to S3 (locally: moto S3 with Object Lock, `deploy/local/s3`; MinIO stopped publishing images in Oct 2025), verify job |
| M3.3 | notification-service: email via SES (local: MailHog), templates, preferences, mandatory security notices |
**Tests:** signature vectors, SSRF suite, retry schedule with fake clock, chain tamper detection, notice non-optional.
**Exit:** test-mode order paid → signed webhook received by a sample merchant app; ledger chain verifies; security
events produce emails.

## M4. Dashboard + SDKs (w11–w14)
| Task | Deliverable |
|---|---|
| M4.1 | dashboard-web: auth + 2FA flows, mode toggle, orders, Needs Attention, payees, developers (keys, webhooks, logs), team, settings, audit log |
| M4.2 | sdk-node and sdk-python: orders, webhooks verify, simulations, retries, typed errors; examples (Express, FastAPI, Django) |
| M4.3 | Public docs site (quickstart, API reference from OpenAPI, guides) |
**Tests:** Playwright critical paths, axe a11y, SDK unit + contract tests against compose, shared webhook signature vectors.
**Exit:** a new developer goes from sign-up to a test-mode paid order with webhook in < 10 minutes following the quickstart
(measured with 3 people outside the team).

## M5. Risk + KYC + billing (w13–w16)
| Task | Deliverable |
|---|---|
| M5.1 | risk-service: KYC T0–T2 with vendor integration (sandbox), banned categories, abuse reports, rules engine v1, kill switch |
| M5.2 | admin-web: KYC review, abuse queue, kill switch (maker-checker), merchant lookup with masked PII |
| M5.3 | billing-service: plans, metering from live `order.paid`, invoices with GST, dunning, our own fee collection integration |
**Tests:** tier gating, kill switch < 30 s, metering exactly-once, invoice rounding, dunning never cancels live orders.
**Exit:** a merchant can be onboarded to T1, gets live keys only when the go-live checklist is green, and is invoiced
correctly in a simulated month.

## M6. PhonePe adapter + credential-service (w14–w18) — **requires gate G1 (PhonePe written eligibility)**
| Task | Deliverable |
|---|---|
| M6.1 | credential-service: envelope encryption with KMS, sign/verify/proxy APIs, allowlists, crypto-shred |
| M6.2 | PhonePe adapter: callback verification per PhonePe spec, status/transaction-list lookup, sweeps, rate limiting, NPCI peak-hour rules |
| M6.3 | Connection flow in dashboard (guided), adapter health, degraded alerts |
| M6.4 | Reconciliation jobs (15-min sweep, nightly report) |
**Tests:** recorded fixtures (valid/tampered/replayed), UAT runs against PhonePe sandbox in staging, KMS AAD tamper,
SSRF on proxy, reconciliation discrepancy detection.
**Exit:** in staging with PhonePe UAT: 500 scripted payments → 100% matched or correctly cased, p95 credit→paid < 15 s.

## M7. Production hardening (w17–w21)
| Task | Deliverable |
|---|---|
| M7.1 | Terraform for prod (3 AZ), EKS, RDS Multi-AZ, NATS R3, Redis, KMS, Cloudflare, Linkerd, Kyverno, Argo CD/Rollouts |
| M7.2 | Observability stack, SLO dashboards, burn-rate alerts, synthetic checks, status page |
| M7.3 | Runbooks (docs/08 §6), on-call rota, incident + CERT-In process |
| M7.4 | Load tests (k6), chaos game day, DR restore drill in ap-south-2 |
| M7.5 | External VAPT (**gate G3**) and fixes; lawyer opinion (**gate G2**); DPA, ToS, privacy policy |
**Exit:** all gates passed; SLOs met in a 2-week staging soak; zero open high/critical findings.

## M8. Pilot and launch (w21–w24)
- 10 design partners (coaching centres + online stores) in live mode with monitoring; weekly review.
- Public launch of test mode + waitlist for live; open-source SDKs; WordPress/WooCommerce plugin starts (Phase 2).
**Exit:** 4 weeks of pilot with 0 false paid, ≥ 99.9% webhook delivery, merchant NPS ≥ 40.

## Phase 2 (after launch)
ICICI adapter (bank_verified, status + statement APIs; needs bank written OK) → companion-android (needs Google
pre-review) → WhatsApp alerts → exports → WooCommerce/Shopify → refund records → second bank.
