# 05. Payment flow, state machine and matching

## 1. Happy path (live, PhonePe adapter)

```
Merchant backend      edge     order-svc     checkout-web   Payer UPI app   PhonePe   verification   matching   order-svc   webhook-svc
      │ POST /orders ─►│──────────►│ create (idem)            │               │            │             │           │           │
      │◄── 201 order ──│◄──────────│ outbox: order.created    │               │            │             │           │           │
      │ redirect payer ───────────────────────────►│ show QR / app buttons    │            │             │           │           │
      │                │           │◄─ GET session ─│          │               │            │             │           │           │
      │                │           │ status→awaiting_payment   │─ upi://pay ──►│ pays (PIN) │             │           │           │
      │                │           │                           │               │──money────►merchant bank │           │           │
      │                │           │                           │               │─callback──►│ verify sig, store, lookup │           │
      │                │           │                           │               │◄─status────│ confirmed                 │           │
      │                │           │                           │               │            │─credit.observed──►│ match   │           │
      │                │           │◄──────────────────────── match.confirmed ──────────────────────────────│           │           │
      │                │           │ awaiting→paid (conditional update) ── order.paid ─────────────────────────────────►│ sign+POST │
      │◄────────────────────────────────────────────────────────────────────────────────────────────── webhook order.paid ─│
      │ fulfil, return 200
```

## 2. Steps and guarantees
1. **Create:** idempotent; amount & payee frozen; `tr` generated; checkout token issued.
2. **Display:** payer sees payee name + VPA; checkout subscribes to status (SSE).
3. **Pay:** happens entirely between payer bank, NPCI and merchant bank.
4. **Observe:** adapter callback (signature verified, durably stored) → status lookup → `credit.observed` with
   `lookup_confirmed=true`. If no callback arrives, scheduled lookups (≤ 3) and sweeps find it.
5. **Match:** deterministic rules (§4) → `match.confirmed` or `match.review_required`.
6. **Apply:** order-service transitions with a conditional update; emits `order.paid`.
7. **Notify:** webhook (at-least-once), ledger append, usage metering, checkout shows paid → redirect.

## 3. Order state machine

```
            ┌──────────── cancel ────────────┐
            │                                ▼
 created ──► awaiting_payment ──► confirming ──► paid
   │              │    │               │
   │              │    └── expire ─────┼──► expired ──(late credit)──► needs_attention
   │              │                    │
   │              └── review_required ─┴──► needs_attention ──resolve──► paid | expired | cancelled
   └── cancel ──► cancelled ──(credit arrives)──► needs_attention (cancelled_but_paid)
```

| From | To | Trigger |
|---|---|---|
| created | awaiting_payment | checkout session opened or order returned to merchant |
| awaiting_payment | confirming | credit observed but not yet lookup-confirmed / matching in progress |
| awaiting_payment, confirming | paid | `match.confirmed` |
| awaiting_payment, confirming | needs_attention | `match.review_required` (any reason except `duplicate_credit`) |
| created, awaiting_payment | expired | scheduler at `expires_at` (not while `confirming`) |
| created, awaiting_payment | cancelled | API/dashboard cancel |
| expired, cancelled | needs_attention | late credit matched to it |
| needs_attention | paid / expired / cancelled | review resolution (audited, maker-checker when required) |

`paid` is terminal. There is no transition out of `paid`; if later evidence contradicts a payment, a `match.reversed`
opens a `conflict` case and notifies the merchant, and the order shows a warning, but history is never rewritten.

## 4. Matching rules (authoritative copy in matching-service spec)
Reference (`tr`) first, unique amount second, else review. Then amount check, lateness check, UTR uniqueness,
trust tier and caps:

| Trust tier | Source | Auto-confirm |
|---|---|---|
| `bank_verified` | Merchant's bank API, lookup-confirmed | ≤ merchant cap (default ₹1,00,000) |
| `provider_verified` | PhonePe merchant API, lookup-confirmed | ≤ merchant cap (default ₹1,00,000) |
| `device_observed` | Companion app, signed | ≤ ₹2,000 (merchant may lower) |
| `simulated` | Simulator | Test mode only |
| any | Payer UTR claim, browser return, screenshot | **Never** |

## 5. Failure scenarios (must all have tests)
| Scenario | Outcome |
|---|---|
| Payer pays, callback lost | Lookups at +20 s/+90 s/+5 min, then sweeps; order paid when found |
| Callback duplicated 5 times | One credit (unique `source_event_id`, UTR); one match |
| Callback forged | Signature fails → 401, security event; no credit |
| Callback genuine but lookup says failed | `conflict` case, no auto-confirm |
| Payer pays wrong amount | `amount_mismatch` case; merchant decides; refund is the merchant's own action |
| Two orders same amount, no reference | `ambiguous` case (unique-amount mode prevents this in normal operation) |
| Payer pays after expiry | `late_payment` case |
| Payer pays to old/changed VPA | `payee_mismatch` → `security_review` |
| Same UTR reported again days later | `duplicate_credit` case, never second confirmation |
| Adapter down for 1 hour | Orders stay `confirming`/`awaiting`; merchant alerted; sweeps catch up after recovery |
| order-service down when match confirmed | Event stays in stream; applied on recovery (idempotent) |
| Merchant suspended mid-payment | Existing orders still confirm (money already moved); new orders blocked |
| Payer debited but merchant not credited (bank failure) | No credit appears; checkout help text explains T+1 auto-reversal by bank (RBI TAT circular) |

## 6. Reconciliation
- Every 10–15 min (off-peak) per connection: sweep recent credits → any credit without a match → case.
- Nightly (02:00 IST): full previous-day statement/transaction list vs credits vs matches; report to dashboard; any
  discrepancy → case + metric. Monthly report exportable for CA.
