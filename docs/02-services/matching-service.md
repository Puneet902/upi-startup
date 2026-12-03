# matching-service

## 1. Purpose and boundaries
Decides **which order a credit belongs to**, whether it may be auto-confirmed, or whether a human must review it.
Owns the **Needs Attention queue**, payer UTR claims, and review decisions.

Must never: change order state directly (it emits events), confirm from a UTR claim alone, auto-confirm above caps.

## 2. API
| Method | Path | Auth | Notes |
|---|---|---|---|
| GET | `/attention` | Dashboard (finance/owner/developer) | Open cases, filters |
| POST | `/attention/{case_id}/resolve` | Dashboard owner/finance + recent 2FA | Body: `{decision: confirm_to_order|reject|mark_unrelated, order_id?, note}`; amounts ≥ ₹50,000 need a second approver (maker-checker) |
| POST | `/utr-claims` | Public via checkout session token | Payer submits UTR for a stuck order; rate-limited |
| GET | `/matches/{id}` | Internal / dashboard | |

## 3. Matching algorithm (deterministic, in this order)
Input: `credit.observed`. Candidate orders: same merchant, same livemode, payee VPA matches, not terminal-paid.

1. **Reference match:** credit has `reference_tr` equal to an order's `tr` → candidate.
2. **Unique amount match** (only if no reference): exactly one open order with `payable_amount_paise ==
   credit.amount_paise` whose window contains `credited_at` (window = created_at − 1 min … expires_at + 30 min).
3. **No candidate** → case `unmatched_credit`.
4. **More than one candidate** → case `ambiguous`.
5. **Amount check:** credit amount ≠ order payable amount → case `amount_mismatch` (under/over payment).
6. **Late:** credited after `expires_at` → case `late_payment`.
7. **Duplicate:** UTR already matched (unique constraint on `matches.utr`) → case `duplicate_credit`; never a
   second confirmation.
8. **Trust/cap gate:**
   - `bank_verified` / `provider_verified` with `lookup_confirmed=true` and amount ≤ merchant auto-cap
     (default ₹1,00,000) → **auto-confirm**.
   - `device_observed` and amount ≤ ₹2,000 (merchant may lower) → auto-confirm; above → `needs_approval`.
   - `simulated` → auto-confirm in test mode only.
   - Any `payee_mismatch` or `credit.conflict` → `security_review`.
9. Emit `match.confirmed {match_id, order_id, credit_id, utr, trust_tier, decided_by: "auto"|user_id}` or
   `match.review_required {case_id, reason, order_id?, credit_id}`.

Matching for one merchant+livemode is serialised with a Postgres advisory lock on `(merchant_id, livemode)` to
avoid races between two credits.

## 4. UTR claims
Payer types a UTR on checkout when stuck. The claim **never confirms**. It: (a) is validated for format, (b) is
bound to the session's order, amount and payee, (c) triggers verification lookups (bounded), (d) if a matching
verified credit appears, normal matching applies. 5 claims per session, 20 per IP per hour.

## 5. Events
Publishes `match.confirmed`, `match.review_required`, `match.review_resolved`, `match.reversed`.
Consumes `credit.observed`, `order.created/expired/cancelled`, `utr.claimed`.

## 6. Failure modes
Credit before order known → retry match on `order.created` events for 10 min, then `unmatched_credit`.
Consumer crash mid-match → inbox dedupe + transaction makes re-run safe. Order-service rejects a confirmation
(order cancelled) → becomes `cancelled_but_paid` case.

## 7. Security
Every resolve action: recent 2FA (≤ 10 min), audit event to ledger, reason required, maker-checker above threshold,
cannot resolve your own maker request.

## 8. Observability
Auto-confirm rate, case counts by reason, time-to-resolve, duplicate attempts (alert on any spike), security
reviews (page on any).

## 9. Tests
Table-driven tests for every branch above; Hypothesis: for any interleaving of credits/orders, no UTR confirms
two orders and no order gets two confirmations; concurrency test with 100 parallel credits; cap boundary tests
(₹1,999.99 / ₹2,000.00 / ₹2,000.01).

## 10. Implementation decisions (M2.4)
- **Run.** One function (`app/repo/matching.py: run_matching`) serves every trigger. It runs under
  `pg_advisory_xact_lock(hashtextextended(merchant_id || ':' || livemode, 0))` in the event's tenant
  transaction, loads the credit, candidate orders (by `reference_tr`, else open orders payable for exactly the
  credit amount), whether the UTR is already in `matches`, and the caps, then does exactly what `rules.decide`
  returns. `matches` UNIQUE(order_id), UNIQUE(credit_id) and UNIQUE(merchant, livemode, utr) are the second
  line: a violation opens a `duplicate_credit` case, never a second confirmation.
- **Lookup grace** (`rules.lookup_deferred_until`): a bank/provider/simulated credit with `lookup_confirmed=false`
  and no `payee_mismatch`/`conflict` (live simulated is never deferred) opens no case until it is confirmed or
  10 minutes after `first_seen_at`; a `retry_credit` job (scheduler) is armed for that time, then `decide` runs
  (`needs_approval`).
- **Wait**: `decide` says wait (reference with no order yet) -> `retry_credit` at `first_seen_at + 10 min`; at
  that time, whatever `decide` says, a still-waiting credit becomes `unmatched_credit` (never waits forever).
  `order.created` / `order.awaiting` re-run undecided credits whose reference equals the order's `tr` (or, with
  no reference, whose amount equals its payable amount).
- **Credits projection**: flags only move false -> true; amount, UTR, reference or tier that differ from the
  first event set `conflict` (stored values are never overwritten). A flag raised on an already matched credit
  opens a `conflict` / `security_review` case for the matched order; the match stays (docs/05 §3).
- **order.needs_attention** with reason `cancelled_but_paid` / `late_payment` and an existing match for that
  order opens that case with the matched credit (and emits `match.review_required`). Without a match it is
  ignored (it answers a case of our own).
- **UTR claims** only record `found_credit` / `no_credit_yet` and re-run undecided credits with that UTR through
  the normal rules (a claim never confirms; an unconfirmed credit stays deferred).
- **Cases**: one unresolved case per (credit, reason) (partial unique index). Any case on a credit stops
  automatic re-runs; only a human changes it.
- **Resolve**: `confirm_to_order` takes the order from the case, or from the body only when the case names none
  (a contradicting body order is 400). Amounts >= 5,000,000 paise need a second approver: the first call stores
  the maker (`pending_checker`, no event); the checker must be another user (409 `maker_checker_same_user`) and
  repeat the same decision and order (else 400). The match's `decided_by` and the event's `resolved_by` are the
  maker; `checker_user_id` the checker. If the credit already has a match for the same order (order-service
  refused it), the approval re-confirms that match and emits `paid` with its id; no second match is inserted.
  `order_outcome` is accepted on `reject` only. `reject`/`mark_unrelated` emit the outcome only when the order
  is in `needs_attention` in our projection; otherwise `none`.
- **API**: `GET /attention` status filter is `open` (default, only `open`), `pending_checker`, `resolved` or
  `all`; cursor pagination is `limit` + `starting_after` over case ids (newest first).
- **Settings**: `internal_jwks_url` xor `internal_jwks`. Worker: `python -m app.workers.main`.
