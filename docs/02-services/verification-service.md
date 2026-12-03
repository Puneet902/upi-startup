# verification-service

## 1. Purpose and boundaries
Turns raw evidence from confirmation sources into **normalised credit observations** with a trust tier. Hosts the
adapter plugins and their inbound callback endpoints. Performs status lookups and statement sweeps.

Must never: decide which order a credit belongs to (matching does), store adapter secrets (credential-service
does), trust any callback before verifying its signature and confirming by lookup where the source allows.

## 2. Adapter interface (`adapters/base.py`)

```python
class ConfirmationAdapter(Protocol):
    kind: Literal["simulator", "phonepe", "icici", "companion"]
    trust_tier: Literal["bank_verified", "provider_verified", "device_observed", "simulated"]
    supports_reference: bool          # can the credit carry our `tr`?
    async def verify_callback(self, headers: Mapping[str, str], raw_body: bytes, conn: AdapterConnection) -> RawEvidence: ...
    async def lookup(self, conn: AdapterConnection, query: LookupQuery) -> list[RawEvidence]: ...
    async def sweep(self, conn: AdapterConnection, window: TimeWindow) -> list[RawEvidence]: ...
    def normalise(self, ev: RawEvidence) -> CreditObservation: ...
    async def health(self, conn: AdapterConnection) -> AdapterHealth: ...
```
Adapters never hold credentials: they call `credential-service` (`/use/{connection_id}/sign` or `/fetch-token`)
which performs the signing or returns a short-lived token.

| Adapter | Phase | Trust tier | Inbound | Lookup | Sweep |
|---|---|---|---|---|---|
| `simulator` | MVP | `simulated` (test mode only) | API/dashboard triggers | yes | yes |
| `phonepe` | MVP | `provider_verified` | Static/dynamic QR S2S callback (verify per PhonePe spec) | Transaction status / list API | Transaction list per window |
| `icici` | Phase 2 | `bank_verified` | Optional (if bank offers callbacks) | Status / double-verification API | Statement API |
| `companion` | Phase 2 | `device_observed` | Signed device events | — | — |

The simulator adapter is **refused at startup in live mode** and its routes do not exist in the live router.

## 3. API
| Method | Path | Auth | Notes |
|---|---|---|---|
| POST | `/callbacks/{adapter}/{connection_public_id}` | **Public**, signature per adapter | Returns 200 fast after durable write; processing async |
| POST | `/companion/events` | Device signature + paired device id | Batch ≤ 50 events |
| POST | `/internal/lookups` | Internal JWT | Trigger lookup for an order (bounded) |
| GET | `/internal/connections/{id}/health` | Internal JWT | |

## 4. Events
Publishes `credit.observed` (payload: `credit_id, adapter, trust_tier, utr, amount_paise, payee_vpa_hash,
payee_vpa_masked, payer_vpa_masked, reference_tr (nullable), credited_at, observed_at, source_event_id,
lookup_confirmed: bool`), `adapter.health.degraded/recovered`.
Consumes `order.awaiting` (schedule ≤ 3 lookups at T+20 s, T+90 s, T+5 min, only off-peak for non-customer
calls per NPCI rules), `adapter.connected/disconnected`.

## 5. Rules
- **Durable first:** every inbound callback body (after signature check) is stored in `raw_evidence` with a hash
  before acknowledging. Duplicate deliveries detected by `(adapter, source_event_id)` unique key.
- **Confirm by lookup:** for adapters with a status API, a callback alone sets `lookup_confirmed=false`; the
  service performs a lookup and only then publishes with `lookup_confirmed=true`. Matching requires
  `lookup_confirmed=true` for `bank_verified`/`provider_verified` auto-confirmation.
- **Payee check:** the credit's payee VPA must equal one of the merchant's verified payee VPAs, compared by
  normalised hash. Otherwise publish with `payee_mismatch=true` (goes to review, and raises a security flag).
- **UTR** normalised (strip spaces, uppercase); 12-digit RRN format validated where applicable.
- **NPCI API limits:** per-connection rate limiter (token bucket in Redis), no non-customer-initiated lookups
  during 10:00–13:00 and 17:00–21:30 IST except for orders a payer is actively waiting on (max 3 total).
- **Sweeps:** every 10–15 min off-peak per connection, plus nightly full-day reconciliation.

## 6. Failure modes
| Failure | Handling |
|---|---|
| Bad signature | 401, log security event (no body logged), metric; repeated → IP flagged at Cloudflare |
| Adapter API down | Circuit opens; orders remain `confirming`; `adapter.health.degraded` → merchant alert + status page |
| Callback arrives before order exists (race) | Stored; matching retries for 10 min, then review |
| Lookup says "failed" after callback said "success" | Publish nothing auto-confirmable; raise `credit.conflict` → review |
| Clock skew on device events | Reject if skew > 5 min; accept with flag if 1–5 min |

## 7. Security
Public callback routes have strict body size (64 KB), content-type checks, per-IP rate limits, replay window
(timestamp ± 5 min + nonce store), constant-time signature comparison. Raw evidence encrypted at rest; retained
180 days then deleted (hash kept in ledger).

## 8. Observability
Callback→credit latency, lookup success rate, signature failures, circuit state per adapter, NPCI-limit
deferrals, conflicts. Alert: any `credit.conflict`, signature-failure spikes, adapter down > 5 min.

## 9. Tests
Recorded fixtures for every adapter (valid, tampered, replayed, malformed, unknown fields); contract tests per
adapter; simulator scenario tests; rate-limit tests; property test: normalise() never produces paise from floats.

## 10. M2 implementation notes (simulator adapter)
- `ConfirmationAdapter` (adapters/base.py) is reduced to `verify_callback`, `lookup`, `normalise`, `health`; sweeps, companion and credential-service calls arrive with M6. `AdapterRegistry` returns `None` for the simulator in live mode, and every simulator entry point raises in live mode.
- Callback route `POST /callbacks/simulator/sim_<merchant_id>`: header `DirectUPI-Sim-Signature: t=<unix>,v1=<hex HMAC-SHA256(secret, "t.body")>`, constant-time compare, signature checked before the +-300 s window (stale reported only for authentic requests). Bad/stale -> 401 `invalid_signature`; authentic but malformed -> 400 `invalid_parameter`; both emit `security.callback.rejected` (reason only). A duplicate `source_event_id` is a silent 200 no-op.
- Evidence is AES-GCM encrypted (AAD `raw_evidence.body:<id>`) with SHA-256 and stored before the credit exists. Credits are unique per (merchant, mode, UTR); a second sighting links evidence and sets `conflict` if amount/payee differ; other fields never change.
- Lookups: attempts 1-3 from `order.awaiting` (offsets from order created_at), attempt 4 only from `order.utr_claimed`; bounded by `lookups_done`. A down source defers work to `down_until` (fail closed).
- `credit_lookup` fires `lookup_offsets[0]` after the callback; a lookup that cannot confirm (failed, different amount, unknown UTR) sets `conflict`.
- `callback_forged` writes a *failed* ledger row so no lookup can ever confirm it.
- Settings: exactly one of `internal_jwks_url` / `internal_jwks`. Worker: `python -m app.workers.main`.
