# 00. Product overview

## 1. One line

**"UPI payments straight into your own bank, confirmed by your bank. No gateway holding your money, no settlement
wait, a small flat price."**

## 2. The problem

- Indian businesses pay gateways about 2% + GST on UPI, even though bank-account UPI carries zero MDR today.
- Gateway settlement adds a T+1/T+2 delay and the gateway can hold or freeze funds.
- Taking UPI directly (QR / `upi://pay` link) is free, but then nobody tells the business, reliably and
  automatically, *which order was paid*. Staff check phones by hand; fake screenshots slip through.
- Existing zero-fee hobby projects read SMS/Gmail and say themselves they are not a settlement guarantee.

## 3. What DirectUPI is

A hosted (later also self-hostable) software platform that:
1. Creates an order and shows the payer a UPI intent link / QR that pays the **merchant's own VPA**.
2. Learns about the credit from a **trusted confirmation source**.
3. Matches the credit to exactly one order, or sends it to a human review queue.
4. Notifies the merchant's system with a signed webhook and shows everything in a dashboard.

What it is **not**: a payment gateway or aggregator. We never receive, hold, pool, split, net, settle, refund or
pay out money, and never issue VPAs. (ADR-0002, docs/15)

## 4. Users

| Persona | Who | Needs |
|---|---|---|
| **Dev Arjun** | Developer at a startup / agency / indie SaaS | API key, clean SDK, test mode, webhooks, 10-minute setup |
| **Owner Lakshmi** | Coaching centre / clinic / small online store owner | No server, simple dashboard, phone alerts, trust that "paid" means paid |
| **Finance Ravi** | Accountant / CA of a mid-size business | Reconciliation, exports, audit trail, GST-ready invoices |
| **Payer Sita** | The customer paying | Fast checkout in her usual UPI app, clear status, help if money is stuck |
| **Ops Kabir** | Our internal operator | Abuse handling, KYC review, kill switch, incident tools |

First paying segment: registered coaching/tuition centres and GST-registered online stores. Developers are the
distribution channel.

## 5. Customer environments: test mode and live mode

Every merchant account has two fully separated modes, like Stripe:
- **Test mode** (`du_test_…` keys): available immediately after sign-up, no KYC. Uses the **simulator
  adapter**: no real money, the developer triggers "payer paid", "paid wrong amount", "late payment",
  "duplicate", "bank down" from the dashboard or API. All data is labelled TEST.
- **Live mode** (`du_live_…` keys): unlocked after KYC tier ≥ 1, a verified payee VPA, and at least one
  connected confirmation source. Real payments only.

Data, keys, webhooks, events and dashboards are separated by `livemode`. Switching modes is a toggle in the
dashboard with a persistent colour banner in test mode. (docs/09)

## 6. Scope by phase

### Phase 1: MVP (hosted, ~4–5 months)
- Sign-up, login with 2FA, teams with roles (owner, developer, finance, viewer).
- Test mode with simulator; live mode with **PhonePe Business adapter** (static/dynamic QR callback).
- Orders API, hosted checkout page, UPI intent + QR, unique-amount fallback, expiry.
- Matching engine with trust tiers and caps; Needs Attention queue; payer UTR claim (hint only).
- Signed webhooks with retries, DLQ and replay. Dashboard (orders, attention queue, webhooks, keys, team).
- Node and Python SDKs. Email alerts. Ledger + audit log.
- KYC tier 0/1 automation, banned categories, abuse report link, kill switch.
- Billing for our plans. Status page.

### Phase 2 (~months 5–8)
- **ICICI bank adapter** (status + statement APIs), then a second bank.
- Android companion app (notification-based, capped, Play policy permitting).
- WhatsApp alerts, CSV/Excel exports, WooCommerce plugin, Shopify manual-payment flow.
- Refund **records** (merchant refunds from their own bank; we track it).

### Phase 3 (~months 9–12)
- Self-host / managed self-host distribution.
- More banks, multi-account merchants, Tally/Zoho sync, GST invoice add-on, dues reminders.
- Enterprise: SSO, SLA, data residency reports.

### Never
Payouts, holding funds, lending, collect requests to payers, cards/net banking, anything for banned categories.

## 7. Success metrics

| Metric | Target |
|---|---|
| False "paid" confirmations | **0** (any occurrence is a SEV-1) |
| Time from credit at bank to `order.paid` webhook (PhonePe adapter) | p95 < 15 s |
| Test-mode activation: sign-up to first simulated paid order | median < 10 min |
| Live activation: KYC to first real paid order | median < 2 days |
| Webhook delivery success within 24 h | ≥ 99.9% |
| API availability (orders, checkout) | 99.9% monthly |
| Paying merchants | 200 by month 12 |
