# Round 1: Architecture opening position (ROHAN, Principal Engineer)

> Note: I tried to do web research for this round, but the search tool hit a usage limit. Everything about specific bank APIs below comes from what I already knew and is marked **[ASSUMPTION]**. We need to check it against each bank's developer portal (ICICI, HDFC, Axis, Yes Bank) before we commit.

## TL;DR

Ship **one modular monolith** (a single Python/FastAPI process plus a worker) in **one Docker image**, backed by **Postgres only**. That means no Redis, no Kafka and no microservices in v1. The merchant runs it themselves (self-host). We run the same image multi-tenant for the cloud tier. Confirmation sources plug in as **adapters** behind one interface, and a matching engine turns noisy credit events into payment-state transitions. The Android companion is a **supported, clearly labelled "best-effort" adapter**, not the main product. Bank-API adapters are the product. Money never touches our infrastructure in either variant.

---

## 1. Overall architecture

### Self-hosted (the default and the legal default)

```
 Customer phone/desktop                    MERCHANT INFRASTRUCTURE
 ┌────────────────────┐        ┌─────────────────────────────────────────────────┐
 │ Merchant site/app  │ create │  directupi (single Docker image)                 │
 │  + checkout widget ├───────►│  ┌──────────┐ ┌──────────┐ ┌─────────────────┐   │
 │  (QR / intent)     │ intent │  │ API      │ │ Matcher  │ │ Webhook         │   │
 └────────┬───────────┘        │  │ (orders, │ │ + recon  │ │ dispatcher      ├───┼──► merchant backend
          │ upi://pay?...      │  │ refunds) │ │ engine   │ │ (HMAC, retries) │   │   (order marked paid)
          ▼                    │  └────┬─────┘ └────▲─────┘ └───────▲─────────┘   │
 ┌────────────────────┐        │       │            │ credit events │             │
 │ PhonePe/GPay/Paytm │        │  ┌────▼────────────┴───────────────┴──────────┐  │
 │  (payer PSP)       │        │  │ Postgres: orders, events, ledger, outbox,  │  │
 └────────┬───────────┘        │  │ audit_log, jobs (SKIP LOCKED queue)        │  │
          │ NPCI UPI rails     │  └────▲───────────────▲───────────────▲──────┘  │
          ▼                    │       │               │               │          │
 ┌────────────────────┐ webhook│  ┌────┴─────┐  ┌──────┴─────┐  ┌──────┴──────┐   │
 │ Merchant's bank    ├───────►│  │ Bank API │  │ PhonePe /  │  │ Companion   │   │
 │ (current a/c, VPA) │ /poll  │  │ adapter  │  │ Paytm biz  │  │ ingest      │   │
 └────────────────────┘◄───────┤  │ (mTLS)   │  │ adapter    │  │ (signed)    │   │
                               │  └──────────┘  └────────────┘  └──────▲──────┘   │
                               └────────────────────────────────────────┼─────────┘
                                                                        │ HTTPS, signed events
                                                       ┌────────────────┴───────┐
                                                       │ Android companion app  │
                                                       │ (merchant's own phone) │
                                                       └────────────────────────┘

 OURS (optional, never in the money path):
   - release registry (signed images), docs, license/plan check (soft-fail), opt-in telemetry sink
```

### Hosted "cloud" variant

This is the same image running in `MULTI_TENANT=true` mode on our infra, with Postgres row-level security keyed on `tenant_id`. The merchant's bank sends webhooks to us, and we only ever see *notifications* of credits. Money still goes payer bank → merchant bank. The legal risk changes here, because we now hold the merchant's bank API credentials and transaction data. **KABIR needs to rule on this** (DPDP Act obligations, and whether the bank will even issue API credentials to a third-party host).

---

## 2. Modular monolith, not microservices

I'll be blunt: microservices would be a mistake for a 2–4 person team, and a disaster for self-hosters. A self-hoster won't run eight containers, a broker and service discovery just to collect ₹450. Our real failure modes are wrong matches and dropped webhooks, not scale. A UPI merchant doing 10k orders a day is about 0.1 writes per second, so Postgres handles that easily.

So it's **one codebase with hard module boundaries**: each module owns its own tables, and other modules can only call it through its Python interface. No cross-module SQL. If a module ever needs to scale out (the webhook dispatcher is the likely candidate for the cloud tier), we can split it off later without a rewrite.

The image runs in two modes: `directupi api` (HTTP) and `directupi worker` (jobs). On a small VPS, `directupi all` runs both in one process.

| Module | Responsibility | API surface | Data owned |
|---|---|---|---|
| **orders** (intent) | Create payment intents, assign unique amount/ref, build `upi://` link + QR, expiry | `POST /v1/orders`, `GET /v1/orders/{id}`, `POST /v1/orders/{id}/cancel` | `orders`, `amount_slots` |
| **verifier** (adapters) | Normalise raw inputs into `CreditEvent{amount_paise, utr, payer_vpa?, note?, tr?, received_at, source, confidence}` | Internal `Adapter` interface: `ingest_webhook()`, `poll(since)`, `lookup(utr\|tr)`, `refund()` (optional capability) | `raw_events` (append-only, original payload kept) |
| **matcher / recon** | Match CreditEvents to orders, run the state machine, nightly statement reconciliation | Internal; `POST /v1/review/{id}/resolve` for manual review | `matches`, `recon_runs` |
| **ledger** | Double-entry, hash-chained record of every money-state change | `GET /v1/ledger`, export CSV/Tally | `ledger_entries` |
| **webhooks** (outbox) | Deliver `order.paid`, `order.expired`, `order.review_required`, `refund.*` with HMAC, retries, DLQ | `GET/POST /v1/webhook-endpoints`, `POST /v1/webhook-deliveries/{id}/replay` | `outbox`, `deliveries` |
| **refunds** | Record refund intents. Execute via bank payout API if the adapter supports it, else generate a "pay this VPA ₹X" task for the merchant | `POST /v1/orders/{id}/refunds` | `refunds` |
| **devices** | Companion pairing, key registry, heartbeat, revocation | `POST /v1/devices/pair`, `POST /v1/device-events` | `devices` |
| **admin/dashboard** | React/Vite SPA served by the same container. Orders, review queue, adapters, keys, health | Session auth plus API keys with scopes | `users`, `api_keys`, `audit_log` |
| **notifications** | Email/WhatsApp/Telegram alerts to the merchant (review needed, companion offline) | Internal | `notification_prefs` |
| **plugins** | Not in-process. WooCommerce/Shopify/etc. are thin clients of the public API | Public API only | — |

**Queue choice:** a Postgres `jobs` table with `SELECT ... FOR UPDATE SKIP LOCKED` (procrastinate- or pgqueuer-style). It costs us one dependency fewer and gives transactional outbox semantics for free: the order update and the webhook enqueue commit atomically.

---

## 3. State machine and matching

```
            ┌──────────── cancel ─────────────┐
 CREATED ──►AWAITING ──match(exact)──► PAID ──refund──► PARTIALLY_REFUNDED ──► REFUNDED
              │   │                      ▲
              │   └─match(ambiguous/     │ resolve
              │     wrong amount)──► REVIEW ──reject──► (event → UNMATCHED pool)
              │                          ▲
              └─ttl──► EXPIRED ──late credit──┘   (late money is never silently dropped)
 Unattached credit events ──► UNMATCHED (surfaced in dashboard daily)
```

These are terminal for *webhook semantics*, but the ledger is still mutable through compensating entries. `PAID` fires once and only once (exactly-once intent, at-least-once delivery, idempotent consumer).

**Matching, in priority order:**

1. **Bank-API reference match (strong).** When the bank adapter returns our `tr` (transaction reference) or the `tn` note echoed back, it's an exact join. **[ASSUMPTION]** Bank collection APIs for a merchant VPA usually return the merchant reference/`tr` you passed in the intent or the dynamic QR. This varies by bank and is the #1 thing to verify per bank. Some banks only issue dynamic-QR references through their own "generate QR" API, so the orders module should call `adapter.create_collect_ref()` when one is available.
2. **Unique-paise amount (weak, for SMS/notification sources).** Within a window, each open order for a VPA gets a unique `amount_paise` (₹450.00 → ₹450.07). Slots are leased in `amount_slots(vpa, amount_paise, order_id, expires_at)` with a unique index, so collisions can't happen at allocation. With 99 paise offsets per base amount and a 15-minute TTL, a merchant can have 99 concurrent open orders *at the same base price*. Past that, add ₹1 increments (merchant-configurable cap such as ±₹2), or refuse and fall back to queueing. Note: SMS rarely contains the UPI note, so the amount is often the *only* key.
3. **Corroborating signals** add confidence: payer VPA (if the order captured one), time proximity, UTR seen from a second source.

**Rules:**
- Window: credit `received_at` must fall between order `created_at` − 1 min and `expires_at` + grace (default 30 min). Late credits go to REVIEW, never auto-PAID.
- **Collision** (two candidate orders): REVIEW. Never guess.
- **Underpayment:** REVIEW (merchant can accept or refund the difference). **Overpayment:** treat as PAID if the amount is ≥ order and the reference matched strongly, and record the excess as a refundable liability. If it was only an amount match, an overpayment *is* a non-match, so it goes to REVIEW.
- **Duplicates:** UTR is globally unique. `raw_events` has a unique index on `(source, utr)`, and the matcher dedupes across sources on UTR. Two payments for one order means PAID plus an excess-refund task.
- **Confidence gating:** each adapter has a ceiling. A bank API can auto-PAID. The companion can auto-PAID only if the merchant opts in (per amount threshold, e.g. ≤ ₹2,000). Otherwise it goes to REVIEW with one-tap approve. This is the honest knob between "cheap" and "safe".

---

## 4. Tech stack

- **Python 3.12 + FastAPI + SQLAlchemy 2 / Alembic + Pydantic v2.** The founder already knows it, it's fast enough, and Pydantic models generate our OpenAPI spec, which generates the SDKs. Go would give a smaller image, but team velocity matters more.
- **Postgres 15+** as the only stateful dependency. Self-hosters can point at Supabase, Neon, RDS or the bundled container. I'd skip Supabase-specific features (auth, realtime) in the core so we stay portable, but the *cloud* tier can sit on Supabase/managed PG.
- **Dashboard:** React + Vite, built into the image and served at `/dashboard`.
- **Deploy:** `docker compose up` (app + postgres + caddy for automatic TLS) through a one-liner `curl … | sh` installer that only writes a compose file and a `.env` with generated secrets (it prints the script hash; no magic). Also a Helm chart, a Railway/Render/Coolify template, and a `.deb`-free path for people who already have a VPS. **Not serverless for the core.** The poller, the matcher and the outbox need a long-lived worker, and a cold start on webhook receipt is fine but scheduled polling at 30 s is awkward on Lambda/Vercel. A Cloudflare Worker "webhook relay" can be an optional add-on for merchants behind NAT.
- **SDKs:** generated from OpenAPI, then hand-polished: `@directupi/node`, `directupi` (PyPI), `directupi/php` (Composer). They include webhook signature verification helpers, which is the part people get wrong. **WooCommerce plugin** on the PHP SDK. **Checkout widget:** a ~15 KB vanilla JS/Web Component `<directupi-checkout order="…">`. It shows a QR on desktop, intent buttons on mobile, a countdown, and polls `GET /v1/orders/{id}/status` with a publishable, read-only key, or uses SSE.

---

## 5. Android companion app

**Purpose:** the confirmation source for merchants without bank API access, i.e. most of the long tail.

- **Sources:** prefer `NotificationListenerService` (reads PhonePe Business / Paytm for Business / GPay for Business / bank app notifications; no SMS permission). Use `READ_SMS`/`RECEIVE_SMS` only as a fallback. **Google Play restricts SMS permissions** to default-SMS-handler apps and a few exception categories, so an SMS-reading build almost certainly can't go on Play. It means sideloaded APK distribution, which hurts trust and installs. **[ASSUMPTION: verify current Play SMS/Call Log policy exceptions.]**
- **Parsing:** versioned, signed regex/template packs per bank/app, shipped as data (not app updates) from the merchant's own server. Unparsed messages are queued as "unknown format" for the merchant to tag, which also feeds new templates.
- **Doze/battery:** a foreground service with a persistent notification, an onboarding flow that asks for the battery-optimisation exemption, and OEM-specific guides (Xiaomi/Oppo/Vivo autostart kill the listener constantly). Heartbeat every 5 min. The server alerts the merchant if a device goes silent for more than 15 min during business hours.
- **Offline queue:** events are stored in an encrypted Room DB and sent with exponential backoff through WorkManager. Events carry device sequence numbers, so the server detects gaps.
- **Auth/signing:** pairing works by scanning a QR from the dashboard, which carries a one-time pairing token. The device generates an **Android Keystore** key pair (StrongBox where available) and registers the public key. Each event is signed with Ed25519/ECDSA over `{device_id, seq, ts, payload_hash}`. The server verifies the signature, the monotonic seq and clock skew. Play Integrity attestation is used where the build is on Play.
- **Tamper resistance, honestly:** we can stop *third parties* from forging events. We **cannot** stop the merchant's own phone from lying, and anyone with access to that phone can inject a fake notification or SMS (fake-SMS apps exist). The threat that matters is a *customer* spoofing, and they can't reach the phone. But a compromised or rooted phone, a malicious employee, or SIM-swap means the companion is not settlement-grade. So the companion's confidence ceiling stays below the bank API's, and the nightly bank-statement upload or recon flags discrepancies.
- **Limits:** one phone per VPA is a single point of failure (we support two devices with dedupe on UTR). Notification text changes break parsing silently. That's why we alert on parse-rate drops.

---

## 6. Security

- **Outbound webhooks:** `DirectUPI-Signature: t=<ts>,v1=HMAC-SHA256(secret, ts + "." + body)`, 5-minute tolerance, secret rotation with two active secrets, event `id` for consumer idempotency. Retries with exponential backoff over 24 h, then DLQ plus a dashboard replay.
- **Inbound bank webhooks:** verify the bank's signature/IP allowlist/mTLS as each bank specifies, and **always re-confirm with an outbound status lookup** before marking PAID. A webhook is a hint; the pull is the truth.
- **mTLS / bank credentials:** client certs and keys are stored encrypted at rest (envelope encryption, with the master key from env/KMS/Vault/age file). They're never logged and never returned by the API.
- **Idempotency:** an `Idempotency-Key` header is required on `POST /orders` and `/refunds`, stored for 24 h with a request hash.
- **API keys:** prefixed (`du_live_`, `du_test_`, `du_pub_`), scoped (`orders:write`, `refunds:write`, `read`), stored as hashes. Publishable keys can only read the status of a specific order.
- **Tamper-evident ledger:** each entry has `hash = sha256(prev_hash || canonical_entry)`. A daily anchor hash can optionally go to the merchant's email or an external transparency log. The table is append-only, enforced by DB grants (app role has `INSERT, SELECT` only, no `UPDATE/DELETE`).
- **Audit log:** every admin action, key creation, manual review decision and adapter config change, with actor, IP and before/after. It can't be turned off.
- **Least privilege:** separate DB roles for migrations vs runtime. Refund/payout capability is off by default and needs 2-person approval above a threshold (the merchant-side fraud vector is an insider issuing "refunds" to themselves).

---

## 7. Reliability and observability

- **Defence in depth for confirmation:** bank webhook (seconds) → active polling of the bank status API for each AWAITING order (every 15 s for the first 5 min, then backing off) → a **sweeper** every 5 min that pulls the bank's transaction list for the last 2 h → a **nightly reconciliation** against the full statement/MIS, which flags orphans in both directions.
- If the bank API is down: orders stay AWAITING past expiry under a `confirmation_degraded` flag instead of being expired, and the widget shows "confirming, you'll get an email". Expiring an order the customer actually paid is the worst UX we can create.
- **Observability:** Prometheus `/metrics` (match latency, unmatched count, webhook failure rate, adapter health, companion heartbeat), structured JSON logs, OpenTelemetry traces opt-in. Built-in alerts that don't need Prometheus go out by email/Telegram: adapter down, unmatched credit older than 10 min, webhook DLQ non-empty, companion silent.
- `/healthz` (liveness) and `/readyz` (DB plus migrations at head).

---

## 8. Self-host vs hosted operations

- **Releases:** SemVer images signed with cosign, published to GHCR plus a mirror. LTS line with 12-month security support.
- **Migrations:** Alembic, expand/contract only (no destructive change in the same release that stops using a column), so rollback by image tag is always safe. Migrations run automatically on start behind an advisory lock; `--no-auto-migrate` is there for cautious operators.
- **Updates:** the dashboard shows "update available" and a changelog. **No auto-update by default** (they're payment systems). A Watchtower-style opt-in is offered. Security advisories go out by email to registered installs.
- **Bank-template/adapters:** shipped inside the image, plus signed data packs for companion parsers so a bank notification format change doesn't require a full upgrade.
- **Telemetry:** **opt-in, off by default**. Version, adapter types, counts in buckets, error codes. Never amounts, VPAs, UTRs or customer data. The payload is documented and viewable in the dashboard before it's sent.
- **Licence:** core AGPL or a BSL-style licence to stop a gateway from reselling our hosted product; SDKs and plugins MIT. (MEERA/KABIR input needed.)

---

## 9. Effort and cost

**MVP** = orders + companion adapter + one bank adapter + matcher + webhooks + minimal dashboard + Node/Python SDKs + WooCommerce plugin + docker compose:

| Item | Person-weeks |
|---|---|
| Core API, data model, state machine, ledger, outbox | 4 |
| Matcher + recon + review queue | 2.5 |
| Android companion (listener, pairing, signing, OEM battery hell) | 4 |
| First bank adapter (incl. UAT and onboarding waiting) | 3 (+ calendar time we don't control) |
| PhonePe Business or Paytm adapter | 1.5 |
| Dashboard (React) | 3 |
| SDKs (Node/Python) + widget | 2 |
| WooCommerce plugin | 1.5 |
| Packaging, installer, Helm, docs, test harness with a fake bank | 2.5 |
| Security review / hardening | 1.5 |
| **Total** | **~25 person-weeks** (about 3 months for 2 engineers) |

**Infra cost per merchant:**
- *Self-host:* runs on a ₹400–800/month VPS (1 vCPU, 1–2 GB) or alongside their existing app. Postgres can be the free tier of Supabase/Neon for small merchants.
- *Our cloud:* multi-tenant, roughly ₹15–40/merchant/month at 500+ merchants (one ₹8–15k/month managed PG plus 2–3 small app nodes). The real costs are support time and bank onboarding, not compute. **[ASSUMPTION: Indian-region cloud pricing, order of magnitude.]**

---

## 10. Questions and challenges

**For ANANYA (PM):**
- What's the MVP confirmation source? My vote is to launch with *companion plus one bank*, but market only the bank-backed path as "verified". If we lead with the companion, we're just another OwnPay.
- Can we accept that the companion tier means "manual approve by default" above ₹X? That costs UX but it's honest.
- Who is the first customer: WooCommerce shops (PHP plugin first) or SaaS developers (Node first)? It changes the first 6 weeks.

**For KABIR (Risk/Compliance):**
- Does the *hosted* tier holding merchant bank API credentials and receiving transaction webhooks change our TSP status, or trigger RBI outsourcing/DPDP processor obligations?
- Will ICICI/HDFC/Axis issue collection-API credentials to a merchant who then runs *third-party open-source* software, or do they require a certified partner? This could kill the self-host plus bank-API story.
- Refunds through bank payout APIs: is initiating payouts from merchant accounts (even on their instruction) a line we shouldn't cross in v1?
- Android SMS reading: Play policy plus DPDP consent. Is sideloading acceptable to you from a trust standpoint?

**For MEERA (Growth):**
- An open-source core means self-hosters pay us nothing. Is the paid wedge the *hosted* tier, *bank-onboarding service*, or *premium adapters*? I'd keep bank adapters open (trust) and charge for hosting, support SLAs and add-ons.
- If MDR comes back on >₹2,000 (unverified), our savings pitch shrinks to the gateway platform fee. Does the pricing still work?
- Every bank adapter is weeks of integration plus partnership work. Which 2 banks cover most of our target merchants? That should drive my roadmap, not the other way around.
