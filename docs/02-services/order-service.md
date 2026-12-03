# order-service

## 1. Purpose and boundaries
Owns **orders** (a request to be paid a specific amount for a specific merchant reference) and their state
machine. Generates the UPI intent and QR payload. Allocates unique amounts when the confirmation source can't
carry a reference. Applies match results to orders.

Must never: decide that a credit is valid (matching/verification do that), mark paid without a `match.confirmed`
event, store payer bank details beyond what a match provides (masked VPA, UTR).

## 2. API (internal; exposed publicly via edge-gateway as `/v1/orders`)

| Method | Path | Who | Notes |
|---|---|---|---|
| POST | `/orders` | API key (secret) | Requires `Idempotency-Key`. Creates order + checkout session |
| GET | `/orders/{id}` | API key (secret or publishable for status-only view) | |
| GET | `/orders` | API key / dashboard | Cursor pagination, filters: status, created range, reference |
| POST | `/orders/{id}/cancel` | API key / dashboard | Only from `created`/`awaiting_payment` |
| GET | `/checkout/{session_token}` | Public (checkout-web) | Returns display data only: merchant display name, amount, VPA, intent URL, QR, expiry, status |

Create request:
```json
{ "amount_paise": 45000, "currency": "INR", "reference": "INV-1042",
  "description": "Class fee Nov", "customer": {"name": "Sita", "phone_last4": "3210"},
  "expires_in_seconds": 900, "metadata": {"student_id": "S-77"}, "return_url": "https://merchant.example/thanks" }
```
Validation: `amount_paise` 100..10_000_000 (₹1..₹1 lakh; configurable per merchant within NPCI caps);
`reference` 1–64 chars `[A-Za-z0-9_-]`, unique per merchant+livemode among non-cancelled orders;
`expires_in_seconds` 120..86_400 (default 900); `metadata` ≤ 20 keys, values ≤ 500 chars, no nested objects;
`return_url` must be https and on the merchant's allowlisted domains.

Response includes: `id`, `status`, `amount_paise`, `payable_amount_paise` (may differ by paise if unique-amount
mode), `upi_intent_url`, `qr_svg` (or `qr_png_url`), `checkout_url`, `expires_at`, `livemode`.

## 3. Events
Publishes (outbox): `order.created`, `order.awaiting`, `order.confirming`, `order.paid`, `order.expired`,
`order.cancelled`, `order.needs_attention`, `order.late_payment`.
Consumes: `match.confirmed` → transition to `paid`; `match.review_required` → `needs_attention` (except reason `duplicate_credit`, which never flags the order: the
first credit confirms it and the duplicate is handled in its own case);
`match.review_resolved` → `paid` or back to prior state; `merchant.suspended` → reject new orders;
`risk.killswitch.engaged` → reject new orders, keep existing.

## 4. Data
`orders`, `order_transitions` (history), `amount_slots` (unique-amount allocation), `idempotency_keys`,
`outbox`, `inbox`. See docs/03.

## 5. Rules
- **State machine** (docs/05 §3). Transitions are done with a conditional `UPDATE … WHERE status IN (allowed)`
  and recorded in `order_transitions`. Illegal transitions raise and alert.
- **UPI intent URL**: `upi://pay?pa={payee_vpa}&pn={display_name}&am={rupees.paise}&cu=INR&tr={order_ref}&tn={note}`
  with every parameter URL-encoded; `tr` is our short order reference (`DU` + 12 base32 chars), `tn` ≤ 50 chars.
  Optionally `mc` (MCC) when the merchant has one. Also generate app-specific intents (phonepe://, tez://, paytmmp://)
  only from the same validated parameters.
- **Unique amount mode** (only when the merchant's active source can't echo `tr`): allocate the smallest free
  paise offset 1..99 for (merchant, livemode, base amount, active window). If none free, return
  `409 amount_slots_exhausted` and suggest retry. Slots release at order terminal state + grace (30 min).
- **Expiry**: a scheduler moves `awaiting_payment` → `expired` at `expires_at`. Expired orders can still be
  matched later as `late_payment` → always goes to Needs Attention, never auto-paid.
- Amount and payee VPA are **immutable** after creation.

## 6. Failure modes
| Failure | Handling |
|---|---|
| DB unavailable | 503 with `Retry-After`; idempotency ensures safe retry |
| NATS unavailable | Outbox keeps events; relay retries; order creation still succeeds |
| Duplicate create (same idempotency key) | Return original response (same status code and body) |
| Same key, different body | `422 idempotency_key_reused` |
| `match.confirmed` for terminal/cancelled order | Do not transition; emit `order.needs_attention` (cancelled-but-paid) |
| Event out of order (paid before awaiting) | Transition table allows `created→paid`? **No**: emit attention; never skip validation |

## 7. Security
- RLS on all tables by `merchant_id`; `livemode` in every query.
- Checkout session token: 32 bytes random, URL-safe, stored hashed; maps to one order; read-only.
- Never return internal IDs of other merchants; return 404 (not 403) for other tenants' orders.

## 8. Observability
Metrics: orders created/paid/expired by mode; time created→paid histogram; attention rate; slot exhaustion
count; illegal transition count (alert on any). Trace across order→match→paid.

## 9. Tests
- Unit: validation, intent URL encoding (incl. special characters, unicode names), slot allocation.
- Property-based (Hypothesis): random sequences of events never produce an illegal state or double paid.
- Integration: idempotency under 50 concurrent identical requests → exactly one order; slot allocation under
  concurrency → no duplicates; RLS denies cross-tenant reads.
- Contract: event schemas and API responses match `contracts/events` and `contracts/openapi/public-v1.yaml` (`docs/04`).

## 10. Implementation decisions (M2.2)

- **Payee VPA at rest**: the order copies the payee from the `payee.activated` projection and stores it AES-GCM encrypted (AAD `order.payee_vpa:<order_id>`), plus `payee_vpa_hash`, `payee_vpa_masked`, `payee_name`. The clear VPA is decrypted only to render checkout (`upi_intent_url`, QR) and never appears in logs, events or errors. Extra order columns: `merchant_display_name`, `mcc`, `checkout_token_hash`, `attention_reason`, `match_id`, `utr`, `paid_at`.
- **Tables beyond `orders`**: `order_transitions` (audit), `amount_slots`, `checkout_routes` (no RLS; token hash to tenant+order for anonymous checkout lookup), `merchant_profiles`, `merchant_settings`, `payees`, `removed_payees` (projections, versioned so an older snapshot never overwrites a newer one), `utr_claims`.
- **Checkout token**: `secrets.token_urlsafe(32)`; only its sha256 is stored. Shown once, at creation. `GET /orders/{id}` therefore returns `checkout_url: null`. Tokens not matching `^[A-Za-z0-9_-]{20,64}$` are 404 `resource_missing` without a DB lookup.
- **Unique amounts**: offsets 1..99 paise per (merchant, livemode). Slot allocation takes a transaction advisory lock; a unique index on `payable_amount_paise` per merchant and mode enforces uniqueness across different base amounts. `payable_amount_paise` is checked to lie in `[amount, amount+99]`.
- **Database guards**: a plpgsql trigger enforces the state machine (identical to `app/domain/states.py`; a test tries all 49 pairs). A second trigger makes amount, payee, tenant, reference and tr immutable. CHECKs: `paid` requires match, UTR and paid_at; `needs_attention` requires a reason. `orders_utr` unique (merchant, livemode, utr): one UTR confirms one order.
- **Missing merchant projection** (no profile, settings or active payee yet): `POST /orders` answers 503 `service_unavailable` with `Retry-After` (fail closed).
- **Order status payload** (`GET /orders/{id}/status`): minimal, no payee data.
- **Events**: snapshot payloads additionally carry `reference` and `currency` (contracts allow extras). `POST /checkout/{token}/simulate` (test mode only) answers 202 `{"status":"accepted"}`.
- **Duplicate-UTR `match.confirmed`** for a second order raises on `orders_utr`, so the event is retried and then dead-lettered for a human.
- **Cancel** is idempotent: replay returns 200 with the cancelled order.
- **Checkout GET shape**: `merchant{display_name}`, `payee{name,vpa,vpa_masked}`, `amount_paise`, `payable_amount_paise`, `reference`, `upi_intent_url`, `app_intents{phonepe,gpay,paytm}`, `qr_data_uri`, `expires_at`, `status`, `livemode`, and `return_url` only when paid. No order id, tr or merchant id.
- **Settings**: exactly one of `internal_jwks_url` / `internal_jwks`; `attach_jwks_refresh` is attached in `build_app`.
- **Duplicate-credit review**: `match.review_required` with reason `duplicate_credit` never changes the order (the case concerns the second credit; the first confirms the order). Consumers per event type are independent, so the case can arrive before `match.confirmed`; flagging then would have blocked `paid` for good (found by the M2 exit test, `paid_twice`).
