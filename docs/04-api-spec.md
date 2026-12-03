# 04. Public API v1

Base URL: `https://api.directupi.in/v1` (domain TBD). JSON over HTTPS only (TLS 1.2+). OpenAPI 3.1 source of truth
lives at `contracts/openapi/public-v1.yaml`; this document describes intent and must match it.

## 1. Authentication
`Authorization: Bearer du_test_sk_…` or `du_live_sk_…`. The key decides the mode. Publishable keys (`du_*_pk_*`)
work only on `GET /orders/{id}/status` and checkout endpoints. Requests with a key from the wrong mode for a
resource get `404` (no existence leak).

## 2. Conventions
- `Idempotency-Key` header (≤ 255 chars, recommend UUIDv4) **required** on every POST that creates or changes
  state; kept 24 h. Same key + same body → same response; different body → `422 idempotency_key_reused`.
- Pagination: `?limit=1..100&starting_after=<id>`; responses `{data:[…], has_more, next_cursor}`.
- Money: `amount_paise` integers only.
- Time: ISO-8601 UTC strings.
- Request IDs: every response has `X-Request-Id`; include it in support tickets.
- Unknown fields → `400 unknown_field` (prevents silent typos).

## 3. Endpoints

| Method | Path | Purpose |
|---|---|---|
| POST | `/orders` | Create an order; returns checkout URL, intent URL, QR |
| GET | `/orders/{id}` | Retrieve |
| GET | `/orders` | List (filters: `status`, `reference`, `created[gte]`, `created[lte]`) |
| POST | `/orders/{id}/cancel` | Cancel an unpaid order |
| GET | `/orders/{id}/status` | Minimal status (publishable key allowed) |
| GET | `/attention-cases` | List open cases |
| GET | `/events` | List events (30 days) for reconciliation |
| GET | `/events/{id}` | Retrieve an event |
| POST | `/test/simulations` | **Test mode only**: simulate payer paid / wrong amount / late / duplicate / adapter down |
| GET/POST/PATCH/DELETE | `/webhook-endpoints` | Manage endpoints (also via dashboard) |

### Order object
```json
{
  "id": "ord_01JD3Z…", "object": "order", "livemode": false,
  "status": "awaiting_payment",
  "reference": "INV-1042", "description": "Class fee Nov",
  "amount_paise": 45000, "payable_amount_paise": 45000, "currency": "INR",
  "payee": {"vpa_masked": "sri***@icici", "name": "Sri Coaching Centre"},
  "checkout_url": "https://pay.directupi.in/c/…",
  "upi_intent_url": "upi://pay?pa=…&pn=…&am=450.00&cu=INR&tr=DU7K2M…&tn=INV-1042",
  "qr_svg": "<svg …>",
  "expires_at": "2026-12-01T10:15:00Z",
  "payment": null,
  "metadata": {"student_id": "S-77"},
  "created_at": "2026-12-01T10:00:00Z"
}
```
When paid: `"payment": {"utr": "6123…", "amount_paise": 45000, "paid_at": "…", "trust_tier": "provider_verified",
"payer_vpa_masked": "si***@ybl", "match_method": "reference"}`.

## 4. Webhooks
Event types: `order.paid`, `order.expired`, `order.cancelled`, `order.needs_attention`, `order.late_payment`,
`attention_case.resolved`, `adapter.degraded`, `adapter.recovered`.

Envelope:
```json
{"id":"evt_…","object":"event","type":"order.paid","created":"…","livemode":true,"api_version":"2026-12-01",
 "data":{"object":{ …order… }}}
```
Signature: `DirectUPI-Signature: t=1733047200,v1=5257a8…` = HMAC-SHA256(secret, `t.raw_body`). Reject if
|now − t| > 300 s. Delivery is at-least-once and unordered: dedupe on `id`, and treat `GET /orders/{id}` as truth.

## 5. Errors
```json
{"error":{"type":"invalid_request_error","code":"amount_out_of_range","message":"amount_paise must be between 100 and 10000000.","param":"amount_paise","request_id":"req_…","doc_url":"https://docs.directupi.in/errors/amount_out_of_range"}}
```
| HTTP | type | example codes |
|---|---|---|
| 400 | invalid_request_error | `unknown_field`, `invalid_parameter`, `weak_password`, `invalid_token`, `amount_out_of_range`, `invalid_reference`, `return_url_not_allowed`, `invalid_idempotency_key` |
| 401 | authentication_error | `missing_api_key`, `invalid_api_key`, `api_key_revoked`, `invalid_signature` (inbound adapter callbacks); dashboard: `invalid_credentials`, `invalid_second_factor`, `session_invalid` |
| 403 | permission_error | `publishable_key_not_allowed`, `secret_key_not_allowed_in_browser`, `insufficient_scope`, `merchant_not_live`, `merchant_suspended`, `ip_not_allowed`, `test_mode_only`; dashboard: `email_not_verified`, `csrf_failed`, `step_up_required` |
| 404 | not_found | `resource_missing` |
| 409 | conflict_error | `reference_in_use`, `amount_slots_exhausted`, `order_not_cancellable`, `idempotency_request_in_progress`, `no_active_payee`, `payee_exists`, `payee_not_verified`, `payee_cooling_period`, `adapter_not_connected`, `case_not_open`, `maker_checker_same_user`; dashboard: `already_member`, `last_owner` |
| 413 | invalid_request_error | `request_too_large` (body over 32 KB) |
| 422 | idempotency_error | `idempotency_key_reused`, `idempotency_key_missing` |
| 429 | rate_limit_error | `rate_limited` |
| 500/502/503/504 | api_error | `internal_error`, `service_unavailable`, `upstream_timeout` |

The catalogue is implemented in `libs/py-common` (`directupi_common.errors.CATALOGUE`). A code can only be raised
if it is listed there; add new codes to this table and the catalogue in the same PR. One internal-only code
exists for service-to-service calls and is never returned to merchants: `invalid_internal_token` (401).

## 6. Versioning and deprecation
`/v1` is stable: additive changes only. Breaking changes ship as a new dated `DirectUPI-Version`, with ≥ 6 months
notice, changelog, and SDK major versions.
