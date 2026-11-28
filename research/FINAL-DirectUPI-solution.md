# DirectUPI: Final Solution Document

**Prepared by:** Ananya (Product Manager and moderator), synthesising a three-round discussion with Kabir (Risk & Compliance), Rohan (Principal Engineer) and Meera (Growth & Business).
**Date:** 28 Nov 2026
**Status:** Recommendation to the founder. Key regulatory, bank and market facts were web-checked on 28 Nov 2026 (see Appendix C); items still marked **[verify]** or **[assumption]** must be checked before it goes into a contract, a pitch deck or code (see Appendix B).

---

## 1. Executive summary

### The optimum solution in plain words

We will **not** build a payment gateway. We will build **open-source software that lets an Indian business collect UPI payments straight into its own bank account, and then proves those payments actually arrived.**

The UPI link itself (`upi://pay?...`) is free and anyone can generate it. Hobby projects already do. What nobody does well is the hard part: **reliable confirmation, matching each payment to the right order, handling stuck and wrong payments, reconciling with the bank, and keeping scammers out.** That is our product.

How it works:
1. The merchant runs our software (one Docker container) on their own server, or we run it for them.
2. When a customer checks out, our software creates an order with a unique reference and shows a UPI QR code (desktop) or "Pay with PhonePe / GPay / Paytm" buttons (phone).
3. The customer pays from their UPI app. **The money goes from the customer's bank to the merchant's own bank. It never touches us.**
4. Our software learns about the payment from the **merchant's own bank API** (strongest), from **PhonePe Business** (strong), or later from an **Android companion app** that reads payment notifications on the merchant's phone (best-effort, capped at ₹2,000 for auto-confirmation).
5. A matching engine links the credit to the order. Only then does the merchant's app get a signed `order.paid` webhook. Anything doubtful goes to a "Needs attention" queue for a human. We never guess.

### One-line pitch

> **"UPI payments straight into your own bank, confirmed by your bank. No gateway holding your money, no settlement wait, no per-transaction fee. Self-host in 10 minutes."**

Supporting line for price-sensitive buyers: *"Keep your gateway for cards and EMI. Route UPI through us and stop paying ~2% on it."*

### Who it's for first
- **Distribution:** Indian developers (open-source launch, GitHub, dev communities).
- **First revenue:** registered coaching/tuition centres, then GST-registered WooCommerce stores, served through a hosted pilot and a paid bank-onboarding service.

### How we make money
Flat monthly plans for hosting, support, setup and add-ons. **Never a percentage of payment value.** The open-source core, including bank adapters, is free.

### Final verdict: GO, with three hard gates

| Gate | What must be true | When |
|---|---|---|
| **G1: Bank access** | At least one bank (ICICI, Yes, IDFC First or AU SFB) confirms in writing that a current-account merchant can use its UPI collection API / webhooks with third-party (our open-source) software | Within 30 days, **before** we build the bank adapter in earnest |
| **G2: Legal opinion** | A fintech lawyer gives a written opinion that both the self-hosted and the hosted models keep us a technology service provider (TSP), not a Payment Aggregator | Before any hosted merchant goes live (month 4–5) |
| **G3: Security** | External VAPT passed; secure defaults, abuse lane and kill switch in place | Before hosted launch |

If G1 fails across all banks within 3 months, we fall back to PhonePe Business plus the companion app, re-scope to the hobby tier, and seriously consider the fallback pivot (Section 17). If G2 says hosted is unsafe, we sell **managed self-host** instead, at about 65–70% lower revenue.

**Realistic expectations:** with 2 dedicated engineers, the open-source v0.1 ships at about **week 13**. A paid hosted pilot with 10 design partners starts around **month 5**. Base case is **~200 paying merchants and ~₹25 L ARR at month 12, ~₹3.3 Cr ARR at month 36**. That's a solid, capital-efficient business, not a quick unicorn. Pre-revenue spend for the first 6 months is about **₹27–42 L** (Section 16).

---

## 2. Problem, users and first segment

### The problem
- **Gateways charge for something that's free on the rails.** UPI person-to-merchant (P2M) payments from bank accounts carry zero network MDR (government mandate since Jan 2020), yet gateways charge ~2% + GST as a platform fee. Introductory 0% offers (e.g. Razorpay's 90 days / ₹5 lakh GMV) expire.
- **Gateways hold the money.** Funds sit in the gateway's nodal account and settle T+1/T+2, and merchants are exposed to risk holds.
- **Static QR is free but blind.** Small merchants already take UPI via a static QR and check SMS or the PhonePe Business app by hand: "Who sent ₹1,500? Was it Priya's fee?" There's no matching, no order system and no reconciliation.
- **The hobby zero-fee projects aren't trustworthy.** YouPI, PipraPay, OwnPay, FreeUPI, Knit Pay UPI and others rely on SMS or Gmail parsing. Their own docs say this is not a settlement guarantee. There's no reconciliation, no refund flow, no fraud controls and no company behind them.

### Jobs to be done
- **Developer:** "When my customer pays, I want to collect via UPI straight into my bank and get a confirmation my backend can trust, without a 2% cut or a settlement wait."
- **Merchant:** "When money comes in, I want to know automatically who paid and for what, chase people who haven't paid, and give my accountant clean records."

### Personas

| Persona | Who | Main pain | What they need from us | When we serve them |
|---|---|---|---|---|
| **Arjun, developer** | Indie / small-team dev building SaaS, course sites, booking apps (Node, Python, PHP) | 2% fee, KYC friction, settlement wait | Stripe-like API, Docker, signed webhooks, sandbox | v0.1 (self-host) |
| **Coaching centre owner** | Registered tuition/coaching centre, 100–2,000 students, fees ₹3,000–15,000/term | Matching fee payments to students; chasing unpaid dues | Payment links, per-student dues list, reminders, auto-matching | Hosted pilot (month 5) |
| **WooCommerce store** | GST-registered D2C store on WordPress | Gateway fee on UPI-heavy sales | Plugin + hosted backend (shared hosting can't run Docker) | Month 5–6 |
| **Lakshmi, micro-merchant** | Home bakery, salon, Instagram seller with personal/light-KYC account | "Who paid?" | Phone-first, no server, no bank API | Phase 2 (companion + hosted), only if KYC'd |
| **Vikram, mid-size finance head** | ₹50 L–5 Cr/month, current account at a major bank | Fees at scale, reconciliation, Tally, audits | Multi-bank, SLA, audit exports | Phase 3 (Enterprise) |

### First segment: the agreed resolution
- **Developers are the distribution wedge.** They self-host, which is also our legal shield (we never touch funds), they tolerate rough edges, and they spread tools for free. They are **not** the revenue wedge: most will self-host for free (Meera).
- **Coaching/education with a registered entity is the first revenue vertical.** Recurring fees, chronic unpaid dues, identifiable and low fraud (Kabir endorses it), and fees large enough that the saving matters.
- **WooCommerce (GST-registered) comes next**, together with the hosted cloud, because shared WordPress hosting can't run our server.
- **We do not target** rejected-category merchants, "accept payments without KYC" seekers, or merchants fleeing gateway freezes. That population brings fraud and gets our merchants' bank accounts frozen.

**Success is measured on paying coaching/Woo merchants and bank-verified activations, not GitHub stars** (Meera's point, accepted).

---

## 3. What makes us unique

### Comparison table

| | Razorpay / Cashfree / PayU / PhonePe PG | PhonePe Business / Paytm for Business (static QR app) | Hobby SMS/Gmail projects (YouPI, PipraPay, OwnPay, FreeUPI, Knit Pay…) | **DirectUPI** |
|---|---|---|---|---|
| Where money goes | Gateway nodal account → merchant (T+1/T+2) | Merchant account | Merchant (often a personal VPA) | **Merchant's own bank, instantly** |
| UPI fee | ~1.75–2% + GST (promos expire) **[verify]** | Free | Free | **No per-transaction fee; flat SaaS plan or free self-host** |
| Who holds data | Gateway | Provider | Merchant | **Merchant (self-host) or us as processor (hosted, India region)** |
| Confirmation source | Gateway (reliable) | Provider app (reliable, but no API into your order system for most) | SMS / email parsing (fragile) | **Bank API → provider API → device, each labelled with its trust tier** |
| Order matching to your app | Yes | No | Basic, amount-only | **Reference match + unique-amount fallback + review queue** |
| Stuck-payment / UTR flow | Gateway support | None | None | **Built in, bound to payee/amount/time** |
| Reconciliation | Gateway reports | Settlement list | None | **Nightly bank statement reconciliation, orphans flagged both ways** |
| Refunds | Gateway pushes money | Manual | None | **Recorded and tracked; the merchant pays back from their own bank (v1)** |
| Fraud / abuse controls | Strong (they're licensed PAs) | Provider-side | None | **Tiered KYC (hosted), banned categories, kill switch, signed events, caps** |
| Self-hostable / open source | No (Juspay Hyperswitch routes, but still to gateways) | No | Yes | **Yes (AGPL core, MIT SDKs)** |
| Licensing burden on us | RBI PA licence | Licensed entity | None (and no accountability) | **None (TSP), never touches funds; legal opinion required** |
| Company and support behind it | Yes | Yes | Usually a solo maintainer | **Yes: SLA plans, published reliability stats** |

### The three things nobody else combines
1. **Direct money, by architecture.** The VPA in every QR is the merchant's own bank-issued merchant VPA. There is no DirectUPI account, wallet or payout feature anywhere in the system.
2. **Honest, tiered confirmation.** Every payment carries a badge: *Bank-verified*, *Provider-verified* or *Device-observed (beta)*. Auto-confirmation limits depend on the tier. No one else is this honest about how sure they are.
3. **Production plumbing.** Reconciliation, review queue, stuck-payment flow, signed webhooks, hash-chained ledger, audit log and fraud controls. This is what separates "a weekend project" from "software I'd put my revenue on".

Our moat isn't the code, which is open. It's **bank integrations, which take months each; trust and brand ("the company that never touches your money", with published accuracy numbers); workflow lock-in through dues, GST and Tally; and distribution partners (CAs, vertical software vendors).**

---

## 4. Product scope

### MVP: v0.1 open-source public beta (week 13)
- Self-hosted server: one Docker image (`all-in-one` with embedded Postgres, or bring your own Postgres).
- Orders API with UPI intent links, dynamic QR, expiry and the ₹1 lakh per-transaction cap.
- Hosted checkout page at `/pay/{order}`, plus an embeddable `<directupi-checkout>` web component.
- **Confirmation sources:** (1) **one bank collection API adapter** (bank chosen by the G1 calls) and (2) **PhonePe Business adapter**, if its merchant API/callback access is confirmed **[verify]**. If PhonePe access isn't available, the companion app beta moves into its slot.
- Matching engine, payment state machine, trust tiers and caps, review queue.
- Stuck-payment UTR claim flow.
- Refunds: record-only (generate a merchant-to-payer UPI link and track it).
- Signed webhooks with retries, replay and a dead-letter queue.
- Minimal dashboard: setup checklist, today's collections, payments table with tier badges, "Needs attention" queue, CSV export, audit log.
- Security: owner 2FA, VPA-change 24h hold, secure-start checks, API key scopes.
- Python and Node SDKs; `directupi` CLI (`init`, `doctor`, `test-payment`, `adapter`, `logs`).
- Fake-bank simulator and test mode with a "simulate payment" button.
- Acceptable-use licence clause.

### v0.2 / Phase 1.5 (months 4–6)
- **Android companion app, notification-listener-only build on Google Play**, beta, labelled "Device-observed". Sideloaded SMS build only for named design partners, signed, with a published checksum.
- **Hosted cloud (closed pilot)** for 10 design partners, behind gates G2 and G3: multi-tenancy, KMS-held credentials, India-region hosting, tiered KYC, risk score, kill switch, billing, abuse lane.
- **Managed self-host** offering.
- **WooCommerce plugin** (thin client of the public API, PHP SDK).
- **Fee-dues reminders** (email first, WhatsApp utility templates) for the merchant's own receivables.
- PHP SDK.

### Phase 2 (months 6–12)
- Public hosted cloud (Growth / Business plans).
- Second and third bank adapters; Paytm for Business adapter.
- GST invoices, Tally / Zoho export.
- Merchant mobile view (PWA) for Lakshmi-type users: type an amount, show a dynamic QR, see "Priya paid ✓".
- Two-source agreement for device tier above caps (SMS + notification), if data shows we need it.
- Helm chart.

### Phase 3 (month 12+)
- Enterprise tier for Vikram: multi-entity, multi-bank, audit exports, custom adapters, SLA.
- UPI AutoPay via bank mandates (where the merchant's bank supports it).
- Payment links over WhatsApp at scale; CA/accountant partner portal.
- Bank partnership programme (we refer current-account openings; the bank gives a fast API onboarding track).
- Refund via bank payout API, **only** if legal review allows it and only to the original payer VPA, capped at the original amount, with maker-checker approval and bank-side limits.

### Explicitly NOT doing
- Holding, pooling, splitting, netting or settling funds. No wallet, no payouts in v1, no marketplace split payments, ever (Payment Aggregator territory).
- Issuing VPAs, or routing payments through any DirectUPI VPA.
- Collect / pull requests (NPCI has restricted P2P collect; we use intent and QR only).
- Card, netbanking or EMI payments (merchants keep a gateway for those).
- Screenshot upload as proof of payment.
- Lending, loan referrals or credit scoring (not before month 24, and only after legal sign-off). **Companion data is never used for lending.**
- Loan-EMI collection or recovery-agency use.
- Free hosted tier (fraud and support sink; replaced by a 14-day trial).
- iOS companion app (iOS doesn't allow reading other apps' notifications or SMS).
- Shopify app until Shopify India's alternative-payment rules are checked **[verify]**.

---

## 5. Architecture

### It's a modular monolith, deliberately
**One codebase, one Docker image, Postgres as the only stateful dependency.** There's no Kafka, no Redis and no microservices in v1.

Why:
- **Self-hosters won't run eight containers** and a message broker to collect ₹450. "One `docker run`" is a product feature.
- **Scale isn't our problem.** A merchant doing 10,000 orders/day is ~0.1 writes/second. Our real failure modes are wrong matches and dropped webhooks, and a single transactional database prevents both.
- **Transactional outbox for free.** The order update and the webhook enqueue commit in one Postgres transaction, so we can't mark something paid and lose the webhook.
- **Small team.** 2–4 engineers can't operate a microservice fleet and also ship.

Modules have hard boundaries: each owns its tables, and others call it only through its Python interface (no cross-module SQL). That lets us split pieces out later without a rewrite.

**Could become separate services later (hosted cloud only):** the webhook dispatcher (highest fan-out), the bank-credential service (isolation for security: no human read path), adapter workers per bank (rate limits, cert handling), and the notification sender.

### Architecture diagram

```
 PAYER (phone / desktop)                       MERCHANT INFRASTRUCTURE (self-host)  or  OUR INDIA-REGION CLOUD (hosted)
 ┌──────────────────────────┐   1. create    ┌────────────────────────────────────────────────────────────────────┐
 │ Merchant website / app   ├──────order────►│  directupi  (ONE Docker image: `api` + `worker` modes)             │
 │  + /pay/{order} page or  │◄──link/QR──────┤                                                                    │
 │  <directupi-checkout>    │                │  ┌─────────┐ ┌──────────┐ ┌──────────┐ ┌───────────┐ ┌──────────┐ │
 └────────────┬─────────────┘                │  │ orders  │ │ checkout │ │ matcher  │ │ webhooks  │ │ security │ │
              │ 2. upi://pay?pa=MERCHANT_VPA │  │         │ │ + UTR    │ │ + recon  │ │ (outbox)  │ │ 2FA, VPA │ │
              ▼    &am=…&tr=REF              │  └────┬────┘ └────┬─────┘ └────▲─────┘ └─────┬─────┘ └──────────┘ │
 ┌──────────────────────────┐                │       │           │            │             │ 6. signed         │
 │ PhonePe / GPay / Paytm   │                │  ┌────▼───────────▼────────────┴─────────────┴──────────────────┐ │   order.paid
 │ (payer's UPI app)        │                │  │ POSTGRES: orders, amount_slots, raw_events, utr_claims,      │ ├──────────► Merchant backend
 └────────────┬─────────────┘                │  │ matches, ledger (hash-chained), outbox, audit_log, jobs      │ │            (fulfil order)
              │ 3. NPCI UPI rails            │  └────▲──────────────────▲───────────────────▲──────────────────┘ │
              ▼   MONEY: payer bank → merchant bank (never via DirectUPI)                  │                    │
 ┌──────────────────────────┐ 4a. webhook /  │  ┌────┴───────┐    ┌─────┴──────┐     ┌──────┴──────┐            │
 │ MERCHANT'S BANK          ├──statement────►│  │ Bank API   │    │ PhonePe    │     │ Companion   │            │
 │ current a/c + merchant   │◄─bounded lookup┤  │ adapter    │    │ Business   │     │ ingest      │            │
 │ VPA                      │                │  │ (mTLS)     │    │ adapter    │     │ (signed)    │            │
 └──────────────────────────┘                │  └────────────┘    └─────▲──────┘     └──────▲──────┘            │
                                             │   5. matcher turns CreditEvents into state  │                    │
 ┌──────────────────────────┐ 4b. callback   │      changes (PAID / REVIEW / UNMATCHED)    │                    │
 │ PhonePe Business         ├────────────────┼────────────────────────────┘                │                    │
 └──────────────────────────┘                │  dashboard (React SPA at /dashboard)        │                    │
                                             └─────────────────────────────────────────────┼────────────────────┘
 ┌──────────────────────────┐ 4c. signed device events (amount, UTR, time, payer handle)   │
 │ Android companion app    ├─────────────────────────────────────────────────────────────┘
 │ (merchant's own phone)   │   reads bank / PhonePe Business notifications on-device
 └──────────────────────────┘

 OURS, never in the money path: signed release registry, signed parser packs, docs,
 opt-in telemetry (off by default), and in hosted mode the cloud/ package (signup, KYC, billing, kill switch).
```

### Deployment modes

| Mode | Who runs it | Where data lives | Who holds bank API credentials | Our legal posture | Price |
|---|---|---|---|---|---|
| **Self-hosted (open source)** | Merchant / their developer | Merchant's server | Merchant | Pure software vendor; cleanest | ₹0, or Self-host Pro ₹4,999/mo for SLA |
| **Managed self-host** | We deploy and maintain it in the **merchant's own** cloud account or VPS, via a scoped, logged access role they can revoke | Merchant's account | Merchant's account (we have break-glass access only, logged) | Service provider; legal fallback if hosted is ruled unsafe | ₹14,999 setup + ₹1,499/mo |
| **Hosted cloud** | Us, multi-tenant (`MULTI_TENANT=true`), India region (AWS Mumbai/Hyderabad or an Indian provider) | Our India-region Postgres with row-level security + per-tenant keys | Us, in a KMS-backed credential service with no human read path | TSP and **DPDP data processor**; needs G2 + G3 and bank consent | ₹799 / ₹2,499 / Enterprise |

Same image in all three modes. Cloud-only pieces (signup, KYC, risk score, billing, kill switch) live in a separate `cloud/` package that isn't in the open-source image.

### Modules

| Module | Responsibility | Data owned | MVP? |
|---|---|---|---|
| **orders** | Create payment intents, assign reference and (for device tier) a unique amount, build `upi://` link and QR, expiry, ₹1 lakh cap, trust level and caps | `orders`, `amount_slots` | v0.1 |
| **checkout** | Hosted pay page: QR / intent buttons, countdown, payee-name check, "Checking with bank…", UTR entry after timeout, "Report this merchant" link; CSP + SRI | (reads orders) | v0.1 |
| **adapters (verifier)** | Normalise each source into a `CreditEvent {amount_paise, utr, payer_vpa?, ref?, received_at, source, tier}`. Small interface: `verify_webhook`, `parse_webhook`, `lookup`, `list_credits`, optional `create_dynamic_qr`, `capabilities` | `raw_events` (append-only, original payload) | v0.1: 1 bank + PhonePe Business; companion ingest v0.2 |
| **utr_claims** | Payer-submitted UTRs as **hints only**; each triggers one bank lookup / source search | `utr_claims` | v0.1 |
| **matcher / recon** | Match events to orders, run state machine, apply tier ceilings, sweeper, nightly statement reconciliation, review queue | `matches`, `recon_runs` | v0.1 |
| **ledger** | Double-entry, hash-chained, append-only record of every money-state change; CSV/Tally export | `ledger_entries` | v0.1 (Tally export Phase 2) |
| **webhooks (outbox)** | Deliver `order.paid`, `order.review_required`, `order.expired`, `refund.*` with HMAC, retries over 24h, DLQ, replay | `outbox`, `deliveries` | v0.1 |
| **refunds** | Record refund intent, generate merchant→payer UPI link, match the refund's confirmation. **No payout API in v1** | `refunds` | v0.1 |
| **security** | Owner TOTP 2FA, VPA-change workflow with 24h hold, secure-start checks, API keys/scopes | `users`, `api_keys` | v0.1 |
| **audit** | Every admin action, key change, review decision, adapter config change; can't be disabled | `audit_log` | v0.1 |
| **devices** | Companion pairing, public-key registry, heartbeat, sequence-gap detection, revocation | `devices` | v0.2 |
| **notifications** | Email / Telegram / WhatsApp alerts to the merchant (review needed, adapter down, companion silent); later dues reminders | `notification_prefs`, `reminders` | Alerts v0.1 (email); reminders v0.2 |
| **dashboard** | React SPA served by the same container | — | v0.1 (thin) |
| **cloud/** (closed source) | Signup, tiered KYC, risk score, kill switch, billing, abuse handling | `tenants`, `kyc`, `risk` | v0.2 (hosted pilot) |
| **plugins** | WooCommerce etc. as thin clients of the public API; not in-process | — | v0.2 |

---

## 6. Total workflow

### 6.1 End-to-end payment flow

1. **Order created.** The merchant backend calls `POST /v1/orders` (`amount`, `merchant_ref`, an `Idempotency-Key`). DirectUPI:
   - Rejects amounts above ₹1 lakh (higher caps only for correctly categorised merchants, Phase 3).
   - Assigns an internal reference (`tr`). If the bank adapter supports dynamic QR, it asks the bank for a bank-issued QR reference **[verify per bank]**.
   - If the only available source is the device tier, it also leases a **unique paise amount** (₹450.00 → ₹450.07) from `amount_slots`.
   - Returns `checkout_url`, `upi_link`, `qr_svg`, `expires_at` (default 15 minutes).
2. **Payer sees checkout.** Phone: app buttons that open `upi://pay?pa=<merchant VPA>&pn=<name>&am=<amount>&tr=<ref>&tn=<note>&cu=INR`. Desktop: large QR plus a countdown. The page tells the payer to check that the payee name in their UPI app matches the merchant name shown.
3. **Payer pays** in their UPI app. Money moves payer bank → merchant bank over NPCI rails.
4. **Payer returns.** The page shows **"Checking with bank…"**. We **never** show success based on the UPI app's return or a screenshot.
5. **Confirmation arrives** through one or more sources:
   - **Bank webhook** (seconds); always re-confirmed with one outbound lookup before PAID ("a webhook is a hint; the pull is the truth").
   - **PhonePe Business callback** (seconds).
   - **Companion event** (seconds to a minute, v0.2).
   - **Sweeper:** pulls the bank transaction list / statement every 10–15 minutes (one call per merchant, not per order).
6. **Matching.** The matcher creates a match and moves the order to PAID, REVIEW or leaves the credit UNMATCHED (rules below).
7. **Webhook.** In the same transaction as PAID, an `order.paid` event is written to the outbox. The dispatcher sends it signed, with retries. The event carries `confirmation_tier`, `utr` and amounts.
8. **Merchant fulfils.** The merchant backend verifies the signature using our SDK helper, checks idempotency on event `id`, and marks the order paid. The checkout page flips to success.
9. **Nightly reconciliation** compares every PAID order against the bank statement and flags orphans in both directions.

**Bank status-check discipline (NPCI/bank rate limits):** webhook first. Per-order status lookups happen **at most 3 times**: at expiry with no webhook, when a payer submits a UTR, and once at expiry + 10 minutes. A per-tenant rate limiter is configurable per bank.

### 6.2 Payment state machine

```
             ┌────────────── cancel ───────────────┐
 CREATED ──► AWAITING ──exact match (within tier cap)──► PAID ──refund──► PARTIALLY_REFUNDED ──► REFUNDED
               │   │                                      ▲
               │   └─ambiguous / wrong amount / above cap ─► REVIEW ──approve──┘
               │                                            │
               │                                            └─reject──► credit goes to UNMATCHED pool
               └─ttl─► EXPIRED ──late credit──► REVIEW   (late money is never dropped)
                          │
                          └─bank API down─► stays AWAITING with confirmation_degraded flag
                                            ("Confirming; you'll get an email") instead of expiring

 Credits that match no order ──► UNMATCHED (shown in "Needs attention", included in daily digest)
```

`order.paid` fires **exactly once** per order: at-least-once delivery, idempotent consumers, unique index on UTR.

### 6.3 Matching rules
1. **Reference match (strong).** The bank or provider returns our `tr` / dynamic-QR reference. Exact join. Whether each bank echoes `tr` is **the #1 thing to verify per bank**.
2. **Unique-amount match (weak; device tier).** An exact paise amount within the order window. 99 paise slots per base amount per 15-minute window; beyond that, ±₹1 steps up to a merchant-set limit, then refuse new device-tier orders at that price. **This only suits low-volume merchants**, and we say so.
3. **Corroboration** raises confidence: payer VPA, time proximity, same UTR seen from a second source.

Hard rules:
- **Window:** credit time between order creation − 1 minute and expiry + 30 minutes. Later credits go to REVIEW, never auto-PAID.
- **Collision** (two candidate orders): REVIEW. Never guess.
- **Underpayment:** REVIEW; the merchant accepts, asks for the difference, or refunds.
- **Overpayment:** PAID only if the reference matched strongly; excess becomes a refund task. With amount-only match, overpayment is a non-match, so REVIEW.
- **Duplicate payment** for one order: PAID + refund task for the second.
- **UTR uniqueness:** a UTR can mark exactly one order paid, once (DB unique index; can't be turned off).

### 6.4 Confirmation trust tiers and caps

| Tier | Source | Auto-confirm up to | Above the cap | Badge |
|---|---|---|---|---|
| **Bank-verified** | Merchant's bank API (webhook + lookup / statement) | ₹1,00,000 (NPCI limit) | n/a | Green "Bank-verified" |
| **Provider-verified** | PhonePe Business (later Paytm for Business) | ₹1,00,000 | n/a | Blue "Provider-verified" |
| **Device-observed (beta)** | Android companion (notification listener) | **₹2,000** by default; merchant may lower it, not raise it | **Owner** one-tap approval (not staff) | Amber "Device-observed" |
| **Payer UTR claim** | Typed by payer | **Never** confirms by itself | Triggers one lookup / search | — |

This resolves Meera's objection that a flat ₹2,000 cap would kill coaching fees (₹3,000–15,000): bank- and provider-verified payments auto-confirm in full. Only the fragile tier is capped.

### 6.5 Stuck payment / UTR flow
- After the timer expires without confirmation, the checkout page says:
  > *"We haven't received confirmation yet. **Don't pay again.** If your account was debited, enter your UPI reference number (UTR, 12 digits) below and we'll check with the bank. If the payment failed but money left your account, your bank is required to reverse it automatically, usually within one working day."*
  (Wording based on RBI's TAT harmonisation circular: auto-reversal by T+1, ₹100/day compensation by the bank after that **[verify]**. We never say "we will refund you".)
- The UTR is stored as a **claim**, bound to this order's payee VPA, amount and time window. It triggers one bank lookup or a search of companion/provider events.
- Found and matching → PAID. Found but mismatched (amount, payee, time) → REVIEW. Not found → stays in "Needs attention" with the claim attached; the payer gets an email with the status.
- A UTR already used by another order is rejected (stops a fraudster typing someone else's real UTR).

### 6.6 Refunds (record-only in v1)
- The merchant clicks **Refund** on a PAID order (full or partial, never above the original amount).
- DirectUPI generates a **merchant→payer UPI link / QR** to the original payer VPA. The merchant pays it from their own bank app.
- The refund credit/debit is matched (bank statement or manual UTR entry by the merchant) and the order moves to REFUNDED, with a `refund.completed` webhook.
- Refunds above a threshold need owner approval; every refund is in the audit log.
- **No payout API in v1** (Kabir's red line: in hosted mode it would turn our credential vault into an account-draining target).

### 6.7 Reconciliation
- **Sweeper** every 10–15 minutes over the last 2 hours of bank transactions.
- **Nightly reconciliation** against the full statement/MIS: PAID orders without a bank credit (should be impossible on bank tier; alarm), bank credits without an order (UNMATCHED), amount mismatches.
- **Device-tier audit:** merchants on companion-only can upload a bank statement (CSV/PDF parse, Phase 2) so we can measure and publish the false-positive rate.
- **Daily digest** email: collections, unmatched credits, open review items, adapter health.

---

## 7. Tech stack, SDKs and companion app

### Tech stack

| Layer | Choice | Why |
|---|---|---|
| Language / API | **Python 3.12, FastAPI, Pydantic v2, SQLAlchemy 2, Alembic** | Founder's team already knows it; Pydantic generates the OpenAPI spec, which generates SDKs; fast enough by orders of magnitude |
| Database | **Postgres 15+ only** | Row locking (`SKIP LOCKED`) for the job queue and transactional outbox; one dependency; works with Supabase, Neon, RDS or embedded. No SQLite: two backends would double bugs in safety-critical code |
| Job queue | Postgres `jobs` table (procrastinate/pgqueuer style) | No Redis/Kafka; outbox commits atomically with order updates |
| Dashboard | **React + Vite**, built into the image at `/dashboard` | Team knows it; no separate deploy |
| Packaging | Docker image (`directupi/server`, `:all-in-one` with embedded supervised Postgres); `docker compose` with Caddy for automatic TLS; Railway/Render/Coolify templates; Helm in Phase 2 | One-command install; not serverless, because the worker, sweeper and outbox need a long-lived process |
| Releases | SemVer, **cosign-signed images**, LTS line with 12-month security support; signed `releases.json` checked daily (no identifiers, can be disabled) | Merchants can verify what they run; security banner when behind |
| Migrations | Expand/contract only; auto-run behind an advisory lock; `--no-auto-migrate` option | Rollback by image tag is always safe |
| Hosted infra | AWS Mumbai (ap-south-1) / Hyderabad (ap-south-2) or an Indian provider (e.g. E2E Networks); managed Postgres; KMS | India data residency; per-tenant envelope keys |
| Observability | Prometheus `/metrics`, JSON logs, opt-in OpenTelemetry; built-in email/Telegram alerts; `/healthz`, `/readyz` | Works for self-hosters without a monitoring stack |
| Companion | Kotlin, Android, Room (encrypted), WorkManager, Android Keystore | Native APIs for notification listening, background reliability and hardware-backed keys |
| Licence | **AGPL core**, MIT SDKs/plugins, acceptable-use clause | Stops a gateway reselling our hosted product without opening theirs; SDKs free to embed |

### SDKs
- **Python** (`pip install directupi`), **Node** (`npm i @directupi/node`) in v0.1; **PHP** (Composer) in v0.2 for WooCommerce.
- Generated from OpenAPI, then hand-polished. Each includes **webhook signature verification helpers** (the part people get wrong), idempotency-key handling and typed errors.
- **Checkout widget:** `<directupi-checkout order="…">`, about 15 KB vanilla web component. QR on desktop, intent buttons on mobile, countdown, status by SSE or polling with a publishable read-only key.
- API keys are prefixed and scoped: `du_test_…`, `du_live_…`, `du_pub_…` (publishable: can only read one order's status).

### Companion app design (v0.2)
- **Build A (public, Google Play):** `NotificationListenerService` only. Reads PhonePe Business, Paytm for Business, GPay for Business and bank-app notifications, filtered by **package name whitelist**. No SMS permission, **no AccessibilityService ever**. Prominent disclosure and narrow declared purpose. **Policy risk (checked Nov 2026):** Google Play forbids using "alternative methods" (other permissions or APIs) to derive SMS data, so the whitelist must cover only payment-app notifications (PhonePe/Paytm/GPay Business, bank apps), never the SMS app. Play's SMS exception list does include "UPI and transaction verification" for non-default apps, case by case, so Build B could instead apply for that exception. Whether notification reading for this purpose is allowed is not settled in public policy text: get a pre-review answer from Google before relying on Build A.
- **Build B (sideloaded SMS):** only for named design partners who opt in, signed, checksum published, downloaded only from our own domain. Never marketed, never default. We don't teach the public to install SMS-reading APKs from links, because that's how banking trojans spread.
- **On-device parsing** with signed, version-pinned parser packs (verified on device, so a compromised server can't redefine "paid"). Upload only amount, UTR, time, payer handle. Never raw messages, never OTPs.
- **Pairing:** scan a QR from the dashboard (one-time token). The device generates a Keystore key pair (StrongBox where available). Every event is signed over `{device_id, seq, ts, payload_hash}`. The server checks signature, monotonic sequence (gaps detected) and clock skew. Play Integrity where available.
- **Reliability:** foreground service, battery-exemption onboarding, OEM-specific guides (Xiaomi, Oppo, Vivo, Realme). Heartbeat every 5 minutes; alert after 15 minutes of silence in business hours; checkout shows "confirmation may be delayed". Two devices per VPA supported, deduped on UTR. Expected listener uptime ~95–98% on Pixel/Samsung, ~85–95% on aggressive OEMs **[assumption; measure with design partners]**.
- **Honest limits:** we stop *third parties* forging events; we **can't** stop the merchant's own phone from lying (rooted device, malicious staff, fake-notification apps). Hence the ₹2,000 cap, owner approval above it, and statement reconciliation.
- **Targets:** false positives **0**; automatic detection ≥97% while the device is healthy (~90% overall).

---

## 8. Making it simple for users

### Developer quickstart (target: first sandbox payment in under 10 minutes)
1. `docker run` the all-in-one image. The browser opens the setup wizard.
2. The wizard asks four things: merchant VPA, display name, confirmation source (bank / PhonePe Business / "test mode for now"), and owner 2FA. It generates secrets and API keys itself.
3. Install the SDK, create an order, redirect to `checkout_url`.
4. Click "Simulate payment" in test mode and watch the signed webhook arrive.
5. When ready: `directupi test-payment 1.00` makes a **real ₹1 payment to yourself** and shows the whole loop.

We say plainly in the docs: **"10 minutes to a working sandbox. Bank onboarding takes 2–8 weeks of the bank's calendar. We can do it for you (₹4,999)."**

### Merchant journey (coaching centre, hosted pilot)
1. We do the setup with them during design-partner onboarding (bank current account + API activation, or PhonePe Business connection).
2. They upload a student list (CSV) with fees due.
3. DirectUPI creates a payment link per student per term; reminders go by email/WhatsApp ("Hi, Term 2 fee of ₹8,000 for Aarav is due on 5 Dec. Pay here: …").
4. Parents pay by UPI; money lands in the centre's bank in seconds.
5. The dashboard shows who has paid (green), who's pending, and who's overdue. CSV export goes to the accountant. Later: GST receipts and Tally export.

### Payer checkout UX
- **Phone:** amount, merchant name, "Pay with PhonePe / GPay / Paytm / Other UPI app". The amount is pre-filled. On return: "Checking with bank…" with a live spinner, then "Paid ✓, receipt sent".
- **Desktop:** big QR, exact amount, countdown (15 min), "Scan with any UPI app". The page flips automatically.
- **Trust cues:** merchant name and verified domain (hosted), "Check the payee name in your UPI app says *Sunrise Academy*", no screenshot upload, "Report this merchant" link in the footer (hosted).
- **On timeout:** the "don't pay again" message and UTR entry (Section 6.5).

### Dashboard: "Needs attention" first
The first screen after setup is the **setup checklist** (VPA ✓, confirmation source ✓, ₹1 test payment ✓, webhook ✓, 2FA ✓). After that, the home screen leads with **Needs attention**:

| Item type | What the merchant sees | One-tap actions |
|---|---|---|
| Above-cap device payment | "₹8,000 from aarav.p@okicici, Device-observed" | Approve (owner) / Reject |
| Amount mismatch | "Order #331 expected ₹8,000, received ₹7,000" | Accept as part-paid / Request difference / Refund |
| Duplicate payment | "Order #331 paid twice" | Start refund |
| Unmatched credit | "₹1,500 from priya…@ybl, no order" | Attach to order / Ignore |
| Payer UTR claim | "Payer says UTR 4321… for order #332; not yet found at bank" | Re-check / Mark reviewed |
| Health warnings | "Companion phone silent 22 min", "Bank adapter errors", "Webhook DLQ: 3" | Fix guide |

Below that: today's collections, a payments table with tier badges, refunds, export.

---

## 9. Setup guide

> These commands describe the **planned** interface for v0.1. Names may change during the build.

### Step 0: Prerequisites
- A server with Docker (1 vCPU / 1 GB RAM VPS at ~₹400–800/month is enough), or a Railway/Render/Coolify account.
- A domain or subdomain with HTTPS (e.g. `pay.yourbusiness.in`). Live mode refuses to start on plain HTTP.
- A **merchant VPA** on a business/current account (personal VPAs get flagged and frozen by banks).
- For bank-verified mode: a current account at a supported bank with UPI collection API access (or book our setup service).

### Step 1: Install

Quick try (embedded Postgres):
```bash
docker run -d --name directupi -p 8080:8080 \
  -v directupi-data:/var/lib/directupi \
  directupi/server:all-in-one
# open http://localhost:8080/setup
```

Production (recommended, pinned and verified):
```bash
mkdir directupi && cd directupi
curl -fsSLO https://get.directupi.dev/compose/v0.1.0/docker-compose.yml   # placeholder URL
cosign verify directupi/server:0.1.0 --certificate-identity-regexp '...'   # verify signed image
docker compose run --rm directupi init     # generates .env with secrets, asks for domain
docker compose up -d                       # app + postgres + caddy (auto TLS)
```

### Step 2: Configuration (`.env`, mostly generated by `init`)

| Variable | Example | Notes |
|---|---|---|
| `DIRECTUPI_MODE` | `test` / `live` | Start in `test` |
| `PUBLIC_URL` | `https://pay.yourbusiness.in` | Must be HTTPS in live mode |
| `DATABASE_URL` | `postgresql://…` | Omit for all-in-one; or Supabase/Neon/RDS |
| `DIRECTUPI_MASTER_KEY` | (generated, 32 bytes) | Encrypts bank credentials at rest; can come from KMS/Vault/age file |
| `WEBHOOK_SECRET` | (generated, ≥32 bytes) | Server refuses to start without it |
| `MERCHANT_VPA` | `sunriseacademy@icici` | Changing it later needs owner 2FA + 24h hold |
| `MERCHANT_NAME` | `Sunrise Academy` | Must match the name the payer's UPI app shows |
| `ORDER_TTL_MINUTES` | `15` | |
| `DEVICE_AUTOCONFIRM_MAX_INR` | `2000` | Can be lowered, not raised |
| `TELEMETRY` | `off` | Opt-in only |

### Step 3: Owner account and 2FA
Open `https://pay.yourbusiness.in/setup`, create the owner account, scan the TOTP QR. Live mode won't start until 2FA is enrolled.

### Step 4: Connect a confirmation source

Bank adapter (example: ICICI; exact steps depend on the bank's API portal **[verify]**):
```bash
docker compose exec directupi directupi adapter add icici \
  --client-id "$ICICI_CLIENT_ID" \
  --cert /secrets/icici-client.pem --key /secrets/icici-client.key
docker compose exec directupi directupi adapter show-webhook icici
# → register https://pay.yourbusiness.in/v1/adapters/icici/webhook in the bank portal,
#   give the bank your server's static IP for whitelisting, complete the bank's UAT.
```

PhonePe Business (if supported):
```bash
docker compose exec directupi directupi adapter add phonepe-business   # opens an OAuth/credential flow
```

Companion app (v0.2): install **DirectUPI Companion** from Google Play on the phone that receives payment notifications → Dashboard → Devices → "Pair phone" → scan QR → grant notification access → follow the battery-optimisation guide for your phone brand.

### Step 5: Check health
```bash
docker compose exec directupi directupi doctor
# ✓ HTTPS public URL   ✓ secrets strong   ✓ clock skew < 30s
# ✓ adapter icici: webhook reachable, last lookup OK
# ✓ owner 2FA enabled  ✗ no test payment yet
```

### Step 6: Integrate your app (Python example)
```python
from directupi import DirectUPI, verify_webhook

client = DirectUPI(api_key="du_test_...", base_url="https://pay.yourbusiness.in")

order = client.orders.create(
    amount_inr="8000.00",
    merchant_ref="fee-aarav-term2",
    customer={"name": "Aarav P", "email": "parent@example.com"},
    idempotency_key="fee-aarav-term2-v1",
)
redirect(order.checkout_url)   # or render order.qr_svg / order.upi_link yourself

# Webhook endpoint
def directupi_webhook(request):
    event = verify_webhook(request.body, request.headers["DirectUPI-Signature"], WEBHOOK_SECRET)
    if event.type == "order.paid":
        mark_fee_paid(event.data.merchant_ref, utr=event.data.utr,
                      tier=event.data.confirmation_tier)   # store the tier
    return 200
```

Node is equivalent (`import { DirectUPI, verifyWebhook } from "@directupi/node"`).

### Step 7: ₹1 real test payment
```bash
docker compose exec directupi directupi test-payment 1.00
# shows a QR → pay ₹1 from your own UPI app → watch: AWAITING → bank webhook → lookup → PAID → webhook delivered
```
(The ₹1 lands in your own account; refund it to yourself via the dashboard to test the refund flow.)

### Step 8: Go-live checklist
- [ ] `DIRECTUPI_MODE=live`, live API keys issued, test keys removed from production code
- [ ] `directupi doctor` all green
- [ ] Real ₹1 payment confirmed via the **bank or provider** tier (not only device)
- [ ] Your webhook handler verifies signatures and is idempotent on event `id`
- [ ] Your app doesn't treat "returned from UPI app" as paid
- [ ] Merchant name matches the name shown in UPI apps for your VPA
- [ ] Alert email/Telegram configured; you received a test alert
- [ ] Owner and one backup admin have 2FA; staff have restricted roles
- [ ] Backups of the Postgres volume scheduled
- [ ] Refund flow tested once
- [ ] Privacy notice on your site mentions payment data processing (DPDP)
- [ ] You've read the acceptable-use terms (no banned categories)

---

## 10. Security

- **Secure by default, can't be misconfigured:** live mode refuses to start without a strong webhook secret, master key, HTTPS `PUBLIC_URL` and owner 2FA. UTR uniqueness is a schema constraint, not a setting.
- **Outbound webhooks:** `DirectUPI-Signature: t=<ts>,v1=HMAC-SHA256(secret, ts.body)`, 5-minute tolerance, two active secrets for rotation, event `id` for idempotency, retries with backoff over 24h, then DLQ + replay.
- **Inbound bank webhooks:** verify per bank (signature / mTLS / IP allowlist) **and** confirm with one outbound lookup before PAID.
- **Credentials:** envelope-encrypted at rest; never logged, never returned by the API. Hosted: per-tenant data keys under KMS, decryption only inside the adapter worker's role, **no human role can decrypt**; credential service isolated from the rest.
- **VPA-change protection:** owner TOTP, 24h hold (old VPA stays active), email/SMS to the owner, cancellable, audited. Live API keys can't change the VPA.
- **API keys:** prefixed, scoped, stored as hashes; publishable keys read one order's status only. `Idempotency-Key` required on order and refund creation.
- **Tamper-evident ledger and audit log:** hash-chained, append-only at the DB-grant level (runtime role has INSERT/SELECT only). Hosted: daily anchor hash to object storage with object lock (WORM).
- **Hosted multi-tenancy:** Postgres row-level security + app-level tenant checks + tenant-isolation tests in CI; enterprise gets a dedicated schema/DB.
- **Checkout page:** CSP, SRI, verified domain, payee-name display.
- **Companion:** hardware-backed signing keys, signed parser packs, sequence numbers, Play Integrity, no OTP reading.
- **Updates:** signed images, LTS, security banner; a signed **revocation list** can only make an old version *more* conservative (stop auto-PAID, fall back to review), never less.
- **Compliance hygiene (hosted):** CERT-In incident reporting within 6 hours and 180-day log retention in India **[verify scope]**; external VAPT before launch, then yearly.
- **Least privilege:** separate migration and runtime DB roles; owner-only approvals for above-cap device payments and large refunds; break-glass access for our ops staff, logged.

---

## 11. Scam and fraud handling

### Threat model

L = likelihood, I = impact.

| # | Threat | L | I | Control |
|---|---|---|---|---|
| 1 | Fake payment screenshots | H | H | Screenshots never accepted; only bank/provider/device events confirm; client return shows "Checking with bank" |
| 2 | Spoofed / forwarded SMS or fake notifications | H | H | Play build reads notifications from whitelisted packages only; SMS build partner-only with DLT sender whitelist; UTR required; device tier capped at ₹2,000, owner approval above; statement reconciliation |
| 3 | Rooted phone / malicious staff with the companion phone | M | H | Root detection, Play Integrity, owner (not staff) approval above cap, two-device dedupe, nightly reconciliation |
| 4 | Forged or replayed callbacks to the merchant | H | H | HMAC + timestamp + event id; SDK verify helpers; UTR/order idempotency; mTLS/IP allowlists for bank webhooks |
| 5 | Payer types someone else's UTR | M | M | UTR claims are hints only; bound to payee, amount, time; one UTR = one order |
| 6 | Amount collisions (₹450.07 vs ₹450) | H | M | Unique-paise leasing with unique index; collisions → REVIEW; never fuzzy match |
| 7 | **Merchants running scams** (fake shops, fake investments, task scams, course/trading-tip scams) | H | **Critical** | Hosted tiered KYC, banned categories, website review for physical-goods stores, "Report this merchant" on every hosted checkout, kill switch, complaint monitoring, acceptable-use licence |
| 8 | Betting / real-money gaming, illegal forex, crypto P2P | H | Critical | Banned; keyword/domain screening; immediate kill |
| 9 | Illegal digital lending / loan-EMI collection | M | Critical | Banned unless merchant is on RBI's regulated-entity list; dues reminders limited to merchant's own receivables |
| 10 | Money mule accounts | M | H | Velocity rules, GMV-spike alerts, payer/merchant name checks, no instant high limits |
| 11 | QR swap / tampered checkout page | M | M | Dynamic signed QRs only; payee-name check prompt; CSP/SRI; verified domain |
| 12 | Phishing pages impersonating merchants | M | M | Verified hosted domain, DMARC, takedown process |
| 13 | Refund fraud / staff social engineering | M | M | Refunds only against a matched UTR, only to the original payer VPA, never above original amount, owner approval above threshold, audit log |
| 14 | Staff swapping the VPA to their own | M | H | Owner 2FA, 24h hold, notifications, immutable audit |
| 15 | Our own insider (hosted ops) | L | Critical | No human decrypt of credentials, least privilege, break-glass logged |
| 16 | Merchant dashboard / API key takeover | M | H | Mandatory 2FA, scoped keys, rotation, anomaly alerts |
| 17 | Merchant bank account frozen after a payer complaint (even honest merchants) | M | H | Educate up front; downloadable "dispute pack" (UTR, order, delivery proof); we can't prevent freezes |
| 18 | Fake charities | M | H | Donation merchants need 12A/80G or registered-trust proof |
| 19 | Compromised parser pack / server rewriting what "paid" means | L | H | Parser packs signed by us, version-pinned, verified on device |

### Merchant KYC tiers

| Tier | Applies to | Checks | Limits |
|---|---|---|---|
| **Tier 0: self-hosted OSS** | Anonymous self-hosters | None possible. Acceptable-use licence; **no "DirectUPI verified" badge** on self-hosted checkouts; our onboarding service only for KYC'd customers. Bank-API mode is gated by the bank's own KYC | Bank's limits |
| **Tier 1: hosted, provider/device mode** | Hosted merchants without bank API | Automated, under 10 minutes: PAN verification API (name match), mobile OTP, GSTIN or Udyam lookup where available, declared category, automated website/domain screening; manual review **only** for flagged or high-risk categories | ₹1 lakh/month GMV cap until 60 days of clean history; device-tier ₹2,000 auto-confirm cap |
| **Tier 2: hosted, bank-API mode** | Hosted merchants with bank API | Tier 1 + GSTIN/Udyam, current-account proof (bank KYC implied), proprietor/director PAN, website with refund policy, contact address and T&Cs, beneficial-owner declaration | Per bank limits |
| **Ongoing** | All hosted | Monthly risk score (category, business age, domain age, GMV vs declared turnover, ticket spread, new-payer share, complaints, night-time volume); re-review on spikes | — |

Verification APIs cost ~₹2–5 per check **[assumption]**.

### Banned categories (hosted and onboarding service)
Real-money gaming/betting; crypto/VDA P2P; forex trading/binary options and anything on RBI's Alert List; unregulated lending, "instant loans" and loan recovery; chit funds, MLM, ponzi-style "investment plans"; "task / part-time job" schemes; adult content; weapons; drugs/pharma without licence; tobacco/vapes (e-cigarettes are banned in India); counterfeit goods; astrology/miracle cures with prepayment (high-risk list; default refuse); unlicensed escort/dating; donations without 12A/80G or registered-trust status.

### Abuse lane and kill switch (day-one requirement for hosted)
- **"Report this merchant"** link on every hosted checkout page and receipt.
- A **named abuse owner** (initially the founder or a co-founder), **24-hour SLA** to triage reports.
- **Law-enforcement request procedure:** a documented process for police / cybercrime portal notices, data preservation and response.
- **Per-tenant kill switch:** stops new order creation and shows a neutral "This merchant is temporarily unavailable" message; existing records preserved.

### Red lines (all four agree)
1. Never receive, hold, pool, split, net or settle funds; never issue VPAs.
2. No payout capability in v1. Later only to the original payer, capped, maker-checker.
3. Never mark paid from client return, screenshot or unverified UTR entry.
4. No banned categories in hosted mode or our onboarding service; no lending or loan-recovery use.
5. Companion data is never used for lending, credit scoring or anything beyond confirmation. No OTP reading, no raw SMS upload, no AccessibilityService.
6. No "RBI approved", "licensed gateway", "guaranteed settlement", "0% forever" or "frozen-account refuge" marketing.
7. No percentage fee taken from the payment flow.

---

## 12. Legal and compliance

### Our position: technology service provider, not a Payment Aggregator
RBI's PA rules (first issued Mar 2020, now consolidated as the **RBI (Regulation of Payment Aggregators) Directions, 2025**, issued 15 Sep 2025 with categories PA-O online, PA-CB cross-border, PA-P proximity; RBI's page shows a version updated 11 Nov 2026, so read the latest text) **[verified Nov 2026]** define a PA by **pooling and settling customer funds**. A PG / technology provider that routes or processes without handling funds is unlicensed. PA status needs ₹15 cr net worth (₹25 cr by year 3), escrow and audits, which is out of reach for us.

| We stay a TSP if… | We become a de facto PA if… |
|---|---|
| Money goes payer bank → merchant's own account via the merchant's own VPA | Money lands in any account or VPA we control, even briefly |
| The merchant contracts directly with its bank | We sign with the bank and sub-onboard merchants under us |
| We only read credit notifications / status | We settle, split, net fees or run refunds from a pool |
| Our fee is a flat SaaS subscription, invoiced separately | Our fee is deducted from the flow or charged as an MDR substitute |
| Our copy says "software" and "confirmation" | Our copy says "gateway", "we collect for you", "guaranteed settlement" |

Kabir's Round 2 view: **hosted cloud doesn't make us a PA**, because seeing data and holding API credentials isn't handling funds. Hosted's real constraints are contractual (banks) and data-protection.

### NPCI rules
- Use **intent links and dynamic QR only**. NPCI stopped P2P collect requests from 1 Oct 2025 (circular of 29 Jul 2025). Merchant (P2M) collect still exists, but we don't need it **[verified]**.
- **₹1 lakh per-transaction default cap.** From 15 Sep 2025 (circular of 28 Aug 2025), certain merchant categories get ₹5 lakh per transaction and up to ₹10 lakh a day: capital markets, insurance, GeM, travel and tax payments. Education/coaching is not in that list, so assume ₹1 lakh **[verified via news; confirm on npci.org.in]**.
- **Status-check API throttling:** NPCI's circular of 21 May 2025 (in force from 1 Aug 2025) caps 10 high-volume APIs. Non-customer-initiated calls are restricted in peak hours (10:00–13:00 and 17:00–21:30). So: webhook-first, ≤3 lookups per order, and run statement sweeps outside peak hours **[verified via news]**.
- **Merchant VPAs only.** Personal VPAs receiving commercial volume get flagged/frozen. Small merchants can be onboarded on light-KYC accounts within limits.
- **MDR:** bank-account UPI P2M at zero MDR since Jan 2020. A proposed **0.4% MDR on P2M payments above ₹2,000** was due on 15 Oct 2026 but was **put on hold two days before**, with reports it may slip past the 2027 state elections. The proposal exempts small merchants (up to ₹1 lakh/month via UPI QR) **[verified Nov 2026; no notified policy yet]**. If true, the merchant's bank charges it even on direct payments, and our saving shrinks to the gateway markup. Our pitch never says "0% forever".

### DPDP Act 2023 and Rules
- DPDP Rules notified 13–14 Nov 2025. Consent Manager rules apply from about Nov 2026; **most obligations (notice, consent, security, breach reporting, deletion) apply from 13 May 2027**. Our hosted launch should be built DPDP-ready from day one **[verified via PIB and law-firm notes]**; penalties up to ₹250 cr.
- **Self-hosted:** the merchant is the data fiduciary; we ship privacy-protective defaults.
- **Hosted:** we are a **data processor**. We need a DPA with each merchant, India-region storage, deletion on exit and breach notification.
- **Companion:** on-device parsing, whitelisted sources, minimal upload (amount, UTR, time, payer handle), explicit consent with purpose statement.

### Google Play
- Notification-listener build: plausibly listable with prominent disclosure **[verify current policy]**.
- READ_SMS restricted to default SMS handlers plus discretionary exceptions **[verify]**. Hence the SMS build is partner-only.
- No AccessibilityService. If Play rejects Build A, the companion becomes design-partner-only and we lean on PhonePe Business.

### Bank agreements
- **Merchant-direct model (default):** each merchant signs with its bank; the bank approves the merchant's deployment (IP whitelist, client cert, UAT). Slower (3–8 weeks per merchant **[assumption]**) but legally cleanest.
- **Partner/empanelment model (later):** a technology partner agreement speeds onboarding but brings the RBI outsourcing framework, infosec audits and VAPT; 3–9 months **[assumption]**.
- **Hosted risk:** many banks forbid sharing API credentials with third parties without a tri-partite agreement or empanelment **[verify per bank]**. This is the most likely way hosted bank-mode gets blocked. Hence G1.

### GST and tax
Our SaaS fees attract 18% GST. Because we invoice only for software and never collect for merchants, we aren't an e-commerce operator under Section 52 (no TCS) **[verify with CA]**. Our GST-invoice add-on must make clear the merchant is the supplier.

### What a fintech lawyer must confirm (written opinion)
1. TSP status for self-hosted, managed self-host **and** hosted models.
2. That flat count-based pricing (and per-payment overage fees above plan caps) isn't treated as MDR in substance.
3. Whether our KYC/onboarding service makes us an agent of the merchant's bank or an outsourcing vendor.
4. Future payout-based refunds (Phase 3): permitted structure.
5. Dues reminders: limits under recovery/collection rules.
6. Lending referrals (not before month 24): LSP obligations.
7. ToS, acceptable-use policy, DPA and privacy policy drafting.
8. CERT-In scope for us as a SaaS provider.

### Launch gates

| Launch | Conditions |
|---|---|
| **Self-hosted OSS beta (v0.1)** | Signed webhooks, UTR idempotency, VPA-change 2FA + hold, secure-start defaults, acceptable-use licence, device tier labelled beta |
| **Bank-API tier** | Written confirmation from ≥1 bank on how third-party software (and, for hosted, third-party hosting) is permitted (G1) |
| **Hosted pilot** | All of the above + written lawyer opinion (G2) + DPA template + tiered KYC with banned-category screening + abuse lane and kill switch + per-tenant credential encryption + VAPT (G3) + CERT-In logging |
| **Public companion app** | Play approval of the notification build |
| **Lending referrals** | Not before month 24; separate legal sign-off |

---

## 13. Business model and pricing

### Principles
- **Flat monthly plans, count-based caps. Never a % of GMV.** It reinforces "we don't take a cut of your money", stays clear of MDR optics, and survives gateways going 0%.
- **Bank adapters are free and open source.** Charging for the trustworthy path while the free tier is the fragile one would turn every free-tier miss into a "DirectUPI lost my money" post. We charge for hosting, convenience, support and workflow.
- **No free hosted tier.** It's a fraud vector and a support sink. A 14-day trial instead.

### Final pricing (launch, ex-GST)

| Plan | Price | Who | Includes |
|---|---|---|---|
| **Open Source** | ₹0 (AGPL) | Developers, self-host | Full core, all adapters, companion app, community support |
| **Cloud Growth** | **₹799/mo** (₹7,999/yr), 14-day trial | Coaching centres, clinics, small stores | 2,000 confirmed payments/mo, bank or provider confirmation (device tier included), hosted checkout, dashboard, refund tracking, CSV, email alerts |
| **Cloud Business** | **₹2,499/mo** | Coaching chains, D2C brands | 15,000 payments/mo, fee-dues reminders, GST invoices and Tally export (as they ship), 5 users, webhook delivery SLA |
| **Self-host Pro** | **₹4,999/mo** | SaaS/D2C teams that self-host | Support SLA, security advisories, upgrade help, priority adapter fixes |
| **Managed self-host** | **₹14,999 setup + ₹1,499/mo** | Businesses that want their own infrastructure but no ops work | We deploy and maintain DirectUPI in the merchant's own cloud account/VPS |
| **Enterprise** | from **₹15,000/mo** | Larger merchants, platforms | Multi-entity, multi-bank, audit exports, custom adapter, SLA |
| **Bank-onboarding setup** | **₹4,999 one-time** | Any KYC'd customer | We guide current-account opening, API activation, certificate exchange and UAT |
| **Add-ons** | ₹199–999/mo each | Cloud plans | WhatsApp reminders (Meta message cost passed through + margin), extra users, CA report pack, later UPI AutoPay |
| **Overage** | ₹0.50 per confirmed payment above plan cap | Cloud plans | A flat per-payment software fee, never a % (lawyer to confirm, item 2) |

### What we do NOT charge for
- No % of payment value, ever.
- No fee on the money flow, no settlement fee, no refund fee.
- No charge for bank adapters or the open-source core.
- No charge to payers.

### Saving examples (for sales material, assumptions)
- Coaching centre collecting ₹5 lakh/month via UPI: Razorpay standard ~2% = ~₹10,000 + GST. DirectUPI Cloud Growth ₹799. **Saving ~₹9,000/month.** If the proposed 0.4% MDR on >₹2,000 (on hold since Oct 2026) ever applies, the bank charges ~₹2,000 either way and the saving is ~₹7,000/month.
- Answer to "Razorpay is free for 90 days": *"The offer ends after 90 days or ₹5 lakh; our price doesn't. Keep Razorpay for cards and route UPI through us."*

---

## 14. Go-to-market

### Messaging
Lead with **speed and control**: "money lands in your bank in seconds", "confirmed by your bank", "automatic matching and dues tracking your accountant will love". Price is the supporting line. **Never** "accept payments without KYC", "Razorpay rejected you? Try us" or "how to escape account freezes" (Kabir: these attract exactly the merchants who get accounts frozen).

### First 10 design partners (months 1–5)
- **5 registered coaching/tuition centres** in Hyderabad (founder network), **3 GST-registered WooCommerce stores**, **2 clinics or a housing society**.
- We do their bank onboarding by hand, free (we learn which banks say yes and what UAT really involves).
- They run the self-hosted beta (we operate it for them as managed self-host until hosted is cleared), then move to the hosted pilot at month 5 at a design-partner price (e.g. 50% off year one).
- In exchange: weekly feedback, permission to publish anonymised reliability stats, a testimonial.

### Launch sequence

| When | Move | Goal |
|---|---|---|
| Month 1 | Bank calls (G1); lawyer engaged; recruit design partners; public build-in-public thread | 1 bank confirmed; 10 partners signed |
| Week 13 (month 3) | **Open-source v0.1 launch:** sharp README ("Accept UPI into your own bank. No gateway. Bank-confirmed."), Show HN, r/developersIndia, r/IndianStartups, Hasgeek, IndieHackers India, Python/FastAPI and Laravel India communities | 1,000 stars, 50 self-host installs, 10 bank-verified live installs by month 6 |
| Month 4 | Companion beta (Play); PHP SDK; 10 SEO articles ("UPI payments into your own bank", "UPI fee calculator", "how UPI confirmation works") | |
| Month 5 | **Hosted pilot** (after G2/G3); WooCommerce plugin on WordPress.org (free plugin, paid cloud plan) | 10 partners paying |
| Months 5–8 | Partners: 10 CA firms and 5 Tally partners (20% recurring rev-share); approach 3 coaching-ERP / clinic-software vendors for embedded integrations | First partner-sourced merchants |
| Months 6–12 | Public cloud; second bank; seasonal plays (college fests, housing-society maintenance, registered NGOs with 80G) | 200 paying merchants by month 12 (base) |

### First 100 paying customers (target by month ~9)
- ~40 coaching/education (design partners, referrals, CA partners, one vertical-software deal).
- ~30 WooCommerce stores (plugin directory + SEO).
- ~20 developer teams on Self-host Pro or Cloud (open-source funnel).
- ~10 clinics / societies / others.

### Channels and expected CAC [assumption]

| Channel | CAC | Notes |
|---|---|---|
| GitHub / HN / Reddit / dev X (organic) | ₹0–500 | Brings devs; 2–4% convert to paid |
| WordPress.org plugin + SEO | ₹500–1,500 | Best scalable channel for Woo |
| CA / Tally partner referrals (20% rev-share) | ₹1,500–3,000 effective | High trust, slower |
| Vertical software embeds (coaching ERP, clinic software) | ₹500–1,000 per merchant | Few deals, many merchants each |
| Founder-led direct sales (Hyderabad) | ₹5,000–10,000 | First 30 customers only |
| Paid ads | ₹4,000–8,000 | Avoid until conversion is proven |

**Trust content:** public fee calculator; monthly transparency post with uptime and **confirmation accuracy per tier and per bank** (false positives, detection rate, median time to confirm).

### Partnership to chase hardest
One bank (ICICI as the large SMB base, or Yes / IDFC First / AU SFB as the fintech-friendly fallback) for a standard current-account + UPI collection API onboarding track. Pitch to the bank: "we send you KYC'd current-account customers who will run collections through you." Start in month 1; formal empanelment takes 3–9 months **[assumption]**.

---

## 15. Unit economics and revenue scenarios

> **All figures are assumptions** (Meera's Round 2 model, consistent with Rohan's cost estimates). Check them against real design-partner data by month 6.

### Unit economics (year 1 blended)

| Metric | Assumption |
|---|---|
| Blended ARPU | ₹1,050/month (rising to ~₹1,150 by year 3 as add-ons attach) |
| Gross margin | ~80% (excluding support and onboarding labour, the real costs) |
| Cloud infra cost | ₹15–40 per merchant/month at 500+ merchants; ₹3–8 per 1,000 confirmed payments |
| WhatsApp cost | ~₹0.115 per utility message (Meta India rate card; BSPs charge ~₹0.145 plus GST). Since Oct 2026 utility templates are charged even inside the 24-hour window. Passed through **[verified via secondary sources]** |
| Blended CAC | ₹2,500 |
| Monthly logo churn | 4% year 1 → 2.5% year 3 |
| Payback | ₹2,500 / (₹1,050 × 0.8) ≈ **3 months** |
| LTV (4% churn) | ₹840 / 0.04 ≈ ₹21,000 → LTV:CAC ≈ 8 (treat as optimistic; activation is the real risk) |

### Revenue scenarios (MVP ships ~month 3, paid hosted pilot from month 5)

Paying merchants and ARR at the end of each period:

| Scenario | Month 12 | Month 24 | Month 36 |
|---|---|---|---|
| Conservative | 80 / ₹10 L | 350 / ₹42 L | 900 / ₹1.1 Cr |
| **Base** | **200 / ₹25 L** | **900 / ₹1.1 Cr** | **2,500 / ₹3.3 Cr** |
| Optimistic | 500 / ₹60 L | 2,500 / ₹3.3 Cr | 7,000 / ₹9.5 Cr |
| **Hosted ruled unsafe** (Self-host Pro + managed self-host + setup fees only) | ₹9 L | ₹35 L | ₹1.0 Cr |

Notes:
- Base case is ~45% below the Round 1 estimate: later launch, slower bank activation, no free hosted funnel, no lending income.
- The conservative case roughly breaks even for a 4–5 person Hyderabad team by year 3 (burn ~₹1.2–1.5 Cr/year at that size).
- The "hosted unsafe" row is a services-heavy small business. If that's the legal ruling, we steer towards the fallback pivot (Section 17).
- Upside not modelled: bank current-account referral fees (₹500–2,000 per account **[assumption]**), enterprise deals.

---

## 16. Team, timeline and budget

### Team (first 6 months)
- **2 dedicated full-time engineers** (one backend/Python lead, one full-stack: dashboard, SDKs, later Android). They must be **dedicated**; shared with Cluno, the timeline stretches to 5–6 months (Meera).
- **Founder:** bank calls, lawyer, design partners, abuse owner.
- **Contract Android developer** for the companion (month 4, ~4 person-weeks) if neither engineer has Android depth.
- **Part-time:** fintech lawyer, CERT-In-empanelled VAPT firm, CA.

### Effort

| Work package | Person-weeks |
|---|---|
| Core API, state machine, ledger, outbox, tenancy column | 4.5 |
| Matcher, reconciliation, review queue, trust tiers and caps | 3 |
| Hosted checkout page and UTR claim flow | 2 |
| Security: 2FA, VPA-change hold, secure-start, audit log, abuse link | 2.5 |
| First bank adapter + conformance harness + fake-bank simulator | 3 |
| PhonePe Business adapter (contingent on API access) | 1.5 |
| Dashboard (thin) | 2.5 |
| Python/Node SDKs and widget | 2 |
| Packaging, all-in-one image, `doctor` CLI, docs | 2 |
| Security review / hardening | 1.5 |
| **v0.1 total** | **~24.5** |
| Companion app (Play notification build) | 4 |
| Hosted cloud package (multi-tenant ops, KMS, KYC, risk, kill switch, billing) | 8 |
| PHP SDK + WooCommerce plugin | 2.5 |
| Fee-dues reminders | 2.5 |
| **Through month 5 total** | **~41.5** |
| Phase 2: second bank (1–1.5 each), GST invoices (2.5), Tally/Zoho (2.5), PWA merchant view (2), Paytm adapter (1.5) | ~10–11 |

Each additional bank: 1–1.5 person-weeks of code + 2–8 calendar weeks of bank UAT + ~0.5 person-weeks per quarter maintenance (~₹2.5–4 L engineering per bank **[estimate]**).

### Timeline

| Weeks / months | Engineering | Founder / business |
|---|---|---|
| Weeks 1–4 | Core API, data model, state machine, fake-bank simulator, tenancy column | **Bank calls (G1)**; engage lawyer; sign 10 design partners; pick first bank |
| Weeks 5–8 | Matcher, review queue, checkout + UTR flow, security module; bank adapter against sandbox | Start bank UAT paperwork with 2–3 design partners; draft ToS / acceptable use |
| Weeks 9–13 | PhonePe Business adapter, dashboard, SDKs, packaging, docs, security review | Prepare OSS launch; first managed self-host installs for partners |
| **Week 13** | **v0.1 open-source public beta** | Launch (HN, Reddit, communities) |
| Month 4 | Companion (Play submission), `cloud/` package, PHP SDK | Lawyer opinion due (G2); VAPT booked |
| Month 5 | WooCommerce plugin, dues reminders, VAPT fixes | **Hosted pilot (G2 + G3 passed)**: 10 partners paying |
| Months 6–9 | Second bank, GST invoices, Tally export, PWA merchant view | Public cloud; CA/Tally partners; vertical-software deal |
| Months 9–12 | Hardening, scale, Paytm adapter | 200 paying merchants (base) |

### Budget (first 6 months, assumptions)

| Item | Cost |
|---|---|
| 2 engineers × 6 months (Hyderabad, ₹1.5–2.5 L/month each) | ₹18–30 L (₹12–20 L to reach month 4) |
| Contract Android developer (~1 month) | ₹1.5–2.5 L |
| Fintech lawyer opinion (self-host + hosted) | ₹3–4 L |
| VAPT by CERT-In-empanelled auditor | ₹1.5–3 L |
| ToS, acceptable-use, DPA, privacy drafting | ~₹1 L |
| Infra (dev, staging, hosted pilot in India region) | ₹10–25k/month → ~₹1–1.5 L |
| Verification APIs, email/WhatsApp, domains, Play developer account | ~₹0.5 L |
| Bank current account(s) for testing (minimum balance) | refundable balance, ~₹0.25–1 L |
| **Total cash, 6 months** | **~₹27–42 L**, of which compliance ~₹6–8 L is non-negotiable before hosted launch |

If engineers are existing staff shared with Cluno, cash drops to ~₹8–12 L but the timeline roughly doubles. The founder decides which (Section 18).

---

## 17. Risks register and pivot triggers

| # | Risk | Likelihood | Impact | Mitigation | Owner |
|---|---|---|---|---|---|
| 1 | No bank grants API access to merchants using third-party software | M | **Critical** | G1 calls in month 1; multiple banks in parallel; PhonePe Business as bridge; paid onboarding service | Founder |
| 2 | Banks forbid sharing credentials with our hosted service | M | H | Managed self-host fallback; tri-partite agreements; empanelment track | Founder / Kabir |
| 3 | Lawyer rules hosted unsafe | L–M | H | Managed self-host; "hosted unsafe" revenue scenario | Kabir |
| 4 | Play rejects companion | M | M | Design-partner-only distribution; PhonePe Business adapter | Rohan |
| 5 | PhonePe Business has no usable merchant API for us | M | M | Companion moves into v0.1 slot; Paytm for Business | Rohan |
| 6 | A false "paid" confirmation reaches a merchant | L | **Critical** | Tier caps, reference match, owner approval, reconciliation, revocation list; publish incidents | Rohan |
| 7 | Scam merchants use us; our name appears in cybercrime FIRs | M | Critical | KYC tiers, banned categories, abuse lane, kill switch, no verified badge on self-host | Kabir |
| 8 | Gateways drop UPI to 0% (Meera: ~40% within 24 months) | M | M | Positioning on speed, control, reconciliation, dues; "keep your gateway for cards" | Meera |
| 9 | UPI MDR returns (0.4% on >₹2,000; proposed for 15 Oct 2026, now on hold) | M | L–M | Flat pricing survives; saving shrinks but stays positive | Meera |
| 10 | Bank onboarding too slow → low activation | H | H | Paid setup service; standard bank track; companion/provider tier while waiting | Ananya |
| 11 | Team split with Cluno delays MVP | H | M | Dedicated engineers; scope fixed at v0.1 list | Founder |
| 12 | Self-hosters run old, vulnerable versions | M | M | Signed releases, security banners, advisories, conservative revocation list | Rohan |
| 13 | Data breach in hosted mode | L | Critical | KMS per tenant, no human decrypt, VAPT, CERT-In process | Rohan |
| 14 | Support load from self-hosters | M | M | Docs, `doctor`, community forum; paid SLA tiers | Ananya |

### Pivot triggers
- **Bank access fails:** after 6 months, fewer than 2 banks let our merchants use collection APIs/webhooks without per-merchant heroics.
- **Activation below 30%:** fewer than 30% of signups go live (confirmed live payment) within 30 days.
- **Retention:** month-3 retention below 70% after a major gateway goes 0% on UPI.
- **Legal:** the opinion says hosted makes us a PA or needs a licence we can't get (then managed self-host only; reassess).
- **ARPU stuck below ₹400:** we're a hobby tool.
- **Any confirmed false-positive pattern** we can't engineer away within one release.

### Fallback pivot
**"Dues collection and reconciliation for Indian SMBs"** that sits on top of whatever rail the merchant already uses (any gateway, PhonePe Business, bank statements). It keeps our best assets (matching engine, review queue, dues reminders, accountant exports) and holds up much better if gateways go 0% on UPI.

---

## 18. Decisions the founder must make now, and the next 30 days

### Decisions

| # | Decision | Recommendation |
|---|---|---|
| D1 | Commit to coaching/education as the first revenue vertical (developers as distribution) | **Yes** |
| D2 | Budget ₹6–8 L for lawyer opinion + VAPT + legal drafting, and accept that hosted doesn't launch without them | **Yes** |
| D3 | Pricing principle: flat plans, no % fee, bank adapters free, no free hosted tier | **Yes** |
| D4 | Licence: AGPL core, MIT SDKs, acceptable-use clause | **Yes** |
| D5 | Team: 2 dedicated engineers for ~6 months (₹27–42 L) vs shared Cluno staff (~₹8–12 L, double the timeline) | **Dedicated**, if cash allows |
| D6 | Founder personally runs the first bank calls and is the abuse owner until we hire | **Yes** |
| D7 | Go/no-go after 30 days based on G1 | Agree the rule now |

### Next 30 days

| # | Action | Owner | By |
|---|---|---|---|
| 1 | Call/email 4 banks (ICICI, Yes Bank, IDFC First, AU SFB): can a proprietorship/company current account get UPI collection API + webhooks (and statement API) while running third-party open-source software? Can they share with a hosted provider? Does the API echo `tr`? Minimum balance? UAT time? | Founder | Day 21 |
| 2 | Confirm whether PhonePe Business / Paytm for Business offer callback or status APIs to non-PG merchants | Rohan | Day 14 |
| 3 | Shortlist and engage a fintech lawyer; send the TSP questions (Section 12) | Kabir + Founder | Day 14 |
| 4 | Re-verify every **[verify]** item in Appendix B against rbi.org.in, npci.org.in, MeitY, Play policy, Razorpay pricing | Kabir + Meera | Day 30 |
| 5 | Sign 10 design partners (5 coaching, 3 Woo, 2 clinic/society) with a one-page letter of intent | Founder + Meera | Day 30 |
| 6 | Open a test current account with UPI collection at the most responsive bank | Founder | Day 30 |
| 7 | Engineering kick-off: repo, core data model, state machine, fake-bank simulator, adapter interface | Rohan + engineers | Day 7 → ongoing |
| 8 | Draft acceptable-use policy and banned-category list for the licence | Kabir | Day 30 |
| 9 | Write the README / landing copy and the "how confirmation works" explainer, using the messaging rules | Ananya + Meera | Day 30 |
| 10 | Day-30 review: G1 outcome, go/no-go on bank adapter, final choice of first bank | All | Day 30 |

---

## 19. Appendix

### A. Decision log

| # | Debate | Ananya | Kabir | Rohan | Meera | Final call and reason |
|---|---|---|---|---|---|---|
| 1 | Microservices vs monolith | Monolith | No view | Modular monolith, Postgres only | Agrees | **Modular monolith, one image, Postgres only.** Self-hosters need one container; scale isn't the problem; outbox safety. Unanimous |
| 2 | SQLite option for tiny merchants | Asked R1 | — | No; all-in-one image with embedded Postgres | — | **No SQLite.** Two DB backends double bugs in safety-critical code |
| 3 | First segment | Indie devs (R1) → devs as distribution + coaching (R2) | Low-fraud registered segments only; self-host anonymous is OK but no brand lent | Wanted a choice (Woo vs SaaS) | Coaching + Woo for revenue; devs for buzz only | **Devs = distribution, coaching = first revenue vertical, Woo next with hosted.** Woo needs hosted because shared hosting can't run Docker. *Dissent:* Meera wants success measured only on paying merchants (adopted as metric); I keep the dev quickstart as a non-negotiable |
| 4 | Bank-first vs SMS-first | Both, bank marketed as verified | SMS only with caps and labels | Companion + one bank | Defer companion; PhonePe Business first | **v0.1 = one bank adapter + PhonePe Business adapter; companion (notification-only) in v0.2.** Reduces MVP, avoids Play risk on the critical path, PhonePe covers coaching centres. *Dissent:* Rohan preferred the companion in v0.1; it moves into v0.1 if PhonePe API access fails |
| 5 | SMS reading | Notification-only public | Play build public; sideloaded SMS partner-only | Build A Play, Build B sideload opt-in | Defer | **Play notification build public; SMS build named partners only, signed, from our domain.** Avoids training merchants to sideload SMS-reading APKs |
| 6 | Auto-confirm cap | ₹2,000 for device | ₹2,000 cap; owner approval above | Opt-in per threshold | Cap by tier, not flat | **Tiered: bank/provider up to ₹1 lakh; device ₹2,000 with owner approval above.** Keeps coaching fees viable while capping the fragile tier |
| 7 | Two-source agreement for high-value device payments | — | Wanted SMS + notification agreement | Too complex; manual review instead | — | **Manual owner review in v1; two-source in Phase 2 if data needs it.** *Dissent:* Kabir |
| 8 | Hosted cloud timing and legality | Phase 2 (R1) → closed beta month 3–4 (R2) | R1 caution → R2 "not a PA question; gated by bank contracts, DPDP, CERT-In" | Same image, ~8 pw, VAPT | Main revenue; pilot as soon as cleared | **Closed hosted pilot at month 5, behind G2 + G3.** Managed self-host meanwhile and as fallback |
| 9 | Merchant KYC | Light hosted tiers | Tiered KYC mandatory | Hosted-only, ~3 pw, before hosted not before self-host | R1 "no KYC" → R2 accepts, must be under 10 min, automated | **Automated tiered KYC (<10 min) for hosted; manual review only for flagged categories; none possible for self-host but no brand badge.** |
| 10 | Bank adapters behind paywall | Free | — | Free (open source can't enforce flags) | R1 paywall → R2 free | **Free and open.** Unanimous by R2 |
| 11 | Free hosted tier | — | Fraud risk | Support cost | Dropped in R2 | **No free hosted tier; 14-day trial** |
| 12 | Refunds via payout API | Record-only v1 | Red line: no payouts in v1 | Removed in R2 | — | **Record-only in v1;** Phase 3 only with legal review, to original payer, capped, maker-checker |
| 13 | Status-check polling | — | NPCI throttling | R1 15s polling → R2 webhook-first, ≤3 lookups/order, statement sweeps | — | **Webhook-first, ≤3 lookups per order, statement sweep every 10–15 min** |
| 14 | MVP size and timeline | 8–10 wks (R1) → 10–12 (R2) | — | 25 → 27 pw; needs 3 engineers or 14 weeks | Cut to 16–17 pw; team shared with Cluno is a risk | **~24.5 pw v0.1 (no companion, no Woo, no Helm, + PhonePe adapter); 2 dedicated engineers → week 13.** *Dissent:* Meera's thinner 16–17 pw cut rejected because security and the UTR flow aren't optional |
| 15 | Pricing levels | ₹0/499/1,999 brief ideas | Flat count-based only | — | ₹699 (R1) → ₹799 / ₹2,499 / ₹4,999 Pro / managed self-host (R2) | **Meera's R2 table, plus ₹0.50 per-payment overage** (subject to lawyer check) |
| 16 | Pitch | "Proof you got paid" | No "0% forever", no "freeze refuge" | — | "Money lands instantly, no holds" | **"UPI straight into your own bank, confirmed by your bank…"**; freeze-refuge SEO dropped. *Dissent:* Meera still likes mentioning gateway holds; allowed only as "no settlement wait", never targeting frozen merchants |
| 17 | Dues collection | Payments first; reminders first paid add-on | Own receivables only; no loan recovery | Phase 2, 2–3 pw | Possibly the real hook | **Reminders in v0.2 for the merchant's own receivables only** |
| 18 | Lending referrals | Out of scope | LSP rules; companion data never | — | R1 month 18+ → R2 removed from 3-year plan | **Not before month 24, bank-API data only, separate legal sign-off** |
| 19 | Licence | — | Acceptable-use clause | AGPL/BSL core, MIT SDKs | AGPL core, MIT SDKs | **AGPL core + MIT SDKs + acceptable-use clause** (founder to confirm) |
| 20 | First bank | ICICI or Yes | Fintech-friendly smaller banks likelier | Verify `tr` echo per bank | ICICI first, Yes/IDFC fallback | **Decided by the 30-day G1 calls**: whichever bank confirms third-party software use and `tr` echo first, preferring ICICI for coverage |
| 21 | "Verified" badge on self-hosted checkouts | — | No | — | — | **No badge on self-host**; badge only for KYC'd hosted merchants |

### B. Assumptions to verify

**Regulatory / legal**
1. RBI PA/PG guidelines (17 Mar 2020) and the Sept 2025 consolidated Master Directions on Payment Aggregators: exact title, date, definitions.
2. TSP status for self-hosted, managed self-host and hosted models (lawyer).
3. NPCI discontinuation of P2P collect from 1 Oct 2025; P2M collect rules.
4. UPI per-transaction caps: ₹1 lakh default; higher category caps (up to ₹5 lakh) and the Sept 2025 revisions.
5. NPCI API usage limits (from 1 Aug 2025) on check-status/balance calls; whether bank collection APIs are separately rate-limited.
6. Zero MDR on bank-account UPI P2M (Jan 2020) still in force; the claimed 0.4% MDR on >₹2,000 (capped ₹300) from 15 Oct 2026.
7. RBI TAT harmonisation circular (Sept 2019): T+1 auto-reversal, ₹100/day compensation for UPI.
8. DPDP Rules notification (Nov 2025) and commencement dates; Section 7 legitimate use applicability.
9. CERT-In directions (Apr 2022) scope: 6-hour incident reporting, 180-day log retention for SaaS providers.
10. RBI digital lending guidelines (2022) / 2025 Directions: LSP obligations; repayment-to-RE-account rule.
11. Online Gaming Act 2025: ban on real-money gaming.
12. GST: Section 52 TCS not applicable to pure SaaS invoicing (CA).
13. Whether flat per-payment overage fees could be seen as MDR in substance.
14. RBI outsourcing framework obligations if we hold bank credentials for merchants.

**Banks and providers**
15. Which banks (ICICI, HDFC, Axis, Yes, IDFC First, AU SFB, Kotak, RBL) offer UPI collection APIs/webhooks to proprietorship/company current accounts; minimum balances; API products' current names.
16. Whether each bank allows third-party/open-source software and third-party hosting of credentials.
17. Whether bank APIs echo the merchant `tr`/note, or require bank-issued dynamic-QR references.
18. Whether banks offer statement/MIS APIs separate from UPI status checks.
19. Onboarding timelines: 3–8 weeks merchant-direct; 3–9 months empanelment.
20. PhonePe Business / Paytm for Business: availability of callback/status APIs to non-PG merchants; terms.

**Platform policy**
21. Google Play policy on NotificationListenerService for payment-confirmation apps.
22. Google Play SMS/Call Log policy exception list (READ_SMS for money management).
23. Shopify India rules for alternative/manual payment methods.
24. WordPress.org plugin rules for freemium upsells.

**Market and competition**
25. NPCI UPI volumes (~20 bn+/month in 2025; 22–25 bn estimated for Nov 2026), P2M share ~60%.
26. Razorpay current UPI pricing (~2% + GST) and new-merchant 0% offer (90 days / ₹5 lakh, from 1 Jul 2026); Cashfree/PayU/PhonePe PG pricing and offers.
27. Counts: Shopify India stores (60–90k), WooCommerce India stores (1–1.5 lakh), coaching centres (1–2 lakh organised), clinics (2–3 lakh), Indian indie devs/SaaS sellers (50k–1 lakh).
28. Razorpay's ~1 crore merchants claim; Udyam 6+ crore.
29. Probability (~40%) of gateways dropping UPI to 0% within 24 months.

**Costs and economics**
30. Cloud infra ₹15–40/merchant/month; ₹3–8 per 1,000 payments.
31. Meta WhatsApp utility message price in India (₹0.15–0.35).
32. Verification API costs (₹2–5 per PAN/GSTIN check).
33. Lawyer opinion ₹3–4 L; VAPT ₹1.5–3 L; legal drafting ₹1 L.
34. Engineer cost ₹1.5–2.5 L/month (Hyderabad senior).
35. Per-bank adapter cost ₹2.5–4 L engineering + ~₹50k/year maintenance.
36. ARPU ₹1,050, CAC ₹2,500, churn 4%, gross margin 80%.
37. Bank current-account referral fees (₹500–2,000 per account).

**Technical**
38. Companion listener uptime (95–98% Pixel/Samsung; 85–95% aggressive OEMs) and ≥97% detection while healthy.
39. UPI apps preserve `tr`/`tn` in intent payments end-to-end, and the bank's credit record exposes them.
40. 99 paise slots per base amount are enough for low-volume device-tier merchants.


### C. Fact-check results (web research, 28 Nov 2026)

Done after the discussion, because most participants had no web access. "Confirmed" means checked against official pages or several consistent news/law-firm sources; still read the primary text before quoting it to a lawyer, bank or investor.

| # | Claim | Result | What it means for the plan |
|---|---|---|---|
| 1 | RBI consolidated PA directions | **Confirmed.** RBI (Regulation of Payment Aggregators) Directions, 2025, issued 15 Sep 2025; PA-O / PA-CB / PA-P; PAs must hold funds in escrow, do merchant due diligence; non-bank PAs register with FIU-IND. RBI page shows a version updated 11 Nov 2026. | Our TSP test (never hold or settle funds) matches how the directions define a PA. Lawyer must read the Nov 2026 version. |
| 3 | P2P collect discontinued | **Confirmed.** NPCI circular 29 Jul 2025; effective 1 Oct 2025. Merchant collect not affected. | Intent + QR design is right. |
| 4 | UPI caps | **Confirmed with detail.** ₹1 lakh default; from 15 Sep 2025, ₹5 lakh/txn and up to ₹10 lakh/day for capital markets, insurance, GeM, travel, tax. | Coaching/WooCommerce stay at ₹1 lakh. Our ₹1 lakh auto-confirm cap fits. |
| 5 | NPCI API limits | **Confirmed.** Circular 21 May 2025, in force 1 Aug 2025; 10 APIs capped; non-customer-initiated calls restricted 10:00–13:00 and 17:00–21:30. Check-status response time cut to 10 s (April circular). | Keep webhook-first, ≤3 lookups, sweeps off-peak. |
| 6 | 0.4% MDR from 15 Oct 2026 | **Corrected.** It was proposed for 15 Oct 2026 but put on hold two days before; may be postponed to 2027; small merchants (≤₹1 lakh/month via QR) exempt in the proposal. Zero MDR still applies today. | Saving pitch holds for now; keep "never 0% forever" wording. |
| 7 | RBI TAT circular | **Confirmed** (RBI/2019-20/67, 20 Sep 2019, effective 15 Oct 2019): auto-reversal at T+1 for debited-but-not-credited, ₹100/day compensation after that, paid without a complaint. Exact UPI row to be read in the annex. | Our "stuck payment" help text can tell payers their bank reverses automatically by T+1. |
| 8 | DPDP Rules | **Confirmed.** Notified 13–14 Nov 2025; Consent Managers ~Nov 2026; main obligations 13 May 2027. | Build hosted mode DPDP-ready now; full compliance date is May 2027. |
| 9 | CERT-In directions | **Confirmed.** Issued 28 Apr 2022, effective 27 Jun 2022: report listed incidents within 6 hours; keep ICT logs 180 days in India. Applies broadly to service providers. | Hosted mode needs India log storage and an incident runbook. |
| 11 | Online Gaming Act 2025 | **Confirmed.** Assented 22 Aug 2025; blanket ban on online money games; Section 7 bars payments to them; offering a service: up to 3 years / ₹1 cr. Commencement date to check in the gazette. | Keep gaming on the banned list. |
| 15–17 | Bank APIs | **Partly confirmed.** ICICI's API Banking portal (developer.icicibank.com, 250+ APIs) offers UPI collection, QR/intent, mandate, a "double verification" status API and statement/reconciliation APIs, via sign-up → UAT → production documents. **No public evidence of push webhooks**, and Yes/IDFC/Axis publish no public docs (onboarding only). | Design the ICICI adapter around status + statement APIs, with webhooks optional. G1 (written bank OK) is still the gate. |
| 20 | PhonePe Business APIs | **Better than assumed.** PhonePe's Integrated Static QR has a server-to-server callback within ~5 s of payment (HTTPS, port 443) and a Transaction List API (up to 10 per window), but it needs store/terminal onboarding with PhonePe. | Keeps the PhonePe adapter as priority #1; confirm eligibility for online merchants with PhonePe. |
| 21–22 | Google Play | **Risk found.** SMS permissions only for default handlers, with case-by-case exceptions that include "UPI and transaction verification". Google forbids deriving SMS data through other permissions/APIs. No public rule on notification listeners for this use. | Whitelist payment-app notifications only; ask Google before launch; consider applying for the SMS exception for Build B. |
| 25 | UPI volumes | **Updated.** Record 25.47 bn transactions worth ₹31.53 lakh crore in Oct 2026 (+23% YoY); daily value above ₹1 lakh crore. | Market-size slide numbers. P2M share still to verify. |
| 26 | Razorpay pricing/offer | **Confirmed** (Razorpay's own blog): ~2% + GST platform fee on UPI; 0% offer for merchants activating from 1 Jul 2026, for 90 days or ₹5 lakh GMV. | Pitch stays valid. |
| 31 | WhatsApp utility price | **Corrected:** ~₹0.115 per utility message (BSPs ~₹0.145); charged inside the 24-h window since Oct 2026. | Dues reminders are cheaper than modelled. |

**Not checkable by web search** (need a lawyer, a CA, a bank, or quotes): items 2, 12, 13, 14 (legal/tax opinions), 18–19 (bank onboarding details and timelines), 23–24 (Shopify / WordPress.org rules, to read directly), 27–29 (merchant counts and gateway behaviour), 30, 32–38 (costs and economics, to get quotes for), 39–40 (to test in the prototype).

**Sources:** [RBI PA Directions 2025](https://rbi.org.in/scripts/BS_ViewMasDirections.aspx?id=12896) · [RBI press release](https://www.rbi.org.in/scripts/BS_PressReleaseDisplay.aspx?prid=61218) · [Inc42 on the PA directions](https://inc42.com/buzz/rbi-issues-new-master-directions-for-payment-aggregators) · [NPCI P2P collect ban (Business Today)](https://www.businesstoday.in/personal-finance/banking/story/npci-to-tighten-upi-rules-peer-to-peer-collect-feature-to-end-in-october-489244-2025-08-13) · [UPI higher limits (Paytm)](https://paytm.com/blog/news/upi-higher-transaction-limits-sep-2025) · [UPI higher limits (Business Today)](https://www.businesstoday.in/personal-finance/banking/story/npci-to-increase-upi-transaction-limits-for-high-value-payments-from-sept-15-check-updated-limits-493278-2025-09-09) · [NPCI API limits (Business Standard)](https://www.business-standard.com/finance/news/npci-tightens-upi-api-supervision-to-curb-network-stress-125052201406_1.html) · [NPCI API guidelines (Mondaq)](https://www.mondaq.com/india/fin-tech/1664786/npci-guidelines-on-upi-and-api-usage) · [MDR on hold (LocalCircles)](https://www.localcircles.com/a/press/page/upi-mdr-roll-out) · [MDR may move to 2027 (India.com)](https://www.india.com/business/big-relief-for-upi-users-and-shopkeepers-decision-to-impose-charges-may-be-postponed-until-2027-8546116/) · [MDR merchant issue (Business Today)](https://www.businesstoday.in/latest/economy/story/why-merchant-to-merchant-transactions-may-be-a-key-issue-in-the-rollout-of-mdr-on-upi-568621-2026-11-20) · [RBI TAT circular](https://www.rbi.org.in/scripts/NotificationUser.aspx?Id=11693) · [DPDP Rules (PIB)](https://static.pib.gov.in/WriteReadData/specificdocs/documents/2025/nov/doc20251117695301.pdf) · [DPDP timeline (YourStory)](https://yourstory.com/2025/11/digital-personal-data-protection-dpdp-rules-2025-rollout-over-18-months) · [DPDP (AZB)](https://www.azbpartners.com/bank/update-indias-digital-personal-data-protection-framework-comes-into-effect/) · [CERT-In directions (Internet Society)](https://www.internetsociety.org/resources/doc/2022/internet-impact-brief-india-cert-in-cybersecurity-directions-2022/) · [CERT-In FAQs (Nishith Desai)](https://nishithdesai.com/research-and-articles/hotline/technology-law-analysis/cert-in-releases-faqs-explaining-the-direction-on-cybersecurity-6139) · [Online Gaming Act text](https://www.indiacode.nic.in/bitstream/123456789/22148/1/a2025-32.pdf) · [Online Gaming Act (Mondaq)](https://www.mondaq.com/india/gaming/1676566/summary-promotion-and-regulation-of-online-gaming-act-2025) · [ICICI API Banking](https://www.icici.bank.in/business-banking/cash-management-services/api-banking) · [ICICI Stack for fintech](https://www.icicibank.com/ms/corporate/icicibankstack/fintech.html) · [PhonePe Static QR callback](https://developer.phonepe.com/offline-integration/integrated-static-qr/staticqr-s2s-callback-api) · [PhonePe Static QR payment flow](https://developer.phonepe.com/offline-integration/integrated-static-qr/payment-flow) · [Google Play SMS/Call Log policy](https://support.google.com/googleplay/android-developer/answer/10208820?hl=en) · [Google Play sensitive permissions](https://support.google.com/googleplay/android-developer/answer/9888170) · [UPI Oct 2026 record (Inc42)](https://inc42.com/buzz/upi-transactions-rise-5-8-mom-to-record-25-47-bn-in-october/) · [UPI Oct 2026 (Entrepreneur)](https://india.entrepreneur.com/business-news/upi-hits-record-25-47-bn-transactions-in-october-daily-value-crosses-inr-1-l-cr) · [Razorpay 0% offer](https://razorpay.com/blog/razorpay-0-percent-platform-fee-offer-90-days-new-merchants-2026/) · [Razorpay UPI MDR explainer](https://razorpay.com/blog/upi-mdr-for-merchants-in-payment-gateway-explained/) · [WhatsApp pricing (Meta)](https://developers.facebook.com/docs/whatsapp/pricing) · [WhatsApp India rates (Free Press Journal)](https://www.freepressjournal.in/tech/how-much-does-india-have-to-pay-for-whatsapp-messages-from-october-1) · [WhatsApp Oct 2026 change (AiSensy)](https://m.aisensy.com/blog/whatsapp-pricing-update-october-2026/)

---

*End of document. Source discussion files: `round1-*.md`, `round2-*.md` in this folder.*
